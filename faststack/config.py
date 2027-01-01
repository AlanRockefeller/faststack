"""Manages application configuration via an INI file."""

import configparser
import glob
import logging
import os
import re
import shutil
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from typing import BinaryIO, Iterator, overload

from faststack.io.executable_validator import macos_bundle_executable
from faststack.logging_setup import get_app_data_dir

log = logging.getLogger(__name__)


def _lock_config_file(lock_file: BinaryIO) -> None:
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


def _unlock_config_file(lock_file: BinaryIO) -> None:
    lock_file.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


@contextmanager
def _config_write_lock(lock_path: Path) -> Iterator[None]:
    with lock_path.open("a+b") as lock_file:
        _lock_config_file(lock_file)
        try:
            yield
        finally:
            _unlock_config_file(lock_file)


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


_TOOL_LABELS = {
    "helicon": "Helicon Focus",
    "photoshop": "Image Editor",
    "gimp": "GIMP",
    "rawtherapee": "RawTherapee",
}


def _dedupe_paths(paths: list[str]) -> list[str]:
    result = []
    seen = set()
    for path in paths:
        if not path:
            continue
        normalized = os.path.normcase(
            os.path.normpath(os.path.expanduser(os.path.expandvars(path)))
        )
        if normalized in seen:
            continue
        seen.add(normalized)
        result.append(path)
    return result


def _existing_file(path: str | None) -> str | None:
    if not path:
        return None

    cleaned = path.strip().strip('"')
    if not cleaned:
        return None

    expanded = os.path.expanduser(os.path.expandvars(cleaned))
    if os.path.isfile(expanded):
        return expanded
    return None


def _is_wsl_linux() -> bool:
    if sys.platform != "linux":
        return False

    try:
        version = Path("/proc/version").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    return "microsoft" in version.lower()


def _runtime_os() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    if _is_wsl_linux():
        return "wsl"
    return "linux"


def _join(root: str, *parts: str) -> str:
    return os.path.join(root, *parts)


def _windows_program_roots() -> list[str]:
    return _dedupe_paths(
        [
            os.environ.get("ProgramW6432", ""),
            os.environ.get("ProgramFiles", ""),
            r"C:\Program Files",
            os.environ.get("ProgramFiles(x86)", ""),
            r"C:\Program Files (x86)",
        ]
    )


def _windows_local_program_roots() -> list[str]:
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if not local_app_data:
        return []
    return _dedupe_paths([_join(local_app_data, "Programs")])


def _wsl_windows_program_roots() -> list[str]:
    return _dedupe_paths(["/mnt/c/Program Files", "/mnt/c/Program Files (x86)"])


def _wsl_local_program_roots() -> list[str]:
    return glob.glob("/mnt/c/Users/*/AppData/Local/Programs")


def _application_dirs() -> list[str]:
    # /Applications is normally a firmlink to /System/Volumes/Data/Applications,
    # so globbing /Applications already reaches apps on the Data volume. The
    # /System/Volumes/Data/... entries are a belt-and-suspenders fallback for the
    # rare case that firmlink is missing. Detection prefers the /Applications/...
    # form via _install_preference when both resolve to the same app.
    return _dedupe_paths(
        [
            "/Applications",
            "/Applications/Utilities",
            str(Path.home() / "Applications"),
            "/System/Volumes/Data/Applications",
            "/System/Volumes/Data/Applications/Utilities",
        ]
    )


def _which_candidates(names: list[str]) -> list[str]:
    matches = []
    for name in names:
        found = shutil.which(name)
        if found:
            matches.append(found)
    return _dedupe_paths(matches)


def _windows_tool_patterns(tool_name: str, *, wsl: bool = False) -> list[str]:
    program_roots = _wsl_windows_program_roots() if wsl else _windows_program_roots()
    local_roots = _wsl_local_program_roots() if wsl else _windows_local_program_roots()

    if tool_name == "photoshop":
        patterns = []
        for root in program_roots:
            patterns.extend(
                [
                    _join(root, "Adobe", "Adobe Photoshop*", "Photoshop.exe"),
                    _join(root, "Adobe", "*Photoshop*", "Photoshop.exe"),
                ]
            )
        return patterns

    if tool_name == "helicon":
        patterns = []
        for root in program_roots:
            patterns.extend(
                [
                    _join(
                        root,
                        "Helicon Software",
                        "Helicon Focus*",
                        "HeliconFocus.exe",
                    ),
                    _join(root, "Helicon Software", "*", "HeliconFocus.exe"),
                ]
            )
        return patterns

    if tool_name == "gimp":
        patterns = []
        for root in [*program_roots, *local_roots]:
            patterns.extend(
                [
                    _join(root, "GIMP*", "bin", "gimp.exe"),
                    _join(root, "GIMP*", "bin", "gimp-[0-9]*.exe"),
                ]
            )
        return patterns

    if tool_name == "rawtherapee":
        patterns = []
        for root in [*program_roots, *local_roots]:
            patterns.append(_join(root, "RawTherapee*", "**", "rawtherapee-cli.exe"))
        return patterns

    return []


