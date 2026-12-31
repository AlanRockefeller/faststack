"""Manages reading and writing the faststack.json sidecar file."""

import copy
import dataclasses
import json
import logging
import os
import shutil
import stat
import threading
import time
import unicodedata
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, Iterator, Literal, Optional, Union, overload

from faststack.io.indexer import JPG_EXTENSIONS, RAW_EXTENSIONS
from faststack.io.utils import atomic_write_text, scandir_unique
from faststack.models import EntryMetadata, Sidecar

log = logging.getLogger(__name__)
KNOWN_IMAGE_EXTENSIONS = frozenset(
    ext.lower() for ext in JPG_EXTENSIONS | RAW_EXTENSIONS
)
_MISSING = object()

_ENTRY_FIELDS = frozenset(
    f.name for f in dataclasses.fields(EntryMetadata) if f.name != "unknown_fields"
)
_SIDECAR_FIELDS = frozenset(
    f.name for f in dataclasses.fields(Sidecar) if f.name != "unknown_fields"
)
# Written by old releases and dropped on purpose: nothing reads them any more.
_RETIRED_ENTRY_FIELDS = frozenset({"flag", "reject"})


def _entrymetadata_from_json(meta: dict) -> EntryMetadata:
    """
    Helper to create EntryMetadata from JSON dict, dropping legacy fields
    and setting unknown ones aside so that saving keeps them.
    """
    try:
        known = {k: v for k, v in meta.items() if k in _ENTRY_FIELDS}
        unknown = {
            k: copy.deepcopy(v)
            for k, v in meta.items()
            if k not in _ENTRY_FIELDS and k not in _RETIRED_ENTRY_FIELDS
        }
        return EntryMetadata(**known, unknown_fields=unknown)
    except RecursionError:
        raise  # The whole file is kept aside, see load().
    except Exception as e:
        log.warning(f"Error parsing metadata entry: {e}")
        return EntryMetadata()


def _entrymetadata_to_json(meta: EntryMetadata) -> dict:
    """Convert EntryMetadata to a detached JSON-ready dict.

    ``edit_state`` and ``unknown_fields`` are the only nested mutable fields, so
    copying them explicitly detaches the entry without a full deepcopy — this
    runs once per entry on every save, which is a UI-thread cost on large folders.
    """
    data = meta.__dict__.copy()
    unknown = data.pop("unknown_fields", None)
    if unknown:
        data.update(copy.deepcopy(unknown))
    edit_state = data.get("edit_state")
    if edit_state is None:
        data.pop("edit_state", None)
    else:
        data["edit_state"] = copy.deepcopy(edit_state)
    return data


# An entry with every field at its default, in payload form. On disk a field
# that holds its default is left out and the reader puts it back.
_DEFAULT_ENTRY_JSON = _entrymetadata_to_json(EntryMetadata())


def _compact_entry(entry: dict) -> dict:
    """The fields of a payload entry that differ from their defaults."""
    defaults = _DEFAULT_ENTRY_JSON
    return {
        name: value
        for name, value in entry.items()
        if name not in defaults or defaults[name] != value
    }


def _expand_entry(entry):
    """A disk entry with its omitted default fields restored."""
    if not isinstance(entry, dict):
        return entry
    return {**_DEFAULT_ENTRY_JSON, **entry}


# Top-level keys in the order they are written; "entries" always comes last
# and anything unrecognised (written by a newer version) goes before it.
_FILE_KEY_ORDER = (
    "version",
    "last_index",
    "last_path",
    "sort_mode",
    "stacks",
    "stack_paths",
    "stack_order",
    "stack_runs",
    "ambiguous_legacy_keys",
)


def _sidecar_file_text(payload: dict) -> str:
    """Serialize a payload the way faststack.json is stored.

    The folder-level values first, then one line per image sorted by name,
    with no indentation and no fields that hold their default value. The
    pretty-printed form spent fourteen lines on an image with nothing set,
    which made a 3,900-image folder's file 1.3 MB instead of 0.1 MB, all of
    it rewritten on every save. An image with nothing set keeps its (empty)
    entry, so which images have an entry does not change. Sorting costs
    nothing that matters and makes the order stable; a merge used to leave
    it in set order. Still schema version 2: readers fill a missing field
    with its default.
    """

    def dumps(value) -> str:
        return json.dumps(value, separators=(",", ":"))

    known = [key for key in _FILE_KEY_ORDER if key in payload]
    other = sorted(
        key for key in payload if key not in _FILE_KEY_ORDER and key != "entries"
    )
    parts = [f"{dumps(key)}:{dumps(payload[key])}" for key in known + other]
    if "entries" in payload:
        entries = payload["entries"]
        if isinstance(entries, dict) and entries:
            lines = []
            for name in sorted(entries):
                entry = entries[name]
                if isinstance(entry, dict):
                    entry = _compact_entry(entry)
                    body = dumps(entry) if entry else "{}"
                else:
                    # A foreign or damaged value that a merge carried over
                    # is written as it is.
                    body = dumps(entry)
                lines.append(f"{dumps(name)}:{body}")
            parts.append('"entries":{\n' + ",\n".join(lines) + "\n}")
        else:
            parts.append(f'"entries":{dumps(entries)}')
    return "{" + ",\n".join(parts) + "}\n"


def _clean_stack_runs(value) -> list[list[str]]:
    """The usable stack runs in a payload value, detached from it."""
    if not isinstance(value, list):
        return []
    return [
        list(run)
        for run in value
        if isinstance(run, list) and run and all(isinstance(n, str) for n in run)
    ]


def _merge_stack_runs(base, ours, theirs) -> list[list[str]]:
    """Keep the runs of both writers, the latest last.

    Stacking the same files again moves their run to the end, so what counts as
    ours is everything after the runs still in base order.
    """
    base, ours, theirs = map(_clean_stack_runs, (base, ours, theirs))
    if ours == base:
        return theirs
    if theirs == base:
        return ours
    in_base = iter(base)
    kept = 0
    while kept < len(ours) and ours[kept] in in_base:
        kept += 1
    recent = ours[kept:]
    return [
        run for run in theirs if run not in recent and (run in ours or run not in base)
    ] + recent


def _sidecar_to_json(sidecar: Sidecar) -> dict:
    """Return a detached JSON payload for a sidecar."""
    payload = {
        **copy.deepcopy(sidecar.unknown_fields),
        "version": sidecar.version,
        "last_index": sidecar.last_index,
        "last_path": sidecar.last_path,
        "sort_mode": sidecar.sort_mode,
        "entries": {
            key: _entrymetadata_to_json(meta) for key, meta in sidecar.entries.items()
        },
        "stacks": copy.deepcopy(sidecar.stacks),
        "stack_paths": copy.deepcopy(sidecar.stack_paths),
        "stack_order": copy.deepcopy(sidecar.stack_order),
        "ambiguous_legacy_keys": list(sidecar.ambiguous_legacy_keys),
    }
    if sidecar.stack_runs:
        payload["stack_runs"] = copy.deepcopy(sidecar.stack_runs)
    return payload


