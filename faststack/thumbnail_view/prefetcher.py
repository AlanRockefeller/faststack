"""Background thumbnail decode and prefetch for grid view."""

import logging
import os
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
from threading import Lock
from typing import Callable, Dict, Iterable, Optional, Tuple

import numpy as np
from PIL import Image

import faststack.util.thumb_debug as thumb_debug
from faststack.imaging.camera_preview import read_camera_preview
from faststack.imaging.jpeg import _decode_with_retry
from faststack.imaging.orientation import apply_orientation_to_np, get_exif_orientation
from faststack.imaging.turbo import TJPF_RGB, create_turbojpeg
from faststack.io.network_fs import network_drive
from faststack.io.utils import compute_path_hash, normalize_path_key
from faststack.util.executors import create_priority_executor

log = logging.getLogger(__name__)

DEFAULT_THUMBNAIL_CACHE_BYTES = 768 * 1024 * 1024

# Thumbnails read at once from one network drive. More of them fill the
# connection, and every other file lookup then waits behind their data.
_NETWORK_READS = 2

# Optional Qt dispatch so callbacks always run on Qt thread when available
try:
    from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal
    from PySide6.QtGui import QImage

    class _ReadyEmitter(QObject):
        ready = Signal(str)

    _HAS_QT = True
except Exception:
    _ReadyEmitter = None
    _HAS_QT = False
    QCoreApplication = None
    QImage = None

# Try to initialize turbojpeg with shared discovery logic.
_tj, HAS_TURBOJPEG = create_turbojpeg()
if not HAS_TURBOJPEG:
    log.debug("TurboJPEG unavailable, using PIL for thumbnail decoding")


def _thumbnail_cache_item_size(value: object) -> int:
    """Return the memory footprint we want to charge against the cache."""
    if QImage is not None and isinstance(value, QImage):
        return value.bytesPerLine() * value.height()
    return len(value)


def _rgb_to_qimage(rgb_array: np.ndarray) -> "QImage":
    """Materialize a Qt-owned QImage from an RGB numpy array."""
    if QImage is None:
        raise RuntimeError("QImage is unavailable for thumbnail caching")

    if not rgb_array.flags.c_contiguous:
        rgb_array = np.ascontiguousarray(rgb_array)

    height, width = rgb_array.shape[:2]
    # NOTE: image_view borrows rgb_array's buffer until .copy() returns.
    # Keep rgb_array alive as a local and do not inline or reorder this sequence.
    image_view = QImage(
        rgb_array.data,
        width,
        height,
        rgb_array.strides[0],
        QImage.Format.Format_RGB888,
    )
    image = image_view.copy()
    if image.isNull():
        raise RuntimeError("Failed to materialize thumbnail QImage")
    return image