def _macos_tool_patterns(tool_name: str) -> list[str]:
    patterns = []
    for applications_dir in _application_dirs():
        if tool_name == "photoshop":
            patterns.extend(
                [
                    _join(
                        applications_dir,
                        "Adobe Photoshop*.app",
                        "Contents",
                        "MacOS",
                        "Adobe Photoshop*",
                    ),
                    _join(
                        applications_dir,
                        "Adobe Photoshop*",
                        "Adobe Photoshop*.app",
                        "Contents",
                        "MacOS",
                        "Adobe Photoshop*",
                    ),
                ]
            )
        elif tool_name == "helicon":
            patterns.extend(
                [
                    _join(
                        applications_dir,
                        "Helicon Focus*.app",
                        "Contents",
                        "MacOS",
                        "Helicon*",
                    ),
                    _join(
                        applications_dir,
                        "Helicon Focus*",
                        "Helicon Focus*.app",
                        "Contents",
                        "MacOS",
                        "Helicon*",
                    ),
                    _join(
                        applications_dir,
                        "HeliconFocus*.app",
                        "Contents",
                        "MacOS",
                        "Helicon*",
                    ),
                ]
            )
        elif tool_name == "gimp":
            patterns.extend(
                [
                    _join(applications_dir, "GIMP*.app", "Contents", "MacOS", "gimp"),
                    _join(
                        applications_dir,
                        "GIMP*.app",
                        "Contents",
                        "MacOS",
                        "gimp-[0-9]*",
                    ),
                ]
            )
        elif tool_name == "rawtherapee":
            patterns.extend(
                [
                    _join(
                        applications_dir,
                        "RawTherapee*.app",
                        "Contents",
                        "MacOS",
                        "rawtherapee-cli",
                    ),
                    _join(
                        applications_dir,
                        "RawTherapee*",
                        "RawTherapee*.app",
                        "Contents",
                        "MacOS",
                        "rawtherapee-cli",
                    ),
                ]
            )
    return patterns


def _macos_bundle_patterns(tool_name: str) -> list[str]:
    """Globs for whole ``.app`` bundles; the binary is read from Info.plist.

    Helicon Focus has shipped as ``HeliconFocus.app``, ``Helicon Focus.app``
    and ``Helicon Focus 8.app``, sometimes inside a ``Helicon Software`` or
    ``Helicon Focus`` folder, so match the bundle and let its Info.plist name
    the binary rather than guessing the executable's name.
    """
    if tool_name != "helicon":
        return []
    patterns = []
    for applications_dir in [*_application_dirs(), "/Applications/Setapp"]:
        patterns.extend(
            [
                _join(applications_dir, "Helicon*.app"),
                _join(applications_dir, "Helicon*", "Helicon*.app"),
            ]
        )
    return patterns


def _macos_spotlight_bundles(tool_name: str) -> list[str]:
    """Ask Spotlight for app bundles installed outside the usual folders."""
    if tool_name != "helicon":
        return []
    mdfind = shutil.which("mdfind") or "/usr/bin/mdfind"
    if not os.path.isfile(mdfind):
        return []

    import subprocess

    from faststack.io.child_process import child_environment

    query = (
        "kMDItemContentType == 'com.apple.application-bundle' && "
        "kMDItemFSName == 'Helicon*.app'c"
    )
    try:
        process = subprocess.Popen(
            [mdfind, query],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=child_environment(),
            text=True,
        )
        try:
            output, _ = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            log.info("Spotlight search for Helicon Focus timed out")
            return []
    except (OSError, subprocess.SubprocessError) as exc:
        log.info("Spotlight search for Helicon Focus failed: %s", exc)
        return []
    return [line for line in output.splitlines() if line.endswith(".app")]