def _sidecar_from_json(data: dict) -> Sidecar:
    """Reconstruct a sidecar from a validated version-2 JSON payload."""
    entries_data = data.get("entries", {})
    if not isinstance(entries_data, dict):
        raise TypeError("sidecar entries must be an object")
    ambiguous_legacy_keys = data.get("ambiguous_legacy_keys", [])
    if not isinstance(ambiguous_legacy_keys, list):
        ambiguous_legacy_keys = []
    return Sidecar(
        version=data.get("version", 2),
        last_index=(
            data.get("last_index")
            if isinstance(data.get("last_index"), int)
            and not isinstance(data.get("last_index"), bool)
            else 0
        ),
        last_path=(
            data.get("last_path") if isinstance(data.get("last_path"), str) else None
        ),
        sort_mode=(
            data.get("sort_mode") if isinstance(data.get("sort_mode"), str) else None
        ),
        entries={
            key: _entrymetadata_from_json(meta)
            for key, meta in entries_data.items()
            if isinstance(meta, dict)
        },
        stacks=copy.deepcopy(data.get("stacks", [])),
        stack_paths=copy.deepcopy(data.get("stack_paths", [])),
        stack_order=copy.deepcopy(data.get("stack_order", [])),
        stack_runs=_clean_stack_runs(data.get("stack_runs")),
        ambiguous_legacy_keys=[
            key for key in ambiguous_legacy_keys if isinstance(key, str) and key
        ],
        unknown_fields={
            key: copy.deepcopy(value)
            for key, value in data.items()
            if key not in _SIDECAR_FIELDS
        },
    )


def _select_three_way(base, ours, theirs):
    """Choose a value without letting an unchanged stale value win."""
    if ours == base:
        return _MISSING if theirs is _MISSING else copy.deepcopy(theirs)
    if theirs == base or ours == theirs:
        return _MISSING if ours is _MISSING else copy.deepcopy(ours)
    # Both writers changed the same value. The process holding the write lock
    # is the most recent writer, so its explicit change wins.
    return _MISSING if ours is _MISSING else copy.deepcopy(ours)


def _copy_merge_value(value):
    """Copy a merge value without cloning the identity-based missing sentinel."""
    return _MISSING if value is _MISSING else copy.deepcopy(value)


def _merge_entry(base, ours, theirs):
    """Three-way merge one metadata entry at field granularity."""
    if ours == base:
        return _copy_merge_value(theirs)
    if theirs == base or ours == theirs:
        return _copy_merge_value(ours)
    if not isinstance(ours, dict) or not isinstance(theirs, dict):
        return _copy_merge_value(ours)

    default_entry = _entrymetadata_to_json(EntryMetadata())
    base_fields = base if isinstance(base, dict) else default_entry
    merged = {}
    for field_name in base_fields.keys() | ours.keys() | theirs.keys():
        base_value = base_fields.get(field_name, _MISSING)
        our_value = ours.get(field_name, _MISSING)
        their_value = theirs.get(field_name, _MISSING)
        value = _select_three_way(base_value, our_value, their_value)
        if value is not _MISSING:
            merged[field_name] = value
    return merged


def _merge_entries(base, ours, theirs) -> dict:
    """Three-way merge the sidecar entry mapping."""
    base = base if isinstance(base, dict) else {}
    ours = ours if isinstance(ours, dict) else {}
    theirs = theirs if isinstance(theirs, dict) else {}
    merged = {}
    for key in base.keys() | ours.keys() | theirs.keys():
        value = _merge_entry(
            base.get(key, _MISSING),
            ours.get(key, _MISSING),
            theirs.get(key, _MISSING),
        )
        if value is not _MISSING:
            merged[key] = value
    return merged


def _valid_stack_identity(payload: dict) -> Optional[tuple[list[list[str]], list[str]]]:
    """Return validated semantic stack groups and their image order."""
    groups = payload.get("stack_paths")
    order = payload.get("stack_order")
    if not isinstance(groups, list) or not isinstance(order, list):
        return None
    # A serializer round-trip of a legacy, index-only sidecar adds empty
    # identity fields.  Those fields are not semantic evidence that its
    # still-present numeric stacks were intentionally cleared.
    if payload.get("stacks") and not groups:
        return None
    if any(not isinstance(key, str) or not key for key in order):
        return None
    if len(order) != len(set(order)):
        return None
    known = set(order)
    normalized = []
    for group in groups:
        if not isinstance(group, list) or not group:
            return None
        if any(not isinstance(key, str) or key not in known for key in group):
            return None
        normalized.append(list(dict.fromkeys(group)))
    return normalized, list(order)


def _project_stack_groups(
    groups: list[list[str]], order: list[str]
) -> Optional[tuple[list[list[int]], list[list[str]]]]:
    """Project distinct groups to ranges, or reject an unsafe representation."""
    order_index = {key: index for index, key in enumerate(order)}
    projected = []
    seen_members = set()
    for group in groups:
        # Concurrent writers can legitimately remove an image while another
        # writer is editing its stack. Project only members that still belong
        # to the selected order; never resurrect a removed image or index it.
        group_members = {key for key in group if key in order_index}
        if len(group_members) < 2:
            continue
        if seen_members & group_members:
            return None
        seen_members.update(group_members)
        indices = sorted(order_index[key] for key in group_members)
        if indices != list(range(indices[0], indices[-1] + 1)):
            return None
        projected.append((indices[0], indices[-1], group_members))

    projected.sort(key=lambda item: item[0])
    for previous, current in zip(projected, projected[1:]):
        if current[0] <= previous[1] + 1:
            # Runtime ranges normalize adjacency, which would erase the
            # persisted boundary between these two logical groups.
            return None
    ranges = [[start, end] for start, end, _members in projected]
    ordered_groups = [
        [key for key in order[start : end + 1] if key in group_members]
        for start, end, group_members in projected
    ]
    return ranges, ordered_groups


def _groups_overlap(groups: list[list[str]]) -> bool:
    """Report whether any two groups claim the same image identity."""
    seen: set[str] = set()
    for group in groups:
        members = set(group)
        if seen & members:
            return True
        seen |= members
    return False


