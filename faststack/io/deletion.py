"""Deletion logic for FastStack."""

import logging
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtWidgets import QMessageBox

from faststack.deletion_types import FileIdentity

log = logging.getLogger(__name__)


class SourceChangedError(OSError):
    """The path no longer names the file authorized for deletion."""


def capture_file_identity(path: Path) -> FileIdentity:
    """Capture portable metadata for a path, including expected absence."""
    try:
        stat = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return FileIdentity(exists=False)
    return FileIdentity(
        exists=True,
        device=stat.st_dev,
        file_id=stat.st_ino,
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        ctime_ns=stat.st_ctime_ns,
    )


def validate_file_identity(path: Path, expected: FileIdentity) -> None:
    """Raise when *path* differs from its acceptance-time identity."""
    actual = capture_file_identity(path)
    if actual != expected:
        if not expected.exists and actual.exists:
            detail = "appeared after deletion was requested"
        elif expected.exists and not actual.exists:
            detail = "disappeared after deletion was requested"
        else:
            detail = "was replaced or modified after deletion was requested"
        raise SourceChangedError(f"Deletion cancelled because {path.name} {detail}.")


def _validate_staged_file_identity(path: Path, expected: FileIdentity) -> None:
    """Validate the object moved from an authorized pathname.

    Renaming can update ctime on POSIX, so ctime is intentionally unavailable
    after staging. Device/file ID still identifies the moved filesystem object;
    size and mtime retain the remaining portable modification checks. The full
    identity, including ctime, is checked immediately before the move.
    """
    actual = capture_file_identity(path)
    stable_expected = (
        expected.exists,
        expected.device,
        expected.file_id,
        expected.size,
        expected.mtime_ns,
    )
    stable_actual = (
        actual.exists,
        actual.device,
        actual.file_id,
        actual.size,
        actual.mtime_ns,
    )
    if stable_actual != stable_expected:
        raise SourceChangedError(
            f"Deletion cancelled because {path.name} was replaced or modified "
            "while it was being staged."
        )


def _mkdir(path: Path) -> None:
    """Helper for mocking Path.mkdir safely."""
    path.mkdir(parents=True, exist_ok=True)


def _unlink(path: Path) -> None:
    """Helper for mocking Path.unlink safely."""
    path.unlink()


def _atomic_no_replace_link(source: Path, target: Path) -> None:
    """Link *source* to *target*, failing if *target* already exists.

    Hard linking is the atomic no-replace counterpart to ``os.replace``: it
    restores an authorized pathname without any chance of overwriting a file
    that appeared there concurrently. ``follow_symlinks=False`` keeps a staged
    symlink a symlink, and is only passed where the platform supports it.

    Where the platform does not support it, ``os.link`` follows the symlink
    and would restore the *target* file under the authorized pathname. That
    silently rewrites the user's directory, so a symlinked source is refused
    instead (``symlinks_restorable`` rejects it before anything is staged).
    """
    if os.link in os.supports_follow_symlinks:
        os.link(source, target, follow_symlinks=False)
    elif source.is_symlink():
        raise NotImplementedError(
            f"Cannot restore {target.name} as a symlink: this platform cannot "
            "hard link a symlink without following it."
        )
    else:
        os.link(source, target)


def symlinks_restorable() -> bool:
    """Report whether a symlinked source could be hard linked back verbatim."""
    return os.link in os.supports_follow_symlinks


def _make_recovery_copy(source: Path, target: Path) -> None:
    """Keep *source*'s contents reachable as *target* once *source* is unlinked.

    A second hard link does that without the space a copy needs, which is what
    a full disk lacks. Filesystems without hard links get a real copy.
    """
    try:
        _atomic_no_replace_link(source, target)
    except (OSError, NotImplementedError):
        try:
            shutil.copy2(source, target, follow_symlinks=False)
        except BaseException:
            target.unlink(missing_ok=True)  # half a copy is only in the way
            raise


RESTORE_LINK = "link"
RESTORE_EXCLUSIVE_COPY = "copy"