def _linux_tool_patterns(tool_name: str) -> list[str]:
    home = str(Path.home())

    if tool_name == "photoshop":
        return [
            _join(
                home,
                ".wine",
                "drive_c",
                "Program Files",
                "Adobe",
                "Adobe Photoshop*",
                "Photoshop.exe",
            ),
            _join(
                home,
                ".wine",
                "drive_c",
                "Program Files (x86)",
                "Adobe",
                "Adobe Photoshop*",
                "Photoshop.exe",
            ),
        ]

    if tool_name == "helicon":
        return [
            "/opt/HeliconFocus*/HeliconFocus",
            "/opt/Helicon Focus*/HeliconFocus",
            "/opt/Helicon*/HeliconFocus",
            "/usr/local/bin/HeliconFocus",
            "/usr/local/bin/heliconfocus",
            "/usr/bin/HeliconFocus",
            "/usr/bin/heliconfocus",
        ]

    if tool_name == "gimp":
        return [
            "/usr/bin/gimp",
            "/usr/bin/gimp-[0-9]*",
            "/usr/local/bin/gimp",
            "/usr/local/bin/gimp-[0-9]*",
            "/snap/bin/gimp",
            "/var/lib/flatpak/exports/bin/org.gimp.GIMP",
            _join(
                home, ".local", "share", "flatpak", "exports", "bin", "org.gimp.GIMP"
            ),
            _join(home, "Applications", "GIMP*.AppImage"),
            _join(home, ".local", "bin", "GIMP*.AppImage"),
        ]

    if tool_name == "rawtherapee":
        return [
            "/opt/homebrew/bin/rawtherapee-cli",
            "/usr/local/bin/rawtherapee-cli",
            "/usr/bin/rawtherapee-cli",
            "/bin/rawtherapee-cli",
            "/snap/bin/rawtherapee-cli",
        ]

    return []


def _tool_candidates(tool_name: str, os_name: str) -> tuple[list[str], list[str]]:
    if tool_name == "photoshop":
        path_candidates = _which_candidates(["Photoshop.exe", "photoshop"])
    elif tool_name == "gimp":
        path_candidates = _which_candidates(
            [
                "gimp",
                "gimp-3",
                "gimp-3.0",
                "gimp-2.10",
                "org.gimp.GIMP",
                "gimp.exe",
                "gimp-3.exe",
                "gimp-3.0.exe",
                "gimp-2.10.exe",
            ]
        )
    elif tool_name == "helicon":
        path_candidates = _which_candidates(
            ["HeliconFocus.exe", "HeliconFocus", "heliconfocus"]
        )
    elif tool_name == "rawtherapee":
        path_candidates = _which_candidates(["rawtherapee-cli", "rawtherapee-cli.exe"])
    else:
        return [], []

    if os_name == "windows":
        patterns = _windows_tool_patterns(tool_name)
    elif os_name == "macos":
        patterns = _macos_tool_patterns(tool_name)
        if tool_name == "rawtherapee":
            path_candidates.extend(
                [
                    "/opt/homebrew/bin/rawtherapee-cli",
                    "/usr/local/bin/rawtherapee-cli",
                    "/usr/bin/rawtherapee-cli",
                ]
            )
    elif os_name == "wsl":
        patterns = [
            *_windows_tool_patterns(tool_name, wsl=True),
            *_linux_tool_patterns(tool_name),
        ]
    else:
        patterns = _linux_tool_patterns(tool_name)

    return _dedupe_paths(path_candidates), _dedupe_paths(patterns)


def _version_sort_key(path: str) -> list[int]:
    path_parts = (
        PureWindowsPath(path).parts if "\\" in path or ":" in path else Path(path).parts
    )
    for part in reversed(path_parts):
        if re.fullmatch(r"\d+(?:\.\d+)*", part):
            return [int(n) for n in part.split(".")]
        match = re.search(
            r"(?:^|[^\dA-Za-z])(\d+(?:\.\d+)*)(?:$|[^\dA-Za-z])",
            part,
        )
        if match:
            return [int(n) for n in match.group(1).split(".")]
        match = re.search(r"(?:19|20)\d{2}", part)
        if match:
            return [int(match.group(0))]
    return [0]


def _install_preference(path: str) -> int:
    lower_path = path.lower()
    if "program files (x86)" in lower_path:
        return 1
    if "program files" in lower_path or lower_path.startswith("/applications/"):
        return 2
    return 0