def _restrict_groups_to_order(
    groups: list[list[str]], order: list[str]
) -> list[list[str]]:
    """Re-express *groups* over *order*, dropping images it no longer holds."""
    known = set(order)
    return [
        [key for key in order if key in group]
        for group in groups
        if len(set(group) & known) >= 2
    ]


def _stack_merge_fail_safe(
    identity: tuple[list[list[str]], list[str]], reason: str
) -> tuple[list[list[int]], list[list[str]], list[str]]:
    """Preserve *identity* verbatim without inventing runtime ranges.

    Callers pass the merged groups and order: presence has already been
    three-way merged, so no identity the other writer removed can reappear
    here, whatever the groups turn out to look like.
    """
    groups, order = identity
    projected = _project_stack_groups(groups, order)
    log.warning(
        "Concurrent stack merge could not preserve group boundaries (%s); "
        "preserving stack identities without runtime ranges",
        reason,
    )
    ranges = projected[0] if projected is not None else []
    return ranges, copy.deepcopy(groups), copy.deepcopy(order)


def _merge_identity_presence(
    base_order: list[str], our_order: list[str], their_order: list[str]
) -> set[str]:
    """Three-way merge which image identities still exist, ignoring order.

    Presence is a per-identity boolean, so it cannot genuinely conflict: a
    side that changed it relative to *base_order* wins, and if both changed it
    they changed it the same way.
    """
    base_keys = set(base_order)
    our_keys = set(our_order)
    their_keys = set(their_order)
    present = set()
    for key in base_keys | our_keys | their_keys:
        in_base = key in base_keys
        in_ours = key in our_keys
        in_theirs = key in their_keys
        keep = in_theirs if in_ours == in_base else in_ours
        if keep:
            present.add(key)
    return present


def _order_present_identities(
    present: set[str], sources: tuple[list[str], ...]
) -> list[str]:
    """Order *present* identities by the first *source* that mentions each.

    The preferred source supplies the ordering; the remaining sources place
    identities it does not list, such as images the other writer added while
    this one reordered.
    """
    ordered: list[str] = []
    seen: set[str] = set()
    for source in sources:
        for key in source:
            if key in present and key not in seen:
                seen.add(key)
                ordered.append(key)
    return ordered


def _merge_stack_payloads(
    base: dict, ours: dict, theirs: dict
) -> Optional[tuple[list[list[int]], list[list[str]], list[str]]]:
    """Three-way merge distinct stack groups by stable image identity."""
    base_identity = _valid_stack_identity(base)
    our_identity = _valid_stack_identity(ours)
    their_identity = _valid_stack_identity(theirs)
    if base_identity is None or our_identity is None or their_identity is None:
        return None

    base_groups, base_order = base_identity
    our_groups, our_order = our_identity
    their_groups, their_order = their_identity
    # Presence and ordering are merged separately. Deciding both from a single
    # winning order would let the loser's removals be undone whenever the two
    # writers also disagree about ordering: a concurrently deleted image would
    # reappear in stack_order simply because our snapshot still lists it.
    present = _merge_identity_presence(base_order, our_order, their_order)
    if our_order == base_order:
        order_source, order_other = their_order, our_order
    else:
        # Either we reordered and they did not, or both did. Ordering is not a
        # data-integrity concern once presence is settled, so the lock holder's
        # order wins deterministically.
        order_source, order_other = our_order, their_order
    merged_order = _order_present_identities(
        present, (order_source, order_other, base_order)
    )

    base_group_set = {frozenset(group) for group in base_groups}
    our_group_set = {frozenset(group) for group in our_groups}
    their_group_set = {frozenset(group) for group in their_groups}
    merged_group_set = set()
    for group in base_group_set | our_group_set | their_group_set:
        base_value = group in base_group_set
        our_value = group in our_group_set
        their_value = group in their_group_set
        if our_value == base_value:
            keep = their_value
        elif their_value == base_value or our_value == their_value:
            keep = our_value
        else:  # Boolean group presence cannot reach a genuine conflict.
            keep = our_value
        if keep:
            merged_group_set.add(group)

    merged_order_keys = set(merged_order)
    merged_order_index = {key: index for index, key in enumerate(merged_order)}
    merged_groups = [
        [key for key in merged_order if key in group]
        for group in merged_group_set
        if len(group & merged_order_keys) >= 2
    ]
    # Group presence was merged through an unordered set; sort by position in
    # the merged order so the persisted identities are deterministic on every
    # path, including the fail-safe below, which does not re-sort them.
    merged_groups.sort(key=lambda group: merged_order_index[group[0]])
    projected = _project_stack_groups(merged_groups, merged_order)
    if projected is None:
        # A reordered non-contiguous group or newly adjacent distinct groups
        # cannot be expressed by FastStack's normalized runtime ranges, but
        # they are still a valid identity: keep the merged groups. Reverting
        # to the lock holder's snapshot here would resurrect images the other
        # writer concurrently removed.
        fallback_groups = merged_groups
        reason = "merged groups are non-contiguous or became adjacent"
        if _groups_overlap(merged_groups):
            # Concurrent edits to the same base group left images claimed by
            # two groups, which is not a valid identity at all. Resolve that
            # in the lock holder's favour, but only over images that survived
            # into the merged order.
            fallback_groups = _restrict_groups_to_order(our_groups, merged_order)
            reason = "merged groups overlap"
        return _stack_merge_fail_safe((fallback_groups, merged_order), reason)
    ranges, ordered_groups = projected
    return ranges, ordered_groups, merged_order


def _merge_sidecar_payloads(base: dict, ours: dict, theirs: dict) -> dict:
    """Merge changes made since ``base`` into the latest disk payload."""
    merged = {}
    stack_merge = _merge_stack_payloads(base, ours, theirs)
    for key in base.keys() | ours.keys() | theirs.keys():
        if key == "entries":
            value = _merge_entries(
                base.get(key, {}),
                ours.get(key, {}),
                theirs.get(key, {}),
            )
        elif key == "ambiguous_legacy_keys":
            # Ambiguity provenance is monotonic: once a legacy key was seen
            # with multiple possible owners, no later process may make it safe
            # merely by omitting that observation from its stale snapshot.
            provenance = set()
            for source in (base, ours, theirs):
                source_items = source.get(key, [])
                if isinstance(source_items, list):
                    provenance.update(
                        item for item in source_items if isinstance(item, str) and item
                    )
            value = sorted(provenance)
        elif key == "stack_runs":
            value = _merge_stack_runs(base.get(key), ours.get(key), theirs.get(key))
        elif key in {"stacks", "stack_paths", "stack_order"} and stack_merge:
            value = {
                "stacks": stack_merge[0],
                "stack_paths": stack_merge[1],
                "stack_order": stack_merge[2],
            }[key]
        else:
            if key == "stacks" and stack_merge is None:
                base_stacks = base.get(key, _MISSING)
                our_stacks = ours.get(key, _MISSING)
                their_stacks = theirs.get(key, _MISSING)
                if (
                    our_stacks != base_stacks
                    and their_stacks != base_stacks
                    and our_stacks != their_stacks
                ):
                    log.warning(
                        "Concurrent legacy index-only stack edits cannot be merged "
                        "safely; preserving the lock holder's ranges"
                    )
            value = _select_three_way(
                base.get(key, _MISSING),
                ours.get(key, _MISSING),
                theirs.get(key, _MISSING),
            )
        if value is not _MISSING:
            merged[key] = value
    return merged