def _exclusive_copy_restore(source: Path, target: Path) -> None:
    """Copy *source* to *target*, failing if *target* already exists.

    The no-replace fallback for filesystems without hard links (FAT32/exFAT
    camera cards and USB drives). ``O_CREAT | O_EXCL`` is an atomic
    exclusive create everywhere, so a file that appeared at the authorized
    pathname is never overwritten -- the same guarantee the hard link gives.
    Unlike a link the bytes are copied, so the content becomes visible
    progressively; a failed copy removes only the file this call created.
    """
    if source.is_symlink():
        raise NotImplementedError(
            f"Cannot restore {target.name} as a symlink by copying."
        )
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(target, flags, 0o666)
    try:
        created = os.fstat(fd)
    except OSError:
        os.close(fd)
        # O_EXCL guarantees this call created the file an instant ago, so it
        # is safe to remove without the identity check used below.
        try:
            os.unlink(target)
        except OSError:
            log.warning("Could not remove partial restore %s", target)
        raise
    try:
        with os.fdopen(fd, "wb") as dst:
            fd = -1  # Owned by the file object now.
            with open(source, "rb") as src:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            dst.flush()
            os.fsync(dst.fileno())
        shutil.copystat(source, target)
    except BaseException:
        if fd != -1:
            os.close(fd)
        _unlink_if_same_file(target, created)
        raise


def _unlink_if_same_file(path: Path, expected: os.stat_result) -> None:
    """Remove *path* only while it is still the file *expected* describes.

    O_EXCL guarantees the create, not a later unlink: another writer could
    have replaced the partial copy in the meantime, and its file must stay.
    """
    try:
        current = os.lstat(path)
    except OSError:
        return  # Already gone.
    if (current.st_dev, current.st_ino) != (expected.st_dev, expected.st_ino):
        log.warning(
            "Not removing partial restore %s: another file now has that name",
            path,
        )
        return
    try:
        path.unlink()
    except OSError:
        log.warning("Could not remove partial restore %s", path)


def restore_without_replace(source: Path, target: Path) -> None:
    """Move *source* back to *target* without ever overwriting *target*.

    Tries an atomic hard link first and falls back to an exclusive-create copy
    on filesystems without hard links. Raises FileExistsError (leaving
    *source* in place) when a file appeared at *target* in the meantime.
    """
    try:
        _atomic_no_replace_link(source, target)
    except FileExistsError:
        raise
    except (OSError, NotImplementedError):
        _exclusive_copy_restore(source, target)
    source.unlink()


def _require_space_for_copy_rollback(
    transaction_dir: Path, candidates: list[tuple[Path, FileIdentity]]
) -> None:
    """Refuse to stage when a copy-based rollback could run out of space.

    Without hard links both the recovery copies and a rollback are byte
    copies. If a recovery copy fails with ENOSPC, rolling the already-staged
    members back needs space as well; with none left they would be stranded
    in the hidden transaction directory under their staging names. Checked
    before the first file moves so the transaction fails cleanly instead.
    """
    sizes = [identity.size or 0 for _path, identity in candidates]
    required = sum(sizes) + max(sizes, default=0)
    try:
        free = shutil.disk_usage(transaction_dir).free
    except OSError:
        return  # Unknown capacity; behave as before.
    if free < required:
        raise OSError(
            "Permanent deletion refused: this drive cannot hard link and has "
            f"{free / 1e6:.0f} MB free, less than the {required / 1e6:.0f} MB "
            "needed to keep the deletion recoverable. Free some space and try "
            "again."
        )


def _verify_rollback_capability(
    transaction_dir: Path, destinations: list[Path]
) -> dict[Path, str]:
    """Choose, and prove, a no-replace restore method for each destination.

    The restore path used by a failed transaction has to be proven *before*
    the first source file is moved. A hard link (``RESTORE_LINK``) is
    preferred: it restores the very same filesystem object. Filesystems such
    as FAT32/exFAT do not support hard links, so there the exclusive-create
    copy (``RESTORE_EXCLUSIVE_COPY``) is probed instead. Raises OSError only
    when neither works.
    """
    methods: dict[Path, str] = {}
    for directory in destinations:
        handle, probe_name = tempfile.mkstemp(
            prefix=".faststack-linkprobe-", dir=transaction_dir
        )
        os.close(handle)
        probe_source = Path(probe_name)
        probe_target = directory / f".faststack-linkprobe-{uuid.uuid4().hex}"
        created = False
        try:
            try:
                _atomic_no_replace_link(probe_source, probe_target)
                created = True
                methods[directory] = RESTORE_LINK
                continue
            except (NotImplementedError, OSError) as exc:
                link_error = exc
            try:
                _exclusive_copy_restore(probe_source, probe_target)
                created = True
                methods[directory] = RESTORE_EXCLUSIVE_COPY
                log.info(
                    "Hard links unavailable in %s (%s); rollback will use an "
                    "exclusive-create copy",
                    directory,
                    link_error,
                )
            except (NotImplementedError, OSError) as exc:
                raise OSError(
                    f"Permanent deletion refused: {directory} does not support "
                    "a no-replace restore to roll the deletion back "
                    f"({link_error}; {exc})."
                ) from exc
        finally:
            for probe in ((probe_target,) if created else ()) + (probe_source,):
                try:
                    probe.unlink()
                except OSError:
                    log.warning("Could not remove rollback probe %s", probe)
    return methods