def detect_external_tool_path(tool_name: str) -> str | None:
    """Return a likely executable path for a supported external tool."""
    os_name = _runtime_os()
    try:
        path_candidates, patterns = _tool_candidates(tool_name, os_name)
        matches = []

        for candidate in path_candidates:
            existing = _existing_file(candidate)
            if existing:
                matches.append(existing)

        for pattern in patterns:
            expanded_pattern = os.path.expanduser(os.path.expandvars(pattern))
            for match in glob.glob(expanded_pattern, recursive=True):
                existing = _existing_file(match)
                if existing:
                    matches.append(existing)

        if os_name == "macos":
            bundles = []
            for pattern in _macos_bundle_patterns(tool_name):
                bundles.extend(glob.glob(os.path.expanduser(pattern)))
            if not bundles and not matches:
                bundles = _macos_spotlight_bundles(tool_name)
            for bundle in bundles:
                executable = macos_bundle_executable(bundle)
                if executable:
                    matches.append(executable)

        matches = _dedupe_paths(matches)
        if not matches:
            return None

        matches.sort(
            key=lambda path: (_version_sort_key(path), _install_preference(path)),
            reverse=True,
        )
        return matches[0]
    except (OSError, RuntimeError) as e:
        log.warning(
            "Error detecting %s path: %s",
            _TOOL_LABELS.get(tool_name, tool_name),
            e,
        )
        return None


def detect_photoshop_path():
    """Attempts to find the Photoshop executable for the current OS."""
    return detect_external_tool_path("photoshop")


def detect_gimp_path():
    """Attempts to find the GIMP executable for the current OS.

    An unversioned launcher (``gimp``, usually a symlink to the installed
    version) is preferred so the saved path survives GIMP upgrades.
    """
    for name in ("gimp", "gimp.exe", "org.gimp.GIMP"):
        for candidate in [
            shutil.which(name),
            f"/usr/bin/{name}",
            f"/usr/local/bin/{name}",
        ]:
            existing = _existing_file(candidate)
            if existing:
                return existing
    return detect_external_tool_path("gimp")


def detect_image_editor_path():
    """Find an external image editor: Photoshop if installed, else GIMP."""
    return detect_photoshop_path() or detect_gimp_path()


def detect_helicon_path():
    """Attempts to find the Helicon Focus executable for the current OS."""
    return detect_external_tool_path("helicon")


def detect_rawtherapee_path():
    """Attempts to find the RawTherapee CLI executable for the current OS."""
    return detect_external_tool_path("rawtherapee")


# Increment when detection logic changes so existing configs re-detect once.
# 3: macOS Helicon Focus bundles found by Info.plist and Spotlight.
_EXTERNAL_TOOL_DETECTION_VERSION = 3

_TOOL_DETECTORS = {
    "helicon": detect_helicon_path,
    # The [photoshop] section holds the generic image editor path; the
    # section name is kept so existing configs keep working.
    "photoshop": detect_image_editor_path,
    "rawtherapee": detect_rawtherapee_path,
}


# Determine default RawTherapee CLI path based on OS
# The CLI version is required for batch processing with command-line flags
if sys.platform == "win32":
    DEFAULT_RT_PATH = r"C:\Program Files\RawTherapee\5.12\rawtherapee-cli.exe"
elif sys.platform == "darwin":
    DEFAULT_RT_PATH = "/Applications/RawTherapee.app/Contents/MacOS/rawtherapee-cli"
else:
    DEFAULT_RT_PATH = "/usr/bin/rawtherapee-cli"