def _lock_sidecar_file(lock_file: BinaryIO) -> None:
    """Acquire an exclusive process lock on the first byte of ``lock_file``."""
    lock_file.seek(0, os.SEEK_END)
    if lock_file.tell() == 0:
        lock_file.write(b"\0")
        lock_file.flush()
    lock_file.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
    else:
        import fcntl

        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)


def _unlock_sidecar_file(lock_file: BinaryIO) -> None:
    """Release the process lock acquired by ``_lock_sidecar_file``."""
    lock_file.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


@contextmanager
def _sidecar_write_lock(lock_path: Path) -> Iterator[None]:
    """Serialize read/merge/write transactions across FastStack processes."""
    with lock_path.open("a+b") as lock_file:
        _lock_sidecar_file(lock_file)
        try:
            yield
        finally:
            _unlock_sidecar_file(lock_file)


def _directory_has_images(directory: Path) -> bool:
    """True if ``directory`` holds at least one JPEG or RAW file.

    Stops at the first match. An unreadable directory counts as having
    images, so a failure to look never suppresses a save.
    """
    try:
        with os.scandir(directory) as it:
            for entry in it:
                if os.path.splitext(entry.name)[1].lower() in KNOWN_IMAGE_EXTENSIONS:
                    return True
    except OSError:
        return True
    return False