def ensure_recycle_bin_dir(recycle_bin_dir: Path) -> bool:
    """Try to create the recycle bin directory.

    Returns:
        True if recycle bin exists or was created successfully.
        False if creation failed (e.g., permission denied).
    """
    try:
        _mkdir(recycle_bin_dir)
        return True
    except (PermissionError, OSError) as e:
        log.exception("Failed to create recycle bin directory: %s", e)
        return False


def confirm_permanent_delete(
    image_file,
    reason: str = "",
    dialog_exec: Optional[Callable[[QMessageBox], int]] = None,
) -> bool:
    """Show a confirmation dialog for permanent deletion of a single image.

    Args:
        image_file: The ImageFile to delete permanently.
        reason: Reason for permanent deletion (e.g., "Recycle bin unavailable").

    Returns:
        True if user confirms deletion, False if cancelled.
    """
    jpg_path = image_file.path
    raw_path = image_file.raw_pair

    # Build list of files that will be deleted
    files_to_delete = []

    # Handle primary JPG
    if jpg_path:
        files_to_delete.append(str(jpg_path.name))
    else:
        log.warning("confirm_permanent_delete called with image_file.path=None")

    # Handle RAW pair
    if raw_path and raw_path.exists():
        files_to_delete.append(str(raw_path.name))

    if not files_to_delete:
        log.warning("No files to delete found for confirmation.")
        return False

    file_list = "\n".join(f"  • {f}" for f in files_to_delete)

    msg_box = QMessageBox()
    msg_box.setIcon(QMessageBox.Icon.Warning)
    msg_box.setWindowTitle("Permanent Deletion")

    if reason:
        msg_box.setText(f"{reason}\n\nDeletion is permanent and cannot be undone.")
    else:
        msg_box.setText("Deletion is permanent and cannot be undone.")

    msg_box.setInformativeText(
        f"The following files will be permanently deleted:\n{file_list}"
    )

    delete_btn = msg_box.addButton(
        "Delete Permanently", QMessageBox.ButtonRole.DestructiveRole
    )
    cancel_btn = msg_box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
    msg_box.setDefaultButton(cancel_btn)

    if dialog_exec is None:
        msg_box.exec()
    else:
        dialog_exec(msg_box)

    return msg_box.clickedButton() == delete_btn


def confirm_batch_permanent_delete(
    images: list,
    reason: str = "",
    dialog_exec: Optional[Callable[[QMessageBox], int]] = None,
) -> bool:
    """Show a confirmation dialog for permanent deletion of multiple images.

    Args:
        images: List of ImageFile objects to delete permanently.
        reason: Reason for permanent deletion.

    Returns:
        True if user confirms deletion, False if cancelled.
    """
    # Count total files (JPG + RAW pairs)
    total_files = 0
    file_names = []
    for img in images:
        file_names.append(img.path.name)
        total_files += 1
        if img.raw_pair and img.raw_pair.exists():
            total_files += 1

    msg_box = QMessageBox()
    msg_box.setIcon(QMessageBox.Icon.Warning)
    msg_box.setWindowTitle("Permanent Deletion")

    if reason:
        msg_box.setText(
            f"{reason}\n\nThis will permanently delete {len(images)} image(s) ({total_files} files)."
        )
    else:
        msg_box.setText(
            f"This will permanently delete {len(images)} image(s) ({total_files} files)."
        )

    # Show first few file names, collapse if too many
    if len(file_names) <= 5:
        file_list = "\n".join(f"  • {f}" for f in file_names)
        msg_box.setInformativeText(
            f"Files to delete:\n{file_list}\n\nThis action cannot be undone."
        )
    else:
        first_few = "\n".join(f"  • {f}" for f in file_names[:3])
        msg_box.setInformativeText(
            f"Files to delete:\n{first_few}\n  ... and {len(file_names) - 3} more\n\nThis action cannot be undone."
        )

    delete_btn = msg_box.addButton(
        f"Delete {len(images)} Images", QMessageBox.ButtonRole.DestructiveRole
    )
    cancel_btn = msg_box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
    msg_box.setDefaultButton(cancel_btn)

    if dialog_exec is None:
        msg_box.exec()
    else:
        dialog_exec(msg_box)

    return msg_box.clickedButton() == delete_btn