# Values here reach new installs only: an existing faststack.ini keeps its own.
DEFAULT_CONFIG = {
    "core": {
        # A new install gets 1.5 to 6 depending on the computer's memory; see
        # _suggested_cache_size_gb().
        "cache_size_gb": "1.5",
        "prefetch_radius": "20",
        # Photos per second while an arrow key is held (1 to 30).
        "navigation_rate_fps": "30.0",
        # Stretch the held-key cadence when decoding falls behind (and relax
        # back to navigation_rate_fps once the look-ahead buffer refills) so
        # motion slows smoothly instead of hitching on decode waits.
        "navigation_adaptive_pacing": "True",
        # Total decode workers (speculative + 1 reserved demand worker).
        # 0 = auto: ~3/4 of logical cores, clamped to [2, 16]. Override for
        # throughput tuning; decode and color transforms release the GIL.
        "prefetch_workers": "0",
        # Speculative decodes allowed to RUN while latency-sensitive foreground
        # work is active (startup first frame, background save, settled preview
        # refinement). The reserved demand worker is never throttled. 0 pauses
        # new speculative decodes until the foreground work finishes; a value at
        # or above the speculative pool size keeps the old full concurrency.
        "prefetch_constrained_workers": "2",
        "held_navigation_quality": "balanced",
        # Resolution of the in-editor preview master, as a long-edge pixel
        # count. Sliders and quick-adjust keys render from that buffer, so
        # anything smaller than the image area on screen looks soft until the
        # settled full-resolution pass replaces it. 0 = auto: match the image
        # area in physical pixels (clamped to 4096), which removes the
        # soft-then-sharp swap entirely and costs more CPU and RAM per render.
        # Set a fixed value (1920, 2560, ...) to trade sharpness back for
        # responsiveness on a slow machine with a high-resolution screen.
        "editor_preview_long_edge": "0",
        "navigation_repeat_delay_ms": "500",
        "theme": "dark",
        "default_directory": "",
        # Last directory that was open, persisted across clean exits so that
        # launching with no argument resumes where you left off. Only used when
        # default_directory is unset or no longer present.
        "last_directory": "",
        "optimize_for": "speed",  # "speed" or "quality"
        # Set once external-tool auto-detection has run, so we don't re-scan the
        # filesystem for Helicon/image editor/RawTherapee on every launch.
        "external_tools_detected": "False",
        "external_tools_detection_version": "0",
        # --- Auto Levels Configuration ---
        #
        # Behavior:
        #   Auto Levels are triggered when the user explicitly clicks "Auto Levels" in the
        #   image editor or uses the "Quick Auto Levels" hotkey.
        #
        # Algorithm:
        #   1. Compute black/white points by clipping `auto_level_threshold` percent of pixels
        #      at the dark and light ends of the histogram.
        #   2. Construct a levels transform to map these points to 0 and 255.
        #   3. Blend the transformed image with the original using `auto_level_strength`.
        #   4. If `auto_level_strength_auto` is True, `auto_level_strength` acts as a maximum;
        #      the system will automatically reduce the applied strength if the computed
        #      transform would cause excessive clipping or color instability.
        #
        # Practical Tuning:
        #   - auto_level_threshold: A percentage.
        #     Higher values (e.g. 5 = 5%) increase contrast but risk hard clipping.
        #     Lower values (e.g. 0.1 = 0.1%) are gentler and preserve more dynamic range.
        #   - auto_level_strength: 1.0 applies the full mathematical correction. Lower values
        #     blend the result for a subtler effect.
        #   - auto_level_black_threshold: same units, shadow end only. 0 means
        #     "follow auto_level_threshold". The black point can never sit above
        #     this percentile of luma, so this is the ONLY setting that deepens
        #     blacks — auto_level_channel_budget loosens the per-channel cap but
        #     cannot raise that ceiling. Raise it (1-3) if backgrounds that
        #     should read as black come out grey; it clips that share of the
        #     darkest pixels, so shadow detail goes with them.
        #   - auto_level_white_threshold: same units, highlight end only. 0 means
        #     "follow auto_level_threshold". Lower it (e.g. 0.01) when auto
        #     levels brightens too far and blows highlights. While set, it also
        #     caps the midtone lift so it cannot roll the white point toward
        #     white. A dark photo with no bright pixels is still stretched
        #     all the way up.
        "auto_level_threshold": "0.005",
        "auto_level_black_threshold": "0.01",
        "auto_level_white_threshold": "0",
        "auto_level_strength": "1.0",
        "auto_level_strength_auto": "True",
        "auto_vibrance_enabled": "True",
        "auto_add_edited_to_batch": "True",
        # The new-user tour (Help > Take the Tour). "True" for a faststack.ini
        # from before the tour existed; a new one starts with "False".
        "tour_seen": "True",
    },
    "helicon": {
        "exe": "C:\\Program Files\\Helicon Software\\Helicon Focus 8\\HeliconFocus.exe",
        "args": "",
    },
    "stack_versions": {
        # Improve Stack: which versions to make, in the order V shows them.
        # openfocus_a, openfocus_b, openfocus_c and dtcwt stack the JPG
        # frames; raw stacks the RAW frames in 16-bit.
        "methods": "openfocus_b, openfocus_c, dtcwt, raw",
    },
    "photoshop": {
        "exe": "C:\\Program Files\\Adobe\\Adobe Photoshop 2026\\Photoshop.exe",
        "args": "",
        # Put the EXIF (capture time, GPS, camera) back into JPGs the editor
        # saves without it, from the photo's RAW or source JPG. PhotoCraft
        # saves none. Only the EXIF segment of the file is rewritten.
        "restore_exif": "True",
    },
    "color": {
        "mode": "none",  # Options: "none", "saturation", "icc"
        "saturation_factor": "0.85",  # For 'saturation' mode: 0.0-1.0, lower = less saturated
        "monitor_icc_path": "",  # For 'icc' mode: path to monitor ICC profile
    },
    "awb": {
        "mode": "lab",  # "lab" or "rgb"
        "strength": "1.0",
        "warm_bias": "6",
        "tint_bias": "0",
        "luma_lower_bound": "30",
        "luma_upper_bound": "220",
        "rgb_lower_bound": "5",
        "rgb_upper_bound": "250",
        # How much of the light's blue (or yellow) a color chart takes out:
        # 1 makes its greys neutral, 0 leaves the camera's balance.
        "chart_strength": "0.3",
    },
    "rawtherapee": {
        "exe": DEFAULT_RT_PATH,
        # R (open in RawTherapee's editor): the GUI to launch. Empty means the
        # GUI sibling of "exe" (rawtherapee-cli -> rawtherapee) or rawtherapee
        # on PATH. Lets R open a fork while RAW develop and W keep using "exe".
        "editor_exe": "",
        "args": "",
        # W (RAW white balance): RawTherapee's [White Balance] Setting and the
        # JPEG quality of the JPG it writes. "Auto" works on every version;
        # 5.9+ also takes "autold" (RGB grey) or "autitcgreen".
        "awb_method": "Auto",
        "awb_jpeg_quality": "95",
        # W: "auto" renders again with highlight compression when the first
        # render clips; "off" never does; a number (0-500) always uses it.
        "awb_highlights": "auto",
        # RAW develop: pick RawTherapee's bundled "Auto-Matched Curve" profile
        # by ISO (Low below iso_medium_from, High from iso_high_from). Off, or
        # a -p/-d in "args", keeps RawTherapee's neutral or chosen profile.
        "auto_profile": "true",
        "iso_medium_from": "800",
        "iso_high_from": "3200",
    },
    "raw": {
        "source_dir": "",
        "secondary_source_dir": "",
        "additional_source_dirs": "",
        "mirror_base": "",
    },
    "updates": {
        "check_for_updates": "true",
        # Automatic checks are paced separately for reached-GitHub and
        # failed-to-reach-GitHub attempts; see faststack/updater.py.
        "last_successful_update_check": "",
        "last_failed_update_check": "",
        "last_ignored_version": "",
    },
    # Actions -> iNaturalist upload. Credentials live in the OS keyring, not
    # here (see faststack/inat/credentials.py).
    "inat": {
        # Grouping: a new observation starts after this many minutes between
        # photos, or a GPS move larger than distance_meters.
        "time_gap_minutes": "5",
        "distance_meters": "22",
        # Warn when the EXIF fixes inside one card disagree by more than this.
        "spread_warning_meters": "50",
        # OpenStreetMap tile cache for the location picker. Empty dir = the app
        # data folder; 0 MB = size the cache from free disk space.
        "tile_cache_dir": "",
        "tile_cache_mb": "0",
        "geoprivacy": "open",
        "inat_login": "",
    },
}