def _folded_name(name: str) -> str:
    """Equal for every spelling of a name that some file system treats as one."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).casefold())


def _jpeg_stem_counts(directory: Path) -> Optional[Counter[str]]:
    """How many JPEG names *directory* lists per folded stem.

    None when it cannot be listed, so that the caller has to ask per file.
    """
    try:
        names = [entry.name for entry in scandir_unique(directory)]
    except (FileNotFoundError, NotADirectoryError):
        return Counter()
    except OSError as exc:
        log.debug("Could not list %s for its JPEG names: %s", directory, exc)
        return None
    return Counter(
        _folded_name(path.stem)
        for path in map(Path, names)
        if path.suffix.lower() in JPG_EXTENSIONS
    )


def _file_identity(path: Path) -> object:
    """Equal for two names of one file, or None if ``path`` is no file.

    On macOS "a.jpg" also finds "a.JPG", so comparing names is not enough. Some
    network drives report no file number; there the names have to do.
    """
    try:
        status = path.stat()
    except OSError:
        return None
    if not stat.S_ISREG(status.st_mode):
        return None
    if status.st_ino:
        return status.st_dev, status.st_ino
    return os.path.normcase(os.path.abspath(str(path)))


# How many writes of each sidecar this process has (started, finished); a queued
# one counts as started. A manager can be loaded on a worker while another one
# still saves to the same file: these say so without asking the disk.
_write_counts: dict[str, tuple[int, int]] = {}
_write_counts_lock = threading.Lock()


def _write_count_key(directory: Path) -> str:
    return os.path.normcase(os.path.abspath(directory))


class SidecarManager:
    def __init__(self, directory: Path, watcher, debug: bool = False):
        self.directory = directory
        self.path = directory / "faststack.json"
        self.watcher = watcher
        self.debug = debug
        # Precomputed once: the case-normalized absolute base dir used by
        # metadata_key_for_path / _metadata_filename_key on every call.
        self._base_dir_normcased = Path(
            os.path.normcase(os.path.abspath(str(directory)))
        )
        # Bounded per-instance caches: input str → resolved key. Folder
        # refresh resolves the same paths repeatedly across bulk-map build,
        # flag filter, and grid entry construction.
        self._stable_key_cache: dict[str, str] = {}
        self._filename_key_cache: dict[str, str] = {}
        self._key_cache_max = 8192
        self._save_lock = threading.RLock()
        # Serialization order of saves. Assigned under _state_lock together
        # with the payload snapshot, so a higher number always means newer
        # state; write_prepared() drops a snapshot once a newer save started.
        self._latest_save_seq = 0
        # Guards the structure of ``self.data`` (entry dict, stacks list, the
        # scalar position fields) so a background save cannot serialize or
        # merge-back a half-updated state while another thread is adding or
        # migrating entries. Never held across file I/O, and never held while
        # calling save() — save() takes _save_lock first, so acquiring the
        # locks in the other order would risk a deadlock.
        #
        # Thread contract: all mutation of ``self.data`` (and of EntryMetadata
        # objects returned by get_metadata()) happens on the main/Qt thread —
        # background executors (save, delete) do file I/O only and hand results
        # back via queued Qt signals, which AppController's slots then apply to
        # the sidecar on the main thread. This lock therefore only needs to
        # protect against save()'s own background merge-back, not against
        # concurrent callers mutating entries; it is not a substitute for
        # copy-on-read if that contract ever changes.
        self._state_lock = threading.RLock()
        self._write_lock_path = directory / "faststack.json.lock"
        # Identity of the disk file the baseline payload was taken from. Set by
        # load() and by every successful save; see _disk_matches_baseline.
        self._baseline_stamp: Optional[tuple[int, int, int]] = None
        self._load_failed = False
        self._dirty = False
        self._last_save_error: Optional[str] = None
        self._recovery_backup_notice: Optional[Path] = None
        self._write_count_key = _write_count_key(directory)
        self._own_writes = (0, 0)
        self._others_at_load = self._writes_by_others()
        self.data = self.load()
        # Three-way merge base: the disk state this process last incorporated.
        self._baseline_payload = _sidecar_to_json(self.data)
        if self._record_ambiguous_legacy_keys():
            # This is provenance, not ordinary editable metadata. Persist it at
            # discovery time so removing one colliding JPEG in a later session
            # cannot make the old entry appear safe to auto-migrate.
            self.save()

    def _record_ambiguous_legacy_keys(self) -> bool:
        """Persist stem-only entries that currently match multiple JPEGs.

        Lists the folder once and looks up only the stems that several JPEGs
        share. Looking up every entry took 6 round trips each: over 10 seconds
        for 700 entries on a network drive, each time the folder was opened.
        """
        recorded = set(self.data.ambiguous_legacy_keys)
        changed = False
        stem_counts: dict[Path, Optional[Counter[str]]] = {}
        for key in self.data.entries:
            if key in recorded or Path(key).suffix.lower() in KNOWN_IMAGE_EXTENSIONS:
                continue
            candidate = Path(key)
            if not candidate.is_absolute():
                candidate = self.directory / candidate
            parent = candidate.parent
            if parent not in stem_counts:
                stem_counts[parent] = _jpeg_stem_counts(parent)
            counts = stem_counts[parent]
            if counts is not None and counts[_folded_name(candidate.stem)] < 2:
                continue
            matches = {
                _file_identity(candidate.with_suffix(suffix))
                for extension in JPG_EXTENSIONS
                for suffix in (extension, extension.upper())
            }
            if len(matches - {None}) > 1:
                recorded.add(key)
                changed = True
                log.warning(
                    "Preserving ambiguous legacy metadata key %r; multiple JPEG "
                    "extensions own that stem",
                    key,
                )
        if changed:
            self.data.ambiguous_legacy_keys[:] = sorted(recorded)
        return changed

    def stop_watcher(self):
        if self.watcher:
            self.watcher.stop()

    def start_watcher(self):
        if self.watcher:
            self.watcher.start()

    def _count_write(self, started: int = 0, finished: int = 0) -> None:
        with _write_counts_lock:
            before = _write_counts.get(self._write_count_key, (0, 0))
            _write_counts[self._write_count_key] = (
                before[0] + started,
                before[1] + finished,
            )
            self._own_writes = (
                self._own_writes[0] + started,
                self._own_writes[1] + finished,
            )

    def _writes_by_others(self) -> tuple[int, int]:
        """(started, finished) through this process's other managers."""
        with _write_counts_lock:
            started, finished = _write_counts.get(self._write_count_key, (0, 0))
            return started - self._own_writes[0], finished - self._own_writes[1]

    def is_written_by_another(self) -> bool:
        started, finished = self._writes_by_others()
        return started != finished

    def is_outdated(self) -> bool:
        """Whether another manager in this process has written the file since
        this one loaded it, or is about to. Does not ask the disk."""
        return (
            self.is_written_by_another()
            or self._writes_by_others() != self._others_at_load
        )

    def _write_file(self, payload: dict) -> None:
        text = _sidecar_file_text(payload)
        self._count_write(started=1)
        try:
            atomic_write_text(self.path, text)
        finally:
            self._count_write(finished=1)

    def _disk_stamp(self) -> Optional[tuple[int, int, int]]:
        """Return a cheap identity for the on-disk sidecar, or None if absent.

        ``atomic_write_text`` replaces the file, so a write by any process
        changes mtime/size and, where the platform supports it, the inode.

        ``st_ino`` is only a bonus signal here: Windows network shares and some
        FAT/exFAT volumes report 0 or an unstable value. Both failure modes are
        safe — an inode that changes spuriously makes the stamp mismatch, which
        only costs us a full three-way merge, and an inode that is always 0
        simply leaves mtime+size doing the work. The stamp is never used to
        conclude that a foreign write *did* happen, only that none did.
        """
        try:
            st = self.path.stat()
        except OSError:
            return None
        ino = getattr(st, "st_ino", 0) or 0
        return (st.st_mtime_ns, st.st_size, ino)

    def _disk_matches_baseline(self) -> bool:
        """True when no other process has written the file since our baseline."""
        if self._baseline_stamp is None:
            return False
        stamp = self._disk_stamp()
        return stamp is not None and stamp == self._baseline_stamp

    def _read_disk_payload(self) -> Optional[dict]:
        """Return the current version-2 disk payload, or None if unusable.

        Mirrors ``load()``'s tolerance: a missing, malformed or pre-v2 file is
        reported as "nothing to merge against" rather than raising. Raising here
        would abort the save and, because the caller swallows the error, leave
        the bad file in place to break every subsequent save too.
        """
        try:
            with self.path.open("r", encoding="utf-8-sig") as f:
                # Merging copies the values; one nested too deep for that makes
                # the file as unusable as a damaged one.
                payload = copy.deepcopy(json.load(f))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, RecursionError) as e:  # as in load()
            log.warning(f"Ignoring unreadable sidecar file {self.path}: {e}")
            return None
        if not isinstance(payload, dict):
            log.warning(f"Ignoring sidecar file {self.path}: root is not an object")
            return None
        if payload.get("version") != 2:
            log.warning(
                f"Ignoring sidecar file {self.path}: "
                f"unsupported version {payload.get('version')!r}"
            )
            return None
        # The file leaves default-valued fields out; the three-way merge
        # compares this payload field by field with in-memory ones that
        # carry every field.
        entries = payload.get("entries")
        if isinstance(entries, dict):
            payload["entries"] = {
                key: _expand_entry(entry) for key, entry in entries.items()
            }
        return payload

    def load(self) -> Sidecar:
        """Loads sidecar data from disk if it exists, otherwise returns a new object."""
        try:
            t_start = time.perf_counter()
            # Stamp before reading: if a foreign write lands in between we keep
            # the older stamp and the next save falls back to a full merge,
            # which is the safe direction to be wrong in.
            self._baseline_stamp = self._disk_stamp()
            with self.path.open("r", encoding="utf-8-sig") as f:
                data = json.load(f)
            json_load_time = time.perf_counter() - t_start
            if not isinstance(data, dict):
                raise TypeError("sidecar root must be an object")

            if self.debug:
                log.info(
                    f"SidecarManager.load: loading sidecar took {json_load_time:.3f}s"
                )
            if data.get("version") != 2:
                log.warning("Old sidecar format detected. Starting fresh.")
                self._load_failed = True
                return Sidecar()

            return _sidecar_from_json(data)
        except FileNotFoundError:
            log.info(f"No sidecar file found at {self.path}. Creating new one.")
            self._baseline_stamp = None
            return Sidecar()
        except (OSError, ValueError, TypeError, RecursionError) as e:
            # ValueError covers text that is not JSON and bytes that are not
            # UTF-8, RecursionError values nested too deep to handle: either
            # way the file is kept and backed up on the next save.
            self._load_failed = True
            log.warning(
                "Could not read sidecar %s; using safe in-memory state and "
                "preserving the unreadable file: %s",
                self.path,
                e,
            )
            return Sidecar()

    @property
    def dirty(self) -> bool:
        """Whether state still needs a successful durable write."""
        return self._dirty

    @property
    def last_save_error(self) -> Optional[str]:
        return self._last_save_error

    def take_recovery_backup_notice(self) -> Optional[Path]:
        """Return and clear the unreadable-sidecar backup notification."""
        backup = self._recovery_backup_notice
        self._recovery_backup_notice = None
        return backup

    def _skip_write_for_imageless_folder(self, payload: dict) -> bool:
        """True when writing would only litter a folder that has no images.

        Opening a folder without images (a parent folder, a download folder)
        still runs the session-position and shutdown saves. Those would create
        ``faststack.json`` and ``faststack.json.lock`` holding nothing but a
        position. Skip the write, and the lock that comes with it, while no
        sidecar exists yet, the payload carries no per-image or stack data,
        and the folder holds no JPEG or RAW file.
        """
        if self.path.exists():
            return False
        if any(
            payload.get(key)
            for key in (
                "entries",
                "stacks",
                "stack_paths",
                "stack_order",
                "ambiguous_legacy_keys",
            )
        ):
            return False
        return not _directory_has_images(self.directory)

    def save(self, *, replace_unreadable: bool = False) -> bool:
        """Merge and atomically persist state, returning durable success.

        A sidecar that could not be read is never overwritten without recovery.
        If a later read succeeds, normal merge/save resumes. Otherwise the
        first requested write preserves the unknown original under a unique
        backup name before atomically creating the new sidecar. The keyword is
        retained for API compatibility; recovery is automatic either way.
        """
        with self._save_lock:
            self._dirty = True
            try:
                with self._state_lock:
                    self._latest_save_seq += 1
                    ours = _sidecar_to_json(self.data)
                if (
                    not self._load_failed
                    and ours == self._baseline_payload
                    and self._disk_matches_baseline()
                ):
                    # Nothing changed since our last durable write and nobody
                    # else has touched the file: skip the lock, write and two
                    # fsyncs. Session-position timers, folder refreshes and
                    # shutdown all call save() back to back, usually with no
                    # new state. A foreign write after this stat cannot lose
                    # anything of ours, since we have nothing new to contribute.
                    self._dirty = False
                    self._last_save_error = None
                    return True
                if not self._load_failed and self._skip_write_for_imageless_folder(
                    ours
                ):
                    self._dirty = False
                    self._last_save_error = None
                    return True
                theirs = None
                with _sidecar_write_lock(self._write_lock_path):
                    if self._load_failed or not self._disk_matches_baseline():
                        theirs = self._read_disk_payload()
                        if theirs is None and self.path.exists():
                            # Damaged, or from another version: either when we
                            # loaded it or by a write since then.
                            recovery_backup = self.path.with_name(
                                f"{self.path.name}.unreadable-{time.time_ns()}.bak"
                            )
                            shutil.copy2(self.path, recovery_backup)
                            log.warning(
                                "Preserved unreadable sidecar as %s before recovery",
                                recovery_backup,
                            )
                            self._recovery_backup_notice = recovery_backup
                        self._load_failed = False

                    if theirs is None:
                        # Either nobody has touched the file since our baseline,
                        # or what is there is unreadable/pre-v2 and now backed
                        # up. Both mean there is nothing to merge, so write our
                        # state straight out. This keeps a legacy or corrupt
                        # file from making every save a no-op.
                        self._write_file(ours)
                        self._baseline_payload = ours
                        self._baseline_stamp = self._disk_stamp()
                        self._dirty = False
                        self._last_save_error = None
                        log.debug(f"Saved sidecar file to {self.path}")
                        return True

                    merged = _merge_sidecar_payloads(
                        self._baseline_payload,
                        ours,
                        theirs,
                    )
                    self._write_file(merged)
                    self._baseline_stamp = self._disk_stamp()

                # Incorporate changes from other processes into this manager so
                # a later save cannot mistake them for local deletions.
                merged_data = _sidecar_from_json(merged)
                with self._state_lock:
                    self.data.version = merged_data.version
                    self.data.last_index = merged_data.last_index
                    self.data.last_path = merged_data.last_path
                    self.data.sort_mode = merged_data.sort_mode
                    # Mutate in place: AppController aliases this list as
                    # ``self.stacks``, so rebinding it would hide merged-in
                    # stacks from the UI and let the next save overwrite them.
                    self.data.stacks[:] = merged_data.stacks
                    self.data.stack_paths[:] = merged_data.stack_paths
                    self.data.stack_order[:] = merged_data.stack_order
                    self.data.stack_runs[:] = merged_data.stack_runs
                    self.data.ambiguous_legacy_keys[:] = (
                        merged_data.ambiguous_legacy_keys
                    )
                    self.data.unknown_fields = merged_data.unknown_fields
                    for key in list(self.data.entries):
                        if key not in merged_data.entries:
                            del self.data.entries[key]
                    for key, merged_meta in merged_data.entries.items():
                        current_meta = self.data.entries.get(key)
                        if current_meta is None:
                            self.data.entries[key] = merged_meta
                            continue
                        for field in dataclasses.fields(EntryMetadata):
                            setattr(
                                current_meta,
                                field.name,
                                copy.deepcopy(getattr(merged_meta, field.name)),
                            )

                    self._baseline_payload = _sidecar_to_json(self.data)
                log.debug(f"Merged and saved sidecar file to {self.path}")
                self._dirty = False
                self._last_save_error = None
                return True

            except (OSError, TypeError, ValueError, RecursionError) as e:
                self._last_save_error = str(e)
                log.error(f"Failed to merge or save sidecar file {self.path}: {e}")
                return False

    @overload
    def get_metadata(
        self,
        image_ref: Union[str, Path],
        *,
        create: Literal[True] = True,
        migrate: bool = True,
    ) -> EntryMetadata: ...

    @overload
    def get_metadata(
        self,
        image_ref: Union[str, Path],
        *,
        create: Literal[False],
        migrate: bool = True,
    ) -> Optional[EntryMetadata]: ...

    @overload
    def get_metadata(
        self, image_ref: Union[str, Path], *, create: bool, migrate: bool = True
    ) -> Optional[EntryMetadata]: ...

    def get_metadata(
        self,
        image_ref: Union[str, Path],
        *,
        create: bool = True,
        migrate: bool = True,
    ) -> Optional[EntryMetadata]:
        """Get metadata for an image, optionally creating a persistent entry.

        When create=True (default), always returns an EntryMetadata (creating
        and storing one if it doesn't exist).  When create=False, returns None
        if no entry exists — callers must handle the None case explicitly.

        ``migrate=False`` skips the legacy-key migration scan, which walks
        EVERY sidecar entry with per-entry filesystem checks. That scan runs
        on every lookup miss, so bulk read-only callers (grid refresh,
        bulk metadata maps) — which miss for most images in a folder — must
        disable it or pay O(images x entries) filesystem stats per refresh.
        User-action paths keep migrate=True so ancient entries still get
        migrated when an image is actually viewed or modified.
        """
        # Stable keys are authoritative and require no legacy filesystem
        # ambiguity probes. Build the broader fallback list only after a miss.
        stable_key, candidate_keys, _probe_keys = self._lookup_keys(
            image_ref, include_legacy_stems=False
        )
        if not stable_key:
            if create:
                raise ValueError(f"image_ref must not be empty: {image_ref!r}")
            return None

        with self._state_lock:
            ambiguous_legacy_keys = set(self.data.ambiguous_legacy_keys)
            meta = self.data.entries.get(stable_key)
            if meta is None:
                _stable_key, candidate_keys, probe_keys = self._lookup_keys(image_ref)
                # The sibling-JPEG probe costs several stat() calls, so it runs
                # only when a legacy stem key actually holds an entry -- not for
                # every untracked image on every grid refresh or filter pass.
                stem_ambiguous: Optional[bool] = None
                for candidate_key in candidate_keys:
                    if candidate_key == stable_key:
                        continue
                    if candidate_key in ambiguous_legacy_keys:
                        continue
                    candidate_meta = self.data.entries.get(candidate_key)
                    if candidate_meta is None:
                        continue
                    if candidate_key in probe_keys:
                        if stem_ambiguous is None:
                            probe_path = self._lookup_path(image_ref)
                            stem_ambiguous = (
                                probe_path is not None
                                and self._jpeg_stem_is_ambiguous(probe_path)
                            )
                        if stem_ambiguous:
                            continue
                    meta = candidate_meta
                    if stable_key not in self.data.entries:
                        self.data.entries[stable_key] = candidate_meta
                    if (
                        candidate_key in self.data.entries
                        and candidate_key != stable_key
                    ):
                        del self.data.entries[candidate_key]
                    break
            if meta is None and migrate:
                for existing_key, existing_meta in list(self.data.entries.items()):
                    if existing_key == stable_key:
                        continue
                    if existing_key in ambiguous_legacy_keys:
                        continue
                    if (
                        self._stable_key_from_key(existing_key, check_fs=True)
                        != stable_key
                    ):
                        continue
                    meta = existing_meta
                    self.data.entries[stable_key] = existing_meta
                    del self.data.entries[existing_key]
                    break

            if meta is None and create:
                meta = EntryMetadata()
                self.data.entries[stable_key] = meta
        return meta

    def mark_stack(self, photos: list[Path]) -> bool:
        """Mark photos as a stack in a folder that is not open; the caller
        saves. False when that would not load again: the photos are no longer
        next to each other, or belong or are next to another marked stack."""
        keys = [self.metadata_key_for_path(photo) for photo in photos]
        with self._state_lock:
            data = self.data
            if any(set(keys) == set(group) for group in data.stack_paths):
                return True
            if len(data.stacks) != len(data.stack_paths) or not set(keys) <= set(
                data.stack_order
            ):
                return False
            marked = _project_stack_groups([*data.stack_paths, keys], data.stack_order)
            if marked is None or len(marked[0]) != len(data.stack_paths) + 1:
                return False
            data.stacks[:], data.stack_paths[:] = marked
        return True

    def metadata_key_for_path(self, image_path: Union[str, Path]) -> str:
        """Return the stable sidecar key for a concrete image path."""
        cache_key = str(image_path)
        cached = self._stable_key_cache.get(cache_key)
        if cached is not None:
            return cached

        path = Path(image_path)
        if not path.name:
            return ""
        if not path.is_absolute():
            path = self.directory / path
        abs_path = Path(os.path.normcase(os.path.abspath(str(path))))

        try:
            relative = abs_path.relative_to(self._base_dir_normcased)
            stable_path = (
                relative
                if relative.suffix.lower() in JPG_EXTENSIONS
                else relative.parent / relative.stem
            )
            result = str(stable_path).replace("\\", "/")
        except ValueError:
            stable_path = (
                abs_path
                if abs_path.suffix.lower() in JPG_EXTENSIONS
                else abs_path.parent / abs_path.stem
            )
            result = str(stable_path).replace("\\", "/")

        if len(self._stable_key_cache) >= self._key_cache_max:
            del self._stable_key_cache[next(iter(self._stable_key_cache))]
        self._stable_key_cache[cache_key] = result
        return result

    @staticmethod
    def _lookup_path(image_ref: Union[str, Path]) -> Optional[Path]:
        """Return the filesystem path behind a lookup reference, if it is one.

        Only strings with explicit path separators count as paths. Dotted
        strings (even with image extensions like "photo.CR2") are exact keys;
        migration of legacy filename keys is handled by the
        _stable_key_from_key scan in get_metadata.
        """
        if isinstance(image_ref, Path):
            return image_ref if image_ref.name else None
        value = str(image_ref)
        if value and (os.path.sep in value or "/" in value or "\\" in value):
            return Path(value)
        return None

    def _lookup_keys(
        self,
        image_ref: Union[str, Path],
        *,
        include_legacy_stems: bool = True,
    ) -> tuple[str, list[str], frozenset[str]]:
        """Return (stable_key, candidate_keys, probe_keys) for a metadata lookup.

        ``candidate_keys`` are the keys a migration lookup should try after a
        stable-key miss. ``probe_keys`` is the subset older releases derived
        from a JPEG's stem (extensionless and RAW-suffixed names). Those are
        only trustworthy when no sibling JPEG shares the stem, so a caller that
        finds a probe key in the sidecar must confirm with
        ``_jpeg_stem_is_ambiguous()`` before trusting the entry. The probe is
        deferred to the caller because it stats the directory several times
        per image, which must not happen for every lookup miss.
        """
        if isinstance(image_ref, Path):
            if not image_ref.name:
                return "", [], frozenset()
            path = image_ref
        else:
            path = self._lookup_path(image_ref)
            if path is None:
                value = str(image_ref)
                if not value:
                    return "", [], frozenset()
                return value, [value], frozenset()

        stable_key = self.metadata_key_for_path(path)
        full_name_key = self._metadata_filename_key(path)
        candidate_keys = [full_name_key]
        probe_keys: frozenset[str] = frozenset()
        if include_legacy_stems:
            stem_keys = self._legacy_stem_keys(path, stable_key)
            candidate_keys.extend(stem_keys)
            if path.suffix.lower() in JPG_EXTENSIONS:
                probe_keys = frozenset(stem_keys)
        return stable_key, candidate_keys, probe_keys

    def _legacy_stem_keys(self, path: Path, stable_key: str) -> list[str]:
        """Return unambiguous extensionless/RAW keys used by older releases."""
        if path.suffix.lower() not in JPG_EXTENSIONS:
            return [path.stem]

        stem_key = str(Path(stable_key).with_suffix("")).replace("\\", "/")
        parent = Path(stable_key).parent
        raw_keys = []
        for suffix in sorted(RAW_EXTENSIONS):
            raw_name = f"{path.stem}{suffix}"
            raw_keys.append(
                str(parent / raw_name).replace("\\", "/")
                if str(parent) != "."
                else raw_name
            )
            upper_name = f"{path.stem}{suffix.upper()}"
            raw_keys.append(
                str(parent / upper_name).replace("\\", "/")
                if str(parent) != "."
                else upper_name
            )
        return list(dict.fromkeys([stem_key, path.stem, *raw_keys]))

    def _jpeg_stem_is_ambiguous(self, image_path: Path) -> bool:
        """Return whether another JPEG extension owns the same stem."""
        if image_path.suffix.lower() not in JPG_EXTENSIONS:
            return False
        path = image_path if image_path.is_absolute() else self.directory / image_path
        suffix = path.suffix.lower()
        for other_suffix in JPG_EXTENSIONS - {suffix}:
            if path.with_suffix(other_suffix).exists():
                return True
            if path.with_suffix(other_suffix.upper()).exists():
                return True
        return False

    def _metadata_filename_key(self, image_path: Union[str, Path]) -> str:
        """Return the extension-preserving key used by the regressed patch."""
        cache_key = str(image_path)
        cached = self._filename_key_cache.get(cache_key)
        if cached is not None:
            return cached

        path = Path(image_path)
        if not path.name:
            return ""
        if not path.is_absolute():
            path = self.directory / path
        abs_path = Path(os.path.normcase(os.path.abspath(str(path))))

        try:
            relative = abs_path.relative_to(self._base_dir_normcased)
            result = str(relative).replace("\\", "/")
        except ValueError:
            result = str(abs_path).replace("\\", "/")

        if len(self._filename_key_cache) >= self._key_cache_max:
            del self._filename_key_cache[next(iter(self._filename_key_cache))]
        self._filename_key_cache[cache_key] = result
        return result

    def _stable_key_from_key(self, key: str, check_fs: bool = False) -> str:
        """Convert any historical sidecar key form into today's stable key.

        Args:
            key: The sidecar key to normalize.
            check_fs: If True, check the filesystem for bare-stem keys that
                match an existing file. Set to True during one-time migration
                scans; leave False on hot paths to avoid filesystem I/O.
        """
        if not key:
            return ""
        if (
            os.path.sep in key
            or "/" in key
            or "\\" in key
            or Path(key).suffix.lower() in KNOWN_IMAGE_EXTENSIONS
        ):
            return self.metadata_key_for_path(Path(key))
        if check_fs:
            candidate_path = self.directory / key
            if candidate_path.exists():
                return self.metadata_key_for_path(candidate_path)
        return key

    def prepare_background_write(self) -> tuple[int, dict]:
        """Snapshot state for write_prepared() on a worker thread.

        Call on the main thread (the only thread that mutates ``self.data``).
        Cheap: serialization only, no file I/O and no _save_lock, so it never
        waits behind an in-flight write.
        """
        with self._state_lock:
            self._latest_save_seq += 1
            seq = self._latest_save_seq
            payload = _sidecar_to_json(self.data)
            self._dirty = True
        self._count_write(started=1)
        return seq, payload

    def write_prepared(self, seq: int, ours: dict) -> str:
        """Write a prepare_background_write() snapshot. Safe off the main thread.

        Handles only the common case: nobody else has written the file since
        our baseline, so ``ours`` can be written straight out. It never merges,
        because merging updates ``self.data``, which only the main thread may
        touch. Returns:

        - ``"written"`` / ``"unchanged"``: the file now holds ``ours``.
        - ``"superseded"``: a newer save started; it covers this snapshot.
        - ``"conflict"``: another process wrote the file, or the last load
          failed; the caller must fall back to a synchronous ``save()``.
        - ``"failed"``: I/O error (recorded in ``last_save_error``); the
          caller should retry with ``save()``, which reports it.
        """
        try:
            return self._write_prepared(seq, ours)
        finally:
            self._count_write(finished=1)

    def _write_prepared(self, seq: int, ours: dict) -> str:
        with self._save_lock:
            with self._state_lock:
                if seq != self._latest_save_seq:
                    return "superseded"
            if self._load_failed:
                return "conflict"
            try:
                if ours == self._baseline_payload and self._disk_matches_baseline():
                    with self._state_lock:
                        if seq == self._latest_save_seq:
                            self._dirty = False
                    self._last_save_error = None
                    return "unchanged"
                if self._skip_write_for_imageless_folder(ours):
                    with self._state_lock:
                        if seq == self._latest_save_seq:
                            self._dirty = False
                    self._last_save_error = None
                    return "unchanged"
                with _sidecar_write_lock(self._write_lock_path):
                    if not self._disk_matches_baseline():
                        return "conflict"
                    self._write_file(ours)
                    self._baseline_payload = ours
                    self._baseline_stamp = self._disk_stamp()
            except (OSError, TypeError, ValueError) as e:
                self._last_save_error = str(e)
                log.error(f"Failed to write sidecar file {self.path}: {e}")
                return "failed"
            with self._state_lock:
                if seq == self._latest_save_seq:
                    self._dirty = False
            self._last_save_error = None
            log.debug(f"Saved sidecar file to {self.path} (background)")
            return "written"

    def set_last_index(self, index: int):
        with self._state_lock:
            self.data.last_index = index

    def set_last_position(self, index: int, image_path: Optional[Path]) -> None:
        """Store an index fallback plus a relocatable path within this folder."""
        if image_path is None:
            with self._state_lock:
                self.data.last_index = index
                self.data.last_path = None
            return
        path = Path(image_path)
        try:
            last_path = path.relative_to(self.directory).as_posix()
        except ValueError:
            last_path = str(path)
        with self._state_lock:
            self.data.last_index = index
            self.data.last_path = last_path

    def update_metadata(
        self, image_ref: Union[str, Path], updates: dict, *, save: bool = True
    ) -> bool:
        """Update multiple metadata fields for an image and save if changed.

        ``save=False`` changes the in-memory entry only; the caller then owns
        the write (see ``prepare_background_write``).
        """
        meta = self.get_metadata(image_ref, create=True)
        changed = False
        for key, value in updates.items():
            if hasattr(meta, key):
                if getattr(meta, key) != value:
                    setattr(meta, key, value)
                    changed = True
            else:
                log.warning(f"Unknown metadata key: {key}")

        if changed and save:
            return self.save()
        return True