def permanently_delete_image_files(
    image_file,
    expected_identities: Optional[tuple[FileIdentity, Optional[FileIdentity]]] = None,
) -> bool:
    """Permanently delete a complete logical image using staged compensation.

    This does NOT add to undo history since deletion is permanent.

    Args:
        image_file: The ImageFile to delete.

    Returns:
        True only if every authorized physical member was deleted.
    """
    jpg_path = image_file.path
    raw_path = image_file.raw_pair
    candidates: list[tuple[Path, FileIdentity]] = []
    if expected_identities is not None:
        jpg_identity, raw_identity = expected_identities
        if jpg_path and jpg_identity.exists:
            candidates.append((jpg_path, jpg_identity))
        if raw_path and raw_identity is not None and raw_identity.exists:
            candidates.append((raw_path, raw_identity))
    else:
        for path in (jpg_path, raw_path):
            if path is not None:
                identity = capture_file_identity(path)
                if identity.exists:
                    candidates.append((path, identity))

    if not candidates:
        return False

    # Preflight the complete logical image before moving its first member.
    for path, identity in candidates:
        validate_file_identity(path, identity)

    transaction_dir = Path(
        tempfile.mkdtemp(prefix=".faststack-delete-", dir=candidates[0][0].parent)
    )
    staged: list[tuple[Path, Path]] = []
    compensation: list[tuple[Path, Path]] = []
    unlinked_staged: set[Path] = set()
    restore_methods: dict[Path, str] = {}

    def _restore(staged_path: Path, original_path: Path) -> None:
        try:
            # Both methods are atomic no-replace restores: unlike os.replace,
            # they fail if another file appeared at the authorized pathname.
            # The method was proven before the first file was staged.
            if (
                restore_methods.get(original_path.parent, RESTORE_LINK)
                == RESTORE_EXCLUSIVE_COPY
            ):
                _exclusive_copy_restore(staged_path, original_path)
            else:
                _atomic_no_replace_link(staged_path, original_path)
        except FileExistsError as exc:
            raise SourceChangedError(
                f"Cannot restore {original_path.name}: a replacement appeared. "
                f"Authorized file remains at {staged_path}."
            ) from exc
        staged_path.unlink()

    def _restore_all(files: list[tuple[Path, Path]]) -> None:
        """Attempt every safe restore before reporting aggregate failure."""
        failures: list[tuple[Path, BaseException]] = []
        for staged_path, original_path in files:
            try:
                _restore(staged_path, original_path)
            except BaseException as exc:
                failures.append((staged_path, exc))
                log.error(
                    "Could not restore %s to %s; recovery artifact retained",
                    staged_path,
                    original_path,
                    exc_info=True,
                )
        if not failures:
            return
        detail = "; ".join(f"{path}: {exc}" for path, exc in failures)
        if any(isinstance(exc, SourceChangedError) for _path, exc in failures):
            raise SourceChangedError(detail)
        raise OSError(detail)

    def _rollback_partial_unlinks() -> None:
        """Restore every member and remove its now-redundant second copy."""
        failures: list[tuple[Path, BaseException]] = []
        for (staged_path, original_path), (recovery_path, recovery_original) in zip(
            staged, compensation
        ):
            if recovery_original != original_path:
                failures.append(
                    (
                        staged_path,
                        OSError("permanent-delete recovery map is inconsistent"),
                    )
                )
                continue
            restore_path = (
                recovery_path if staged_path in unlinked_staged else staged_path
            )
            redundant_path = (
                staged_path if restore_path == recovery_path else recovery_path
            )
            try:
                try:
                    _restore(restore_path, original_path)
                except FileNotFoundError:
                    # An unlink wrapper may fail after removing the directory
                    # entry. The complete recovery copy is still authoritative.
                    if restore_path != staged_path:
                        raise
                    restore_path = recovery_path
                    redundant_path = staged_path
                    _restore(restore_path, original_path)
                redundant_path.unlink(missing_ok=True)
            except BaseException as exc:
                failures.append((restore_path, exc))
                log.error(
                    "Could not fully roll back %s to %s; recovery artifact retained",
                    restore_path,
                    original_path,
                    exc_info=True,
                )
        if not failures:
            return
        detail = "; ".join(f"{path}: {exc}" for path, exc in failures)
        if any(isinstance(exc, SourceChangedError) for _path, exc in failures):
            raise SourceChangedError(detail)
        raise OSError(detail)

    try:
        # Never stage a source file before the rollback path is proven usable.
        destinations: list[Path] = []
        for path, _identity in candidates:
            if path.parent not in destinations:
                destinations.append(path.parent)
        restore_methods.update(
            _verify_rollback_capability(transaction_dir, destinations)
        )
        if RESTORE_EXCLUSIVE_COPY in restore_methods.values():
            _require_space_for_copy_rollback(transaction_dir, candidates)
        for path, _identity in candidates:
            if (
                restore_methods.get(path.parent) == RESTORE_EXCLUSIVE_COPY
                and path.is_symlink()
            ):
                raise OSError(
                    f"Permanent deletion refused: {path.name} is a symlink and "
                    "this filesystem cannot restore it as one if the deletion "
                    "has to be rolled back."
                )
        if not symlinks_restorable():
            # A symlinked source can be staged, but not restored as a symlink
            # (see _atomic_no_replace_link). Refuse before the first move
            # rather than discover it mid-rollback.
            for path, _identity in candidates:
                if path.is_symlink():
                    raise OSError(
                        f"Permanent deletion refused: {path.name} is a symlink "
                        "and this platform cannot restore it as one if the "
                        "deletion has to be rolled back."
                    )

        try:
            for number, (original_path, identity) in enumerate(candidates):
                validate_file_identity(original_path, identity)
                staged_path = transaction_dir / f"{number}-{original_path.name}"
                os.replace(original_path, staged_path)
                staged.append((staged_path, original_path))
                # The pathname can be replaced after the pre-move check but
                # before os.replace() resolves it. Validate the object that was
                # actually staged before anything can be unlinked permanently.
                _validate_staged_file_identity(staged_path, identity)
        except BaseException:
            _restore_all(list(reversed(staged)))
            raise

        # Recovery copies make unlink failure compensatable (a JPG is not lost
        # when its RAW cannot be deleted): no irreversible unlink is attempted
        # until every member has one.
        try:
            for number, (staged_path, original_path) in enumerate(staged):
                recovery_path = (
                    transaction_dir / f"rollback-{number}-{original_path.name}"
                )
                _make_recovery_copy(staged_path, recovery_path)
                compensation.append((recovery_path, original_path))
        except BaseException:
            _restore_all(list(reversed(staged)))
            raise

        try:
            for staged_path, _original_path in staged:
                _unlink(staged_path)
                unlinked_staged.add(staged_path)
        except BaseException:
            _rollback_partial_unlinks()
            raise

        cleanup_failures = []
        for recovery_path, _original_path in compensation:
            try:
                recovery_path.unlink(missing_ok=True)
            except OSError as exc:
                cleanup_failures.append(recovery_path)
                log.warning(
                    "Logical deletion succeeded but recovery debris could not be "
                    "removed; retained at %s: %s",
                    recovery_path,
                    exc,
                )
        log.info(
            "Permanently deleted logical image: %s",
            ", ".join(path.name for path, _identity in candidates),
        )
        if cleanup_failures:
            log.warning(
                "Permanent deletion completed with %d retained cleanup artifacts",
                len(cleanup_failures),
            )
        return True
    except SourceChangedError:
        raise
    except OSError as exc:
        log.exception("Permanent logical-image deletion failed: %s", exc)
        return False
    finally:
        try:
            transaction_dir.rmdir()
        except OSError:
            log.error(
                "Permanent-delete transaction state retained for recovery: %s",
                transaction_dir,
            )