def _total_memory_gb() -> float:
    """Physical memory in GB, or 0.0 when the system does not say."""
    try:
        if os.name == "nt":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(MemoryStatus)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return 0.0
            return status.ullTotalPhys / 1024**3
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 1024**3
    except (AttributeError, OSError, ValueError):
        return 0.0


def _suggested_cache_size_gb() -> str:
    """Image cache for a new install: an eighth of the memory, 1.5 to 6 GB."""
    return f"{min(6.0, max(1.5, _total_memory_gb() / 8)):.1f}"


class AppConfig:
    """Manages application configuration backed by an INI file."""

    def __init__(self):
        self.config_path = get_app_data_dir() / "faststack.ini"
        self._write_lock_path = self.config_path.with_suffix(".ini.lock")
        self.config = configparser.ConfigParser(interpolation=None)
        self._changed_options: set[tuple[str, str]] = set()
        self._removed_options: set[tuple[str, str]] = set()
        self._invalid_value_warned: set[tuple[str, str]] = set()
        self.load()

    def load(self):
        """Loads the config, creating it with defaults if it doesn't exist."""
        if not self.config_path.exists():
            log.info("Creating default config at %s", self.config_path)
            self.config.read_dict(DEFAULT_CONFIG)
            for section, keys in DEFAULT_CONFIG.items():
                for key in keys:
                    self._changed_options.add((section, key))
            self.config.set("core", "cache_size_gb", _suggested_cache_size_gb())
            self.config.set("core", "tour_seen", "False")
            config_changed = True
            newly_created = True
        else:
            log.info("Loading config from %s", self.config_path)
            try:
                # utf-8-sig: Windows editors may put a byte-order mark first.
                with self.config_path.open("r", encoding="utf-8-sig") as config_file:
                    self.config.read_file(config_file)
            except (OSError, UnicodeDecodeError, configparser.Error) as exc:
                log.warning(
                    "Could not read config %s; preserving it and recovering defaults: %s",
                    self.config_path,
                    exc,
                )
                self.config = configparser.ConfigParser(interpolation=None)
                self.config.read_dict(DEFAULT_CONFIG)
                for section, keys in DEFAULT_CONFIG.items():
                    for key in keys:
                        self._changed_options.add((section, key))
            config_changed = False
            newly_created = False
            # Ensure all sections and keys exist
            for section, keys in DEFAULT_CONFIG.items():
                if not self.config.has_section(section):
                    self.config.add_section(section)
                    config_changed = True
                for key, value in keys.items():
                    if not self.config.has_option(section, key):
                        self.set(section, key, value)
                        config_changed = True

        if self._migrate_update_settings():
            config_changed = True

        # Auto-detect external tool paths only once: on first run, or a one-time
        # migration for configs created before detection existed. Doing this on
        # every launch would re-scan the filesystem (slow on WSL/network mounts)
        # and could silently replace a path the user configured.
        # Bumping _EXTERNAL_TOOL_DETECTION_VERSION re-runs detection once for
        # existing configs, so new detectors (e.g. the GIMP fallback) apply.
        detection_needed = (
            newly_created
            or not self.getboolean("core", "external_tools_detected", fallback=False)
            or self.getint("core", "external_tools_detection_version", fallback=0)
            < _EXTERNAL_TOOL_DETECTION_VERSION
        )
        if detection_needed:
            if self._detect_external_tool_paths():
                config_changed = True
            self.set("core", "external_tools_detected", "True")
            self.set(
                "core",
                "external_tools_detection_version",
                str(_EXTERNAL_TOOL_DETECTION_VERSION),
            )
            config_changed = True

        if config_changed:
            self.save()

    def _migrate_update_settings(self) -> bool:
        """Move legacy [updates] keys onto the current schema.

        FastStack used to store a single ``last_check_at`` that was written
        before the network call, so one failed check silenced the updater for
        24 hours. That timestamp now becomes ``last_successful_update_check``
        (the closest honest reading of it) and the legacy key is dropped.

        ``auto_update`` is also removed: FastStack never installed updates by
        itself, and the setting only existed to back a permanently disabled
        checkbox. Returns True when the config was modified.
        """
        if not self.config.has_section("updates"):
            return False

        changed = False
        legacy_check = self.config.get("updates", "last_check_at", fallback="").strip()
        current = self.config.get(
            "updates", "last_successful_update_check", fallback=""
        ).strip()
        if legacy_check and not current:
            self.set("updates", "last_successful_update_check", legacy_check)
            changed = True

        for dead_key in ("last_check_at", "auto_update"):
            if self.config.has_option("updates", dead_key):
                self.config.remove_option("updates", dead_key)
                self._removed_options.add(("updates", dead_key))
                self._changed_options.discard(("updates", dead_key))
                changed = True

        return changed

    def _detect_external_tool_paths(self) -> bool:
        """Fill in external tool paths that are not configured yet.

        Only a tool whose configured value is empty or still the bundled default
        placeholder is auto-detected. A path the user set is never overwritten,
        even when it is currently missing (e.g. on an unplugged drive).
        """
        changed = False

        for section, detector in _TOOL_DETECTORS.items():
            current_path = self.get(section, "exe")
            if _existing_file(current_path):
                continue  # configured path resolves; leave it untouched

            default_path = DEFAULT_CONFIG.get(section, {}).get("exe", "")
            if current_path and current_path != default_path:
                # User configured a custom path that is currently missing —
                # respect it rather than silently replacing it.
                continue

            detected_path = detector()
            if detected_path and detected_path != current_path:
                log.info("Detected %s path: %s", _TOOL_LABELS[section], detected_path)
                self.set(section, "exe", detected_path)
                changed = True

        return changed

    def _snapshot_in_memory_config(self) -> configparser.ConfigParser:
        """Copy every section/key currently loaded into a fresh parser."""
        snapshot = configparser.ConfigParser(interpolation=None)
        for section in self.config.sections():
            snapshot.add_section(section)
            for key, value in self.config.items(section, raw=True):
                snapshot.set(section, key, value)
        return snapshot

    def _read_latest_config(self) -> configparser.ConfigParser | None:
        if not self.config_path.exists():
            return configparser.ConfigParser(interpolation=None)
        latest = configparser.ConfigParser(interpolation=None)
        try:
            with self.config_path.open("r", encoding="utf-8-sig") as config_file:
                latest.read_file(config_file)
        except (OSError, UnicodeDecodeError, configparser.Error) as exc:
            log.warning("Current config is unreadable and cannot be merged: %s", exc)
            return None
        return latest

    def _atomic_write(self, parser: configparser.ConfigParser) -> None:
        temp_path = self.config_path.with_name(
            f".{self.config_path.name}.{uuid.uuid4().hex}.tmp"
        )
        try:
            with temp_path.open("w", encoding="utf-8") as config_file:
                parser.write(config_file)
                config_file.flush()
                os.fsync(config_file.fileno())
            os.replace(temp_path, self.config_path)
            _fsync_directory(self.config_path.parent)
        finally:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                log.debug("Could not clean config temp file %s", temp_path)

    def save(self) -> bool:
        """Merge changed keys and atomically persist the current configuration."""
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            with _config_write_lock(self._write_lock_path):
                latest = self._read_latest_config()
                if latest is None:
                    if self.config_path.exists():
                        backup = self.config_path.with_name(
                            f"{self.config_path.name}.unreadable-{time.time_ns()}.bak"
                        )
                        shutil.copy2(self.config_path, backup)
                        log.warning("Preserved unreadable config as %s", backup)
                    # Rebuild from the settings this process is running with,
                    # not from an empty parser: otherwise only the keys changed
                    # this session would survive, both on disk and in memory.
                    latest = self._snapshot_in_memory_config()

                for section, key in self._removed_options:
                    if latest.has_section(section):
                        latest.remove_option(section, key)
                for section, key in self._changed_options:
                    if not latest.has_section(section):
                        latest.add_section(section)
                    latest.set(section, key, self.config.get(section, key))

                self._atomic_write(latest)

            self.config = latest
            self._changed_options.clear()
            self._removed_options.clear()
            log.debug("Saved config to %s", self.config_path)
            return True
        except (OSError, configparser.Error) as e:
            log.error("Failed to save config to %s: %s", self.config_path, e)
            return False

    @overload
    def get(self, section, key, fallback: None = None) -> str | None: ...
    @overload
    def get(self, section, key, fallback: str) -> str: ...

    def get(self, section, key, fallback=None):
        """Return a config value as a string."""
        return self.config.get(section, key, fallback=fallback)

    @overload
    def getint(self, section, key, fallback: None = None) -> int | None: ...
    @overload
    def getint(self, section, key, fallback: int) -> int: ...

    def getint(self, section, key, fallback=None):
        """Return a config value as an integer."""
        return self._get_typed("int", int, section, key, fallback)

    @overload
    def getfloat(self, section, key, fallback: None = None) -> float | None: ...
    @overload
    def getfloat(self, section, key, fallback: float) -> float: ...

    def getfloat(self, section, key, fallback=None):
        """Return a config value as a float."""
        return self._get_typed("float", float, section, key, fallback)

    @overload
    def getboolean(self, section, key, fallback: None = None) -> bool | None: ...
    @overload
    def getboolean(self, section, key, fallback: bool) -> bool: ...

    def getboolean(self, section, key, fallback=None):
        """Return a config value as a boolean."""
        return self._get_typed("boolean", self._parse_boolean, section, key, fallback)

    @staticmethod
    def _parse_boolean(value: str) -> bool:
        lowered = str(value).strip().lower()
        if lowered not in configparser.ConfigParser.BOOLEAN_STATES:
            raise ValueError(f"Not a boolean: {value}")
        return configparser.ConfigParser.BOOLEAN_STATES[lowered]

    def _get_typed(self, kind, convert, section, key, fallback):
        """Read a typed value, tolerating a malformed hand-edited entry.

        configparser only applies ``fallback`` when the option is missing; an
        unparseable value raises ValueError. A typo in faststack.ini must not
        stop the app from starting, so fall back to the caller's default (or
        the built-in default) and warn once per option instead.
        """
        getter = getattr(self.config, f"get{kind}")
        try:
            return getter(section, key, fallback=fallback)
        except ValueError:
            pass
        value = fallback
        if value is None:
            default_raw = DEFAULT_CONFIG.get(section, {}).get(key)
            if default_raw is not None:
                try:
                    value = convert(default_raw)
                except ValueError:
                    value = None
        warn_key = (section, key)
        if warn_key not in self._invalid_value_warned:
            self._invalid_value_warned.add(warn_key)
            log.warning(
                "Invalid %s value %r for [%s] %s in %s; using %r",
                kind,
                self.config.get(section, key, fallback=None),
                section,
                key,
                self.config_path,
                value,
            )
        return value

    def set(self, section, key, value):
        """Set a config value, creating the section if needed."""
        if not self.config.has_section(section):
            self.config.add_section(section)
        value = str(value)
        if self.config.get(section, key, fallback=None) == value:
            return
        self.config.set(section, key, value)
        self._changed_options.add((section, key))
        self._removed_options.discard((section, key))


# Global config instance
config = AppConfig()