class ThumbnailPrefetcher:
    """Background thumbnail decoder with ThreadPoolExecutor.

    Features:
    - Non-blocking decode with callback on completion
    - De-duplication of in-flight jobs
    - EXIF orientation applied in exactly one place
    - Cache key: (size, path_hash, mtime_ns, source_identity)
    """

    # Priority levels
    PRIO_HIGH = 0  # Visible items
    PRIO_MED = 1  # Prefetch items

    def __init__(
        self,
        cache: "ThumbnailCache",
        on_ready_callback: Optional[Callable[[str], None]] = None,
        max_workers: int = None,
        target_size: int = 200,
        debug_timing: bool = False,
        debug_trace: bool = False,
    ):
        """Initialize the prefetcher.

        Args:
            cache: Cache to store decoded thumbnails
            on_ready_callback: Called with thumbnail_id when decode completes
            max_workers: Number of worker threads (default: min(4, cpu_count//2))
            target_size: Target thumbnail size in pixels
            debug_timing: Enable [THUMB-TIMING] log lines
            debug_trace: Enable verbose trace logs
        """
        if max_workers is None:
            max_workers = min(4, max(1, (os.cpu_count() or 4) // 2))

        self._cache = cache
        self._on_ready = on_ready_callback
        self._target_size = target_size
        self._stop_event = threading.Event()
        self._executor = create_priority_executor(
            max_workers=max_workers, thread_name_prefix="thumb"
        )

        # One set per drive: a read cannot be interrupted, so on a drive that
        # stopped answering it keeps its slot.
        self._network_slots: Dict[str, threading.BoundedSemaphore] = {}
        self._network_slots_lock = Lock()

        # Track in-flight jobs to avoid duplicates
        # Key: (size, path_hash, mtime_ns, source_identity)
        # Value: (rid, ThumbTimer)
        self._inflight: Dict[
            Tuple[int, str, int, str], Tuple[int, Optional["thumb_debug.ThumbTimer"]]
        ] = {}
        self._inflight_lock = Lock()
        self._debug_trace = debug_trace

        # Track futures for potential cancellation
        self._futures: Dict[Tuple[int, str, int, str], Future] = {}
        self._job_paths: Dict[Tuple[int, str, int, str], Path] = {}

        # If Qt is available AND a QApplication exists, forward ready notifications
        # to Qt/main thread. This prevents Qt warnings/crashes from worker-thread callbacks.
        self._ready_emitter = None
        if _HAS_QT and self._on_ready:
            try:
                if QCoreApplication.instance() is not None:
                    self._ready_emitter = (
                        _ReadyEmitter()
                    )  # created on constructing thread (should be Qt thread)
                    self._ready_emitter.ready.connect(
                        self._on_ready, Qt.QueuedConnection
                    )
            except Exception:
                self._ready_emitter = None

        # Timing stats
        self._debug_timing = debug_timing
        self._submit_count = 0

        log.info(
            "ThumbnailPrefetcher initialized with %d workers, target size %dpx",
            max_workers,
            target_size,
        )

    def submit(
        self,
        path: Path,
        mtime_ns: int,
        size: Optional[int] = None,
        source_identity: Optional[str] = None,
        priority: int = PRIO_MED,
        timer: Optional["thumb_debug.ThumbTimer"] = None,
    ) -> bool:
        """Submit a thumbnail decode job.

        Args:
            path: Path to the image file
            mtime_ns: File modification time in nanoseconds
            size: Target size (default: self._target_size)
            priority: Job priority (PRIO_HIGH, PRIO_MED)
            timer: Pre-existing timer from provider (optional)

        Returns:
            True if job was submitted, False if already in-flight or cached
        """
        # Don't accept new work once shutdown begins
        if self._stop_event.is_set():
            return False

        if size is None:
            size = self._target_size

        path_hash = compute_path_hash(path)
        identity = source_identity or str(mtime_ns)
        job_key = (size, path_hash, mtime_ns, identity)
        cache_key = f"{size}/{path_hash}/{mtime_ns}"
        if source_identity:
            cache_key += f"/{source_identity}"

        # Check cache first
        if self._cache.get(cache_key) is not None:
            return False

        if timer is None:
            timer = thumb_debug.ThumbTimer(key=cache_key, path=path, reason="prefetch")

        # Check/add to inflight set
        with self._inflight_lock:
            # If already in flight, check if we want to upgrade priority
            if job_key in self._inflight:
                existing_rid, existing_timer = self._inflight[job_key]
                if existing_timer:
                    # Capture where this request originated
                    if timer:
                        existing_timer.coalesced_from = timer.reason
                    # Update effective priority if this requested one is higher
                    if (
                        existing_timer.prio_effective is not None
                        and priority < existing_timer.prio_effective
                    ):
                        existing_timer.prio_effective = priority
                        future = self._futures.get(job_key)
                        priority_bumped = (
                            future is not None
                            and self._executor.bump_priority(future, priority)
                        )
                        if timer:
                            thumb_debug.log_trace(
                                "prio_bump",
                                rid=existing_timer.rid,
                                new_prio=priority,
                                queue_bumped=priority_bumped,
                                triggered_by_rid=timer.rid,
                            )

                if timer:
                    thumb_debug.inc("decode_coalesced")
                    thumb_debug.log_trace(
                        "coalesced", rid=timer.rid, existing_rid=existing_rid
                    )
                return False

            if timer:
                timer.t_queued = time.perf_counter()
                timer.prio_submitted = priority
                timer.prio_effective = priority
                thumb_debug.inc("decode_submitted")
                thumb_debug.log_trace(
                    "queued",
                    rid=timer.rid,
                    prio=priority,
                    qdepth=len(self._inflight) + 1,
                )

            self._inflight[job_key] = (timer.rid if timer else 0, timer)
            self._job_paths[job_key] = path
            thumb_debug.gauge("inflight", len(self._inflight))

        # Submit decode job
        try:
            self._submit_count += 1

            future = self._executor.submit(
                self._decode_worker,
                path,
                path_hash,
                mtime_ns,
                size,
                timer,
                priority=priority,
            )

            with self._inflight_lock:
                # A path-specific or global cancellation may have arrived
                # between logical registration and executor submission.
                cancelled_during_submit = job_key not in self._inflight or bool(
                    timer and timer.cancelled
                )
                if not cancelled_during_submit:
                    self._futures[job_key] = future

            if cancelled_during_submit:
                future.cancel()
                return False

            # Add callback *after* registering future. If already done, add_done_callback
            # may invoke immediately in this thread, so we want state initialized first.
            future.add_done_callback(
                lambda f: self._on_decode_done(f, job_key, cache_key, timer)
            )

            return True
        except RuntimeError:
            # Executor shutdown
            with self._inflight_lock:
                self._inflight.pop(job_key, None)
                self._job_paths.pop(job_key, None)
                thumb_debug.gauge("inflight", len(self._inflight))
            return False

    def prefetch_batch(self, entries: list, margin: int = 2):
        """Prefetch thumbnails for a batch of entries.

        Args:
            entries: List of ThumbnailEntry objects
            margin: Extra entries to prefetch beyond visible range
        """
        for entry in entries:
            if not entry.is_folder:
                self.submit(
                    entry.path,
                    entry.mtime_ns,
                    source_identity=entry.source_identity,
                )

    def _decode_worker(
        self,
        path: Path,
        path_hash: str,
        mtime_ns: int,
        size: int,
        timer: Optional["thumb_debug.ThumbTimer"] = None,
    ) -> Optional["QImage"]:
        """Decode a thumbnail, taking turns when the photo is on a network drive."""
        drive = network_drive(path)
        if drive is None:
            return self._decode_thumbnail(path, path_hash, mtime_ns, size, timer)
        with self._network_slots_lock:
            slots = self._network_slots.setdefault(
                drive, threading.BoundedSemaphore(_NETWORK_READS)
            )
        while not slots.acquire(timeout=0.2):
            if (timer and timer.cancelled) or self._stop_event.is_set():
                return None
        try:
            if (timer and timer.cancelled) or self._stop_event.is_set():
                return None
            return self._decode_thumbnail(
                path, path_hash, mtime_ns, size, timer, on_network=True
            )
        finally:
            slots.release()

    def _decode_thumbnail(
        self,
        path: Path,
        path_hash: str,
        mtime_ns: int,
        size: int,
        timer: Optional["thumb_debug.ThumbTimer"] = None,
        *,
        on_network: bool = False,
    ) -> Optional["QImage"]:
        """Worker function to decode a thumbnail.

        Returns a cache-ready QImage or None on error.
        """
        if timer:
            timer.t_worker_start = time.perf_counter()
            timer.started = True
            thumb_debug.inc("decode_started")
            thumb_debug.log_trace(
                "worker_start",
                rid=timer.rid,
                prio=getattr(timer, "prio_effective", None),
            )

        try:
            # Read and decode
            preview = None
            if on_network and path.suffix.lower() in (".jpg", ".jpeg", ".jpe"):
                with timer.stage("io") if timer else nullcontext():
                    preview = read_camera_preview(path, size)
            rgb_array = self._decode_image(
                path, size, timer=timer, jpeg_data=preview.jpeg if preview else None
            )
            if rgb_array is None and preview is not None:
                if (timer and timer.cancelled) or self._stop_event.is_set():
                    return None
                preview = None  # damaged; the photo itself may be fine
                rgb_array = self._decode_image(path, size, timer=timer)

            if rgb_array is None:
                return None

            # Check cancellation early if possible
            if (timer and timer.cancelled) or self._stop_event.is_set():
                if timer:
                    thumb_debug.log_trace(
                        "cancel_honored", rid=timer.rid, stage="after_decode"
                    )
                return None

            # Get EXIF orientation and apply (single point of orientation)
            with timer.stage("orientation") if timer else nullcontext():
                orientation = (
                    preview.orientation if preview else get_exif_orientation(path)
                )
                rgb_array = apply_orientation_to_np(rgb_array, orientation)

            # Check cancellation again
            if (timer and timer.cancelled) or self._stop_event.is_set():
                if timer:
                    thumb_debug.log_trace(
                        "cancel_honored", rid=timer.rid, stage="after_orientation"
                    )
                return None

            # Materialize a Qt-owned image once so cache hits can return immediately.
            with timer.stage("qimage") if timer else nullcontext():
                result = _rgb_to_qimage(rgb_array)

            if timer and timer.cancelled:
                thumb_debug.log_trace("cancel_too_late", rid=timer.rid)

            return result

        except Exception as e:
            if timer:
                thumb_debug.log_trace("worker_error", rid=timer.rid, error=str(e))
            log.debug("Failed to decode thumbnail for %s: %s", path, e)
            return None

    def _decode_image(
        self,
        path: Path,
        target_size: int,
        timer: Optional["thumb_debug.ThumbTimer"] = None,
        jpeg_data: Optional[bytes] = None,
    ) -> Optional[np.ndarray]:
        """Decode image to numpy array at target size.

        Uses TurboJPEG if available for faster decoding. *jpeg_data* is a
        smaller stand-in for the file, already read.
        Returns RGB uint8 array.
        """
        suffix = path.suffix.lower()

        # Try TurboJPEG for JPEG files
        if HAS_TURBOJPEG and (jpeg_data or suffix in (".jpg", ".jpeg")):
            try:
                if jpeg_data is None:
                    with timer.stage("io") if timer else nullcontext():
                        with open(path, "rb") as f:
                            jpeg_data = f.read()

                with timer.stage("decode") if timer else nullcontext():
                    # Get dimensions first
                    width, height, _, _ = _tj.decode_header(jpeg_data)

                    # Calculate scale factor for turbojpeg (powers of 2: 1, 2, 4, 8)
                    scale_factor = 1
                    while (
                        width // (scale_factor * 2) >= target_size
                        and height // (scale_factor * 2) >= target_size
                        and scale_factor < 8
                    ):
                        scale_factor *= 2

                    # Decode with scaling
                    scaling_factor = (1, scale_factor)
                    rgb = _decode_with_retry(
                        jpeg_data,
                        source_path=str(path),
                        decoder=_tj,
                        pixel_format=TJPF_RGB,
                        scaling_factor=scaling_factor,
                        # Grid thumbnails are already spread across this pool's
                        # own workers and carry their own visible/prefetch
                        # priority. Splitting them into the shared RST pool at
                        # foreground priority would throw that distinction away
                        # and crowd out demand and editor decodes.
                        use_rst_parallel=False,
                    )

                # Further resize with PIL if needed
                h, w = rgb.shape[:2]
                if w > target_size or h > target_size:
                    with timer.stage("resize") if timer else nullcontext():
                        pil_img = Image.fromarray(rgb)
                        pil_img.thumbnail(
                            (target_size, target_size), Image.Resampling.LANCZOS
                        )
                        rgb = np.array(pil_img)

                return rgb

            except Exception as e:
                log.debug(
                    "TurboJPEG decode failed for %s, falling back to PIL: %s", path, e
                )

        # Fallback to PIL
        try:
            with timer.stage("decode") if timer else nullcontext():
                with Image.open(BytesIO(jpeg_data) if jpeg_data else path) as pil_img:
                    # Convert to RGB if needed
                    if pil_img.mode != "RGB":
                        pil_img = pil_img.convert("RGB")

                    # Resize
                    pil_img.thumbnail(
                        (target_size, target_size), Image.Resampling.LANCZOS
                    )
                    return np.array(pil_img)

        except Exception as e:
            log.debug("PIL decode failed for %s: %s", path, e)
            return None

    def _on_decode_done(
        self,
        future: Future,
        job_key: Tuple[int, str, int],
        cache_key: str,
        timer: Optional["thumb_debug.ThumbTimer"],
    ):
        """Callback when decode completes."""
        # Always remove bookkeeping first to avoid stranding entries
        with self._inflight_lock:
            self._inflight.pop(job_key, None)
            thumb_debug.gauge("inflight", len(self._inflight))
            if self._futures.get(job_key) is future:
                del self._futures[job_key]
            self._job_paths.pop(job_key, None)

        if timer:
            timer.t_done = time.perf_counter()

        # Then bail if shutting down
        if self._stop_event.is_set():
            if timer:
                thumb_debug.inc("decode_cancelled")
                thumb_debug.log_trace("cancelled", rid=timer.rid, factor="shutdown")
            return

        try:
            # If cancelled, don't call result()
            if future.cancelled() or (timer and timer.cancelled):
                if timer:
                    thumb_debug.inc("decode_cancelled")
                    event = (
                        "cancelled_midflight"
                        if timer.started
                        else "cancelled_before_start"
                    )
                    thumb_debug.log_trace(event, rid=timer.rid)
                return

            cached_image = future.result()
            if cached_image is not None:
                # Store in cache
                self._cache.put(cache_key, cached_image)

                if timer:
                    thumb_debug.inc("decode_done_ok")
                    thumb_debug.log_trace("completed", rid=timer.rid)
                    timer.log_timing(cache="miss")

                # Notify ready
                if self._on_ready:
                    # If Qt emitter exists, this will run callback on Qt thread.
                    if self._ready_emitter is not None:
                        self._ready_emitter.ready.emit(cache_key)
                    else:
                        self._on_ready(cache_key)

        except Exception as e:
            log.debug("Thumbnail decode failed: %s", e)

    def cancel_all(self):
        """Cancel all pending jobs."""
        # Snapshot under lock, cancel outside lock to avoid deadlock:
        # Future.cancel() can synchronously run callbacks.
        with self._inflight_lock:
            futures = list(self._futures.values())
            inflight_timers = [t for _, t in self._inflight.values()]
            self._futures.clear()
            self._job_paths.clear()
            self._inflight.clear()
            thumb_debug.gauge("qdepth", 0)
            thumb_debug.gauge("inflight", 0)

        for timer in inflight_timers:
            if timer is not None:
                timer.cancelled = True
                thumb_debug.log_trace("cancel_requested", rid=timer.rid)

        for f in futures:
            try:
                f.cancel()
            except Exception:
                pass

    def cancel_paths(self, paths: Iterable[Path | str]) -> None:
        """Cancel queued or running thumbnail work for specific source paths."""
        path_keys = {normalize_path_key(path) for path in paths if path is not None}
        if not path_keys:
            return

        with self._inflight_lock:
            cancelled = []
            for job_key, path in list(self._job_paths.items()):
                if normalize_path_key(path) not in path_keys:
                    continue
                future = self._futures.pop(job_key, None)
                _rid, timer = self._inflight.pop(job_key, (0, None))
                self._job_paths.pop(job_key, None)
                cancelled.append((future, timer))
            thumb_debug.gauge("qdepth", len(self._inflight))
            thumb_debug.gauge("inflight", len(self._inflight))

        for future, timer in cancelled:
            if timer is not None:
                timer.cancelled = True
                thumb_debug.log_trace("cancel_requested", rid=timer.rid)
            if future is not None:
                try:
                    future.cancel()
                except Exception:
                    pass

    def shutdown(self):
        """Shutdown the executor."""
        self._stop_event.set()
        self.cancel_all()
        # cancel_futures=True cancels queued tasks immediately (Py3.9+)
        self._executor.shutdown(wait=False, cancel_futures=True)
        log.info("ThumbnailPrefetcher shutdown")


class ThumbnailCache:
    """Simple size-aware LRU cache for thumbnails with dual capacity limit.

    Limits:
    - max_bytes: Maximum total bytes
    - max_items: Maximum number of items
    """

    def __init__(
        self,
        max_bytes: int = DEFAULT_THUMBNAIL_CACHE_BYTES,
        max_items: int = 5000,
        size_of: Callable[[object], int] = _thumbnail_cache_item_size,
    ):
        self._max_bytes = max_bytes
        self._max_items = max_items
        self._size_of = size_of
        self._cache: Dict[str, Tuple[object, int]] = OrderedDict()
        self._current_bytes = 0
        self._lock = Lock()

    def get(self, key: str) -> Optional[object]:
        """Get item from cache, returns None if not found."""
        with self._lock:
            if key not in self._cache:
                return None
            # Move to end (most recently used)
            self._cache.move_to_end(key, last=True)
            return self._cache[key][0]

    def put(self, key: str, value: object):
        """Put item in cache, evicting if necessary."""
        with self._lock:
            value_size = self._size_of(value)
            # If already present, remove old entry logic by just updating (OrderedDict handles key existence)
            # But we must update _current_bytes first if it exists
            if key in self._cache:
                _, old_size = self._cache[key]
                self._current_bytes -= old_size
                self._cache.move_to_end(key, last=True)

            self._cache[key] = (value, value_size)
            self._current_bytes += value_size

            # Evict if over limits
            while (
                self._current_bytes > self._max_bytes
                or len(self._cache) > self._max_items
            ):
                # Pop oldest (first item)
                _, (_, oldest_size) = self._cache.popitem(last=False)
                self._current_bytes -= oldest_size

    def discard(self, key: str) -> bool:
        """Remove a single entry if present. No-op if missing.

        Returns True if the key was present and removed, False otherwise.
        """
        with self._lock:
            try:
                _, size = self._cache.pop(key)
            except KeyError:
                return False
            self._current_bytes -= size
            return True

    def clear(self):
        """Clear the cache."""
        with self._lock:
            self._cache.clear()
            self._current_bytes = 0

    @property
    def size(self) -> int:
        """Current number of items."""
        return len(self._cache)

    @property
    def bytes_used(self) -> int:
        """Current bytes used."""
        return self._current_bytes
