# SPDX-FileCopyrightText: 2026 WDNDXLTX
# SPDX-License-Identifier: GPL-3.0-only
#
# This file is part of MinePick Launcher.
#
# MinePick Launcher is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.
#
# MinePick Launcher is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with MinePick Launcher. If not, see <https://www.gnu.org/licenses/>.

"""Generic downloader: concurrency, resumable transfers (Range + keeping .part), sha1/sha256 verification, retry, progress callbacks.

Segmented transfers are opt-in through config ``download_segments`` (default 1 = the historical
one-stream-per-file behaviour). A probe decides whether the server really serves byte ranges, and only
then is the file split into parallel Range requests. Every way that probe or a shard can go wrong
degrades to the single-stream path: a server that cannot do ranges ends up slower, never broken.

Packaging/sandbox compatibility notes:
- don't use tempfile.mkdtemp (the sandbox locks random-suffix directories); the temporary files are
  <target>.part (the single stream, or the merged result) and <target>.partN (shard N of a segmented run);
- on network failure the partial files are kept, so the next attempt resumes from each offset via Range
  (discarded on verification failure);
- only a thread pool is used (no multiprocessing.freeze_support needed under PyInstaller --onefile);
- all target paths are provided by the caller (the user data directory is resolved at runtime, not via __file__);
- the batches run on `concurrent.futures.ThreadPoolExecutor`, **not** on Qt's `QThreadPool`, so a caller that
  has to stop them before tearing its own objects down uses :func:`cancel_all_downloads` plus
  :func:`wait_for_downloads` - waiting on the Qt pool alone never reaches these threads. A caller that
  stops a download *because the user asked* uses :func:`cancel_current_downloads` instead (same
  cooperative stop, but reversible: :func:`clear_cancellation` makes the launcher able to download
  again, which a shutdown latch must never do).
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from glob import escape
from pathlib import Path

import httpx
import tenacity

from launcher.i18n import describe_network_error, tr_core
from launcher.meta import sources
from launcher.meta.manifest import _new_client

CHUNK = 64 * 1024
# A shard shorter than this is not worth a request of its own: it only adds round trips
MIN_SEGMENT_BYTES = 1024 * 1024
# Upper bound on the shard pool of one file. The configured shard count is clamped to the batch
# concurrency for the same reason: a file's shards share that batch's worker slots.
MAX_SEGMENT_WORKERS = 8
# How often a segmented transfer re-reads the shard sizes to report progress
PROGRESS_INTERVAL = 0.2

logger = logging.getLogger(__name__)


class DownloadError(Exception):
    """Download failure (user-facing message)."""


class DownloadCancelled(Exception):
    """The process is shutting down, so the transfer stopped where it was.

    Deliberately *not* a subclass of :class:`DownloadError`: a cancelled batch is not a failed download and
    must not be reported to the user as one. The bytes already on disk stay in the `.part` files, so the
    next launch resumes from them exactly like any other interrupted transfer.
    """


class _RangesUnsupported(Exception):
    """The server answered a Range request with the whole file, or not at all: shards cannot work here.

    Deliberately outside the retried exception types: retrying a server that ignores Range hands back
    the entire file again, so this has to fall back to a single stream right away.
    """


class _SegmentMismatch(Exception):
    """The shards do not add up to the announced length, so merging them would produce a broken file."""


@dataclass(frozen=True)
class DownloadTask:
    url: str
    dest: Path
    sha1: str | None = None
    size: int | None = None
    sha256: str | None = None


@dataclass
class DownloadProgress:
    done_bytes: int = 0
    total_bytes: int = 0
    done_files: int = 0
    total_files: int = 0
    current: str = ""


@dataclass
class DownloadResult:
    downloaded: int = 0
    skipped: int = 0
    bytes: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class _RangeInfo:
    """What the probe learned about one URL."""

    supported: bool = False
    total: int | None = None
    etag: str = ""


def _strong_etag(headers: httpx.Headers) -> str:
    """Only a strong validator can identify byte-for-byte identical representations."""
    value = headers.get("ETag", "").strip()
    return value if len(value) >= 2 and value.startswith('"') and value.endswith('"') else ""


def sha1_file(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify(path: Path, sha1: str | None, size: int | None, sha256: str | None = None) -> bool:
    """Whether the file exists and passes verification (a single read computes the needed digests)."""
    try:
        stat = path.stat()
    except OSError:
        return False
    if size is not None and stat.st_size != size:
        return False
    if sha1 is None and sha256 is None:
        return True
    digest1 = hashlib.sha1() if sha1 is not None else None
    digest256 = hashlib.sha256() if sha256 is not None else None
    try:
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(CHUNK), b""):
                if digest1 is not None:
                    digest1.update(chunk)
                if digest256 is not None:
                    digest256.update(chunk)
    except OSError:
        return False
    if digest1 is not None and digest1.hexdigest() != sha1:
        return False
    return digest256 is None or digest256.hexdigest() == sha256


def _content_length(headers: httpx.Headers) -> int | None:
    value = headers.get("Content-Length")
    return int(value) if (value or "").isdigit() else None


def _timeout_kwargs(timeout: httpx.Timeout | None) -> dict[str, httpx.Timeout]:
    """Per-request timeout override; empty when the client's configured timeout is the right one."""
    return {"timeout": timeout} if timeout is not None else {}


def _content_range_total(headers: httpx.Headers) -> int | None:
    """Total resource length from Content-Range ("bytes 0-0/1234"); None when it is "*" or absent."""
    _, _, total = (headers.get("Content-Range") or "").partition("/")
    total = total.strip()
    return int(total) if total.isdigit() else None


def _probe_ranges(
    client: httpx.Client, url: str, timeout: httpx.Timeout | None = None
) -> _RangeInfo:
    """Whether the server serves byte ranges, plus the resource length when one is announced.

    HEAD first (cheap, no body). When that is rejected, or answers without Content-Length, or does not
    advertise ``Accept-Ranges: bytes``, a one-byte GET decides it: a 206 there is proof enough even for
    a server that never advertises the capability, while a 200 is the answer we are looking for in the
    other direction. Every failure mode returns "not supported" and is not an error of the download.
    """
    kwargs = _timeout_kwargs(timeout)
    try:
        head = client.head(url, headers={"Accept-Encoding": "identity"}, **kwargs)
    except httpx.HTTPError:
        head = None
    if head is not None:
        accepts = "bytes" in (head.headers.get("Accept-Ranges") or "").lower()
        total = _content_length(head.headers)
        if accepts and total is not None:
            return _RangeInfo(supported=True, total=total, etag=_strong_etag(head.headers))
    try:
        headers = {"Range": "bytes=0-0", "Accept-Encoding": "identity"}
        with client.stream("GET", url, headers=headers, **kwargs) as response:
            if response.status_code == 206:
                return _RangeInfo(
                    supported=True,
                    total=_content_range_total(response.headers),
                    etag=_strong_etag(response.headers),
                )
            if response.status_code == 200:
                return _RangeInfo(supported=False, total=_content_length(response.headers))
    except httpx.HTTPError:
        pass
    return _RangeInfo()


def _segment_file(part: Path, index: int) -> Path:
    return part.with_name(part.name + str(index))


def _part_files(part: Path, segments: int) -> list[Path]:
    """Every temporary file a download of this target can leave behind.

    The single-stream `.part`, the shards `.part0..N-1`, and any shard number beyond the current
    setting: lowering the shard count must not strand the leftovers of a higher one, so the search
    widens rather than trusting `segments` alone.
    """
    bound = max(segments, MAX_SEGMENT_WORKERS) * 4
    found: list[Path] = []
    for candidate in part.parent.glob(escape(part.name) + "*"):
        suffix = candidate.name[len(part.name):]
        if suffix in ("", ".plan") or (suffix.isdigit() and int(suffix) < bound):
            found.append(candidate)
    return found


def _discard_parts(part: Path, segments: int) -> None:
    """Remove every temporary file of this target: a failed download must not leave garbage behind."""
    for path in _part_files(part, segments):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("无法清理临时分片: %s", path)


def _prepare_shards(
    task: DownloadTask, part: Path, spans: list[tuple[int, int]], etag: str
) -> Path:
    """Bind numbered shards to the resource and exact byte intervals that produced them."""
    marker = part.with_name(part.name + ".plan")
    # Never write a possibly signed URL to disk. The last span also identifies the total.
    plan = json.dumps([task.url, task.sha1, task.sha256, etag, spans]).encode()
    fingerprint = hashlib.sha256(plan).hexdigest().encode("ascii")
    if task.sha1 or task.sha256 or etag:
        try:
            if marker.read_bytes() == fingerprint:
                return marker
        except FileNotFoundError:
            pass
    # Fail closed on a locked shard. Never publish a new plan over bytes we could not remove.
    # A crash during the marker write is safe: no worker starts until the write completes.
    for path in _part_files(part, len(spans)):
        path.unlink(missing_ok=True)
    marker.write_bytes(fingerprint)
    return marker


def _merge_segments(shards: list[Path], part: Path, total: int) -> None:
    """Concatenate the shards into `part` in order, or raise when they do not cover the announced length."""
    merged = 0
    for shard in shards:
        try:
            merged += shard.stat().st_size
        except OSError:
            break
    if merged != total:
        raise _SegmentMismatch(f"分片合计 {merged} != {total}")
    # Always start the merge from an empty `.part`: bytes left there by an older single-stream attempt
    # would otherwise be prepended to the merged file.
    part.unlink(missing_ok=True)
    with part.open("wb") as out:
        for shard in shards:
            with shard.open("rb") as src:
                shutil.copyfileobj(src, out, CHUNK)
    for shard in shards:
        try:
            shard.unlink(missing_ok=True)
        except OSError:
            logger.warning("无法清理临时分片: %s", shard)


class _SpeedLimiter:
    """Global rate limit: sleep by write volume to top up the budget (token-bucket approximation, shared across threads)."""

    def __init__(self, limit_kb: int) -> None:
        self.limit = limit_kb * 1024
        self.lock = threading.Lock()
        self.last = time.monotonic()

    def throttle(self, nbytes: int) -> None:
        if self.limit <= 0:
            return
        with self.lock:
            now = time.monotonic()
            elapsed = max(now - self.last, 1e-6)
            self.last = now
            budget = elapsed * self.limit
            overshoot = nbytes - budget
            if overshoot > 0:
                time.sleep(min(overshoot / self.limit, 5.0))


_active_downloads = 0

# Cancellation and drain state. One process-wide flag is enough: quitting is not per-download, and a
# single flag cannot be left behind by a batch that ended abnormally. The count is the number of
# *worker threads* currently inside a transfer, so a waiter can tell "still writing to disk" from
# "finished" without guessing.
_cancelled = threading.Event()
_drain = threading.Condition()
_in_flight = 0
# Set only by cancel_all_downloads(): a "no new transfer may start" latch that outlives the flag above.
_shutting_down = False
# Set only by cancel_current_downloads(): the user stopped a running transfer (a task's cancel button).
# Unlike the shutdown latch this one is meant to be cleared again - by clear_cancellation() when the
# cancelled install has unwound, or by the next install starting - because the launcher keeps running.
_user_cancelled = False


class _CancelScope:
    """Run one unit of transfer work as a cancellable, countable unit.

    Entering bumps the public activity count and raises immediately when the process is already
    shutting down (nothing is started just to be stopped) or when the user cancelled the install this
    batch belongs to. Otherwise it clears the cancellation flag: a flag left over from an earlier
    cancellation must not abort a batch that is only starting now (the GUI queues several downloads,
    and the first one to be cancelled can leave the flag set while the next one is still on its way).

    That clear is deliberately not unconditional. ``cancel_current_downloads`` sets ``_user_cancelled``
    as well as the flag, so an install that is cancelled between two of its batches does not get to
    start the next one as if nothing had happened; the latch lives exactly as long as the cancelled
    install (the GUI clears it when that install's worker has ended). ``cancel_all_downloads`` keeps
    its own, permanent latch on top: after the process has decided to quit, nothing starts again.

    Leaving always releases the count, and turns a cancellation that arrived *during* the block into an
    exception, even when the block happened to reach its normal end: a batch that finished in the same
    instant the user cancelled must still not be installed.
    """

    def __enter__(self) -> None:
        global _active_downloads, _in_flight
        with _drain:
            if _shutting_down:
                raise DownloadCancelled("shutting down")
            if _user_cancelled:
                raise DownloadCancelled("cancelled")
            _cancelled.clear()
            _active_downloads += 1
            _in_flight += 1

    def __exit__(self, exc_type, exc, tb) -> bool:
        global _active_downloads, _in_flight
        with _drain:
            _active_downloads -= 1
            _in_flight -= 1
            if _in_flight <= 0:
                _drain.notify_all()
        if exc_type is None and _cancelled.is_set():
            raise DownloadCancelled("cancelled")
        return False


@contextmanager
def download_activity():
    """Count one download for as long as the block runs, whatever way it ends.

    Every download path uses this - the downloader's own batches and the updater's streaming download -
    so there is exactly one counter behind active_download_count(), and the quit confirmation sees all
    of them. try/finally, so an exception cannot leave the counter stuck above zero and keep asking the
    user about downloads that are no longer running.

    It is also the cancellation and drain unit: everything that can still be writing to disk when the
    user quits registers here.
    """
    with _CancelScope():
        yield


def active_download_count() -> int:
    """How many download batches are running right now.

    Kept in the launcher layer because the GUI asks about it (the quit confirmation) while the core
    must stay UI-agnostic; a single integer is enough for that question.
    """
    return _active_downloads


def cancel_all_downloads() -> int:
    """Ask every transfer in flight to stop; return how many batches were running.

    Cooperative and bounded: a worker notices on its next chunk, so the call itself never waits. The
    bytes already on disk stay in the `.part` files and the next launch resumes from them. The latch it
    sets makes every transfer *after* this one refuse to start, because by then the caller is tearing
    the process - including Qt - down and a fresh download would be writing into that.
    """
    global _shutting_down
    with _drain:
        _shutting_down = True
    _cancelled.set()
    return _active_downloads


def cancel_current_downloads() -> int:
    """Ask the transfers in flight to stop because the *user* cancelled them; return the batch count.

    The same cooperative mechanism as :func:`cancel_all_downloads` - a worker notices on its next 64 KB
    chunk, the `.part` files stay for the next attempt - but this one is not a shutdown: it sets
    ``_user_cancelled`` instead of the permanent latch, and :func:`clear_cancellation` (called by the
    next install, and when the cancelled one has unwound) makes the launcher able to download again.

    The count is what was running when the flag was set; it is reported rather than waited on, because
    a worker can be parked in a blocking socket read and the caller must stay responsive.
    """
    global _user_cancelled
    with _drain:
        if _shutting_down:  # the process is already going down; that latch is stronger, leave it alone
            return _active_downloads
        _user_cancelled = True
    _cancelled.set()
    return _active_downloads


def clear_cancellation() -> None:
    """Forget a user cancellation so the launcher can download again.

    Never undoes a shutdown: ``_shutting_down`` is set by :func:`cancel_all_downloads` and stays set for
    the life of the process. A no-op when nothing was cancelled.
    """
    global _user_cancelled
    with _drain:
        if _shutting_down:
            return
        _user_cancelled = False
    _cancelled.clear()


def is_user_cancelled() -> bool:
    """Whether the current cancellation came from the user's cancel button rather than from quitting."""
    return _user_cancelled


def is_cancelled() -> bool:
    """Whether the process has decided to stop transferring. One event read, safe from any thread."""
    return _cancelled.is_set()


def wait_for_downloads(timeout: float) -> bool:
    """Wait up to `timeout` seconds for every transfer thread to leave; True when none is left.

    Bounded on purpose: the caller is closing the application, and "the disk is busy" must never turn
    into "the program will not close". A `False` return is the honest answer - a thread is still inside
    a blocking socket read and cannot be interrupted - and the caller then closes anyway, having
    cancelled first so that thread's next action is to stop rather than to touch anything of the
    caller's.
    """
    deadline = time.monotonic() + max(0.0, timeout)
    with _drain:
        while _in_flight > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            _drain.wait(remaining)
        return True


def reset_cancellation_for_tests() -> None:
    """Only for tests: the latches are process-global, so a test suite must be able to clear them.

    Never called by the application - once the process has decided to quit, nothing may un-decide it.
    """
    global _shutting_down, _user_cancelled
    with _drain:
        _shutting_down = False
        _user_cancelled = False
        _cancelled.clear()


class _Progress:
    """Turn "bytes now on disk" into monotonic progress deltas, from any number of shard threads.

    A segmented file is written by several threads at once, so a single completion-time callback would
    freeze the bar (and the GUI's rate estimate) for the whole transfer; each of them reports its own
    shard position instead. The delta is computed under a lock against what was already reported for
    this target, so overlapping shard readers can never add the same byte twice or move the total
    backwards. Kept thread-safe but cheap: the caller reads the sizes at most every PROGRESS_INTERVAL.
    """

    def __init__(
        self,
        progress: Callable[[DownloadProgress], None] | None,
        state: DownloadProgress,
        lock: threading.Lock,
        known_totals: dict[Path, int] | None = None,
    ) -> None:
        self._progress = progress
        self._state = state
        self._lock = lock
        self._reported: dict[Path, int] = {}
        self._last_tick: dict[Path, float] = {}
        # Per-target full length. Most callers know it from the task (`file.size` in the Modrinth
        # payload); when they do not, :meth:`expect_total` learns it from Content-Length before the
        # first body byte. Keeping the map here makes the batch total the sum of what is known.
        self._totals: dict[Path, int] = dict(known_totals or {})

    def _snapshot(self) -> DownloadProgress:
        return DownloadProgress(
            done_bytes=self._state.done_bytes,
            total_bytes=self._state.total_bytes,
            done_files=self._state.done_files,
            total_files=self._state.total_files,
            current=self._state.current,
        )

    def started(self) -> None:
        """Emit the batch's initial state, before the first byte moves.

        This is what puts the known total on the row immediately. Without it the row sat at
        ``0 B / 0 B`` until the first chunk finished, because every progress tick below is only
        emitted after bytes arrive.
        """
        if self._progress is None or _cancelled.is_set():
            return
        with self._lock:
            snapshot = self._snapshot()
        self._progress(snapshot)

    def expect_total(self, dest: Path, total: int) -> None:
        """Learn the full length of a target the task did not carry a size for."""
        if self._progress is None or _cancelled.is_set() or total <= 0:
            return
        with self._lock:
            if self._totals.get(dest, 0) >= total:
                return
            self._totals[dest] = total
            self._state.total_bytes = sum(self._totals.values())
            snapshot = self._snapshot()
        self._progress(snapshot)

    def reset(self, dest: Path) -> None:
        """Forget bytes reported for ``dest`` after a server ignored Range and the file restarts.

        A 200 answer to a resumed request truncates the ``.part``, so the bytes that were counted for
        this target are no longer on disk. Without the reset the next report would look smaller than
        the last one and be dropped, leaving the row frozen at the old number.
        """
        if self._progress is None or _cancelled.is_set():
            return
        with self._lock:
            reported = self._reported.pop(dest, 0)
            if not reported:
                return
            self._state.done_bytes = max(0, self._state.done_bytes - reported)
            snapshot = self._snapshot()
        self._progress(snapshot)

    def written(self, dest: Path, written: int, current: str) -> None:
        """Report `written` bytes for `dest` as done, adding only the part that is new."""
        if self._progress is None or _cancelled.is_set():
            return
        with self._lock:
            delta = written - self._reported.get(dest, 0)
            if delta <= 0:
                return
            self._reported[dest] = written
            self._state.done_bytes += delta
            self._state.current = current
            snapshot = self._snapshot()
        self._progress(snapshot)

    def files_done(self, current: str, count: int = 1) -> None:
        """Report whole files as finished (a skipped file, a failure, a completed download)."""
        if self._progress is None or _cancelled.is_set():
            return
        with self._lock:
            self._state.done_files += count
            self._state.current = current
            snapshot = self._snapshot()
        self._progress(snapshot)

    def tick(self, dest: Path, part: Path, segments: int) -> None:
        """Report the shard file sizes of `dest`, at most once per PROGRESS_INTERVAL.

        A caller that stalls (a slow shard) may keep its last delta unreported until the file finishes;
        `_download` therefore reports the final size once more after completion.
        """
        if self._progress is None or segments <= 1:
            return
        now = time.monotonic()
        if now - self._last_tick.get(dest, 0.0) < PROGRESS_INTERVAL:
            return
        self._last_tick[dest] = now
        written = 0
        for index in range(segments):
            try:
                written += _segment_file(part, index).stat().st_size
            except OSError:
                continue
        self.written(dest, written, dest.name)


class Downloader:
    """Download a list of tasks concurrently; files that already exist and pass verification are skipped, and failed tasks are reported in aggregate.

    Resumable transfers: downloads write to <dest>.part, and on network failure the .part is kept so the next attempt resumes via Range;
    a verification failure is treated as corruption, so the .part (and any shard) is discarded and re-downloaded.
    Rate limiting: when speed_limit_kb is None, read config download_speed_limit_kb.
    Segmented transfers: when segments is None, read config download_segments (1 = one stream per file).
    Only a server that passes the probe is segmented, and any shard failure falls back to one stream.
    """

    def __init__(
        self,
        concurrency: int = 4,
        client: httpx.Client | None = None,
        retries: int = 3,
        retry_wait: float = 1.0,
        force: bool = False,
        speed_limit_kb: int | None = None,
        segments: int | None = None,
    ) -> None:
        self.concurrency = concurrency
        self._client = client
        self._owns_client = client is None
        self.retries = retries
        self.retry_wait = retry_wait
        self.force = force
        if speed_limit_kb is None or segments is None:
            from launcher import config

            cfg, _ = config.load()
            if speed_limit_kb is None:
                speed_limit_kb = cfg.download_speed_limit_kb
            if segments is None:
                segments = cfg.download_segments
        # One limiter for the whole downloader: a segmented file draws its budget from the same bucket
        # as every other file in flight, instead of handing each shard an allowance of its own.
        self._limiter = _SpeedLimiter(speed_limit_kb or 0)
        self._segments = max(1, int(segments or 1))
        # Snapshot of the two download-source settings, replaced at the start of every batch so one
        # batch is one decision (a settings change mid-batch must not split a file across sources).
        self._source_modes: dict[str, str] = {
            sources.KIND_META: sources.MODE_DEFAULT,
            sources.KIND_ASSETS: sources.MODE_DEFAULT,
        }

    def download(
        self,
        tasks: list[DownloadTask],
        progress: Callable[[DownloadProgress], None] | None = None,
    ) -> DownloadResult:
        client = self._client or _new_client()
        try:
            # The scope is the batch's registration for cancellation *and* its place in the activity
            # count: a batch raising because the process is shutting down is a cancellation, not a
            # failed download, so the caller can tell the two apart.
            with download_activity():
                return self._download(client, tasks, progress)
        finally:
            if self._owns_client:
                client.close()

    def _download(
        self,
        client: httpx.Client,
        tasks: list[DownloadTask],
        progress: Callable[[DownloadProgress], None] | None,
    ) -> DownloadResult:
        # dedupe by target (only download the first)
        unique: dict[Path, DownloadTask] = {}
        for task in tasks:
            unique.setdefault(task.dest, task)
        tasks = list(unique.values())

        # The two source settings are read once per batch: every file of this batch resolves through
        # the same decision, and the log states that decision before the first byte moves.
        self._source_modes = sources.current_modes()
        self._log_source_plan()

        result = DownloadResult()
        known_totals = {task.dest: int(task.size or 0) for task in tasks}
        state = DownloadProgress(
            total_bytes=sum(known_totals.values()),
            total_files=len(tasks),
        )
        lock = threading.Lock()
        reporter = _Progress(progress, state, lock, known_totals)
        # Put the known total on screen before the first socket write. Without this the row showed
        # 0 B / 0 B until the first chunk report - the first report used to arrive only after the
        # whole single-stream file had finished.
        reporter.started()
        failed: list[tuple[str, str]] = []

        def run_one(task: DownloadTask) -> None:
            if not self.force and _verify(task.dest, task.sha1, task.size, task.sha256):
                with lock:
                    result.skipped += 1
                reporter.written(task.dest, task.dest.stat().st_size, task.dest.name)
                reporter.files_done(task.dest.name)
                return
            task.dest.parent.mkdir(parents=True, exist_ok=True)
            part = task.dest.with_name(task.dest.name + ".part")
            # Only the URL list is source-aware; the transfer, verification, resume and progress
            # logic below is exactly the same for every candidate.
            urls = sources.candidates(task.url, mode=self._mode_for(task.url))
            timeout = sources.request_timeout(len(urls))
            attempts = self.retries if len(urls) == 1 else 1
            failures: list[tuple[str, BaseException]] = []
            try:
                for index, url in enumerate(urls):
                    attempt = task if url == task.url else replace(task, url=url)
                    try:
                        self._transfer(client, attempt, part, reporter, attempts, timeout)
                    except httpx.HTTPError as exc:
                        failures.append((url, exc))
                        if index + 1 < len(urls):
                            # The next candidate may serve the same bytes: the `.part` file stays and
                            # the retry resumes from its offset.
                            sources.note_switch(
                                url, exc, urls[index + 1], context=task.dest.name
                            )
                            continue
                        message = (
                            sources.failure_message(failures)
                            if len(urls) > 1
                            else describe_network_error(exc)
                        )
                        with lock:
                            failed.append((task.url, message))
                        reporter.files_done(task.dest.name)
                        return
                    break
                if not _verify(part, task.sha1, task.size, task.sha256):
                    raise DownloadError(tr_core("error.verify_failed", task.dest.name))
                part.replace(task.dest)
                part_size = task.dest.stat().st_size
                with lock:
                    result.downloaded += 1
                    result.bytes += part_size
                # Close the progress gap a throttled tick may have left open (and count the bytes of a
                # plain single-stream download, which does not tick per chunk).
                reporter.written(task.dest, part_size, task.dest.name)
                reporter.files_done(task.dest.name)
            except DownloadError:
                # corrupt data: discard the temporary files (resuming would amplify the bad data)
                _discard_parts(part, max(self._segments, MAX_SEGMENT_WORKERS))
                with lock:
                    failed.append((task.url, tr_core("error.verify_failed", task.dest.name)))
                reporter.files_done(task.dest.name)
            except (httpx.HTTPError, OSError) as exc:
                # network/disk error: keep the partial files for the next Range resume
                with lock:
                    failed.append((task.url, describe_network_error(exc)))
                reporter.files_done(task.dest.name)

        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            futures = [pool.submit(run_one, t) for t in tasks]
            for future in as_completed(futures):
                future.result()  # run_one already catches exceptions; this just waits for completion

        result.failed.extend(failed)
        return result

    def _mode_for(self, url: str) -> str:
        """The snapshotted source setting that governs this URL's endpoint family."""
        return self._source_modes.get(sources.source_kind(url), sources.MODE_DEFAULT)

    def _log_source_plan(self) -> None:
        """State the batch's source decision once, without dumping a list of URLs into the log."""
        labels = {
            sources.MODE_MIRROR: "镜像优先",
            sources.MODE_AUTO: "自动",
            sources.MODE_OFFICIAL: "官方优先",
        }
        logger.info(
            "下载源配置: 版本与清单=%s, 资源文件=%s（镜像顺序: %s → %s）",
            labels.get(self._source_modes[sources.KIND_META], self._source_modes[sources.KIND_META]),
            labels.get(
                self._source_modes[sources.KIND_ASSETS], self._source_modes[sources.KIND_ASSETS]
            ),
            sources.MIRROR_PRIMARY_HOST,
            sources.MIRROR_BACKUP_HOST,
        )

    def _transfer(
        self,
        client: httpx.Client,
        task: DownloadTask,
        part: Path,
        reporter: _Progress,
        attempts: int,
        timeout: httpx.Timeout | None,
    ) -> None:
        """Move one candidate URL into `part`: shards when enabled, otherwise a single stream."""
        retryer = tenacity.Retrying(
            stop=tenacity.stop_after_attempt(attempts),
            wait=tenacity.wait_exponential(
                multiplier=self.retry_wait, min=self.retry_wait, max=self.retry_wait * 8
            ),
            retry=tenacity.retry_if_exception_type((httpx.HTTPError, OSError)),
            reraise=True,
        )
        # `_download_segmented` answers "is the file already waiting in `part`?": False when the
        # shard path finished it (only verification is left), True when a single stream still
        # has to do the work - no shards configured, the probe refused, or a run that failed
        # with nothing worth resuming.
        done = self._segments > 1 and not self._download_segmented(
            client, task, part, reporter, attempts, timeout
        )
        if not done:
            # One stream: the default path, and the fallback for every shard failure.
            if part.with_name(part.name + ".plan").exists():
                # A merge interrupted before cleanup can leave a prefix from another resource.
                part.unlink(missing_ok=True)
                _discard_parts(part, self._segments)
            retryer(self._one_attempt, client, task, part, reporter, timeout)

    def _download_segmented(
        self,
        client: httpx.Client,
        task: DownloadTask,
        part: Path,
        reporter: _Progress,
        attempts: int,
        timeout: httpx.Timeout | None,
    ) -> bool:
        """Run the parallel-shard path; return True when the caller has to fall back to a single stream.

        Returns False when the file sits complete in `part`, ready for verification. A server that
        cannot do ranges is a probe result here, never an error.
        """
        plan = self._plan_segments(client, task, part, timeout)
        if plan is None:
            return True
        segments, total, etag = plan
        shards = [_segment_file(part, index) for index in range(segments)]
        spans = [
            (total * index // segments, (total * (index + 1) // segments) - 1)
            for index in range(segments)
        ]
        marker = _prepare_shards(task, part, spans, etag)
        # Bytes already on disk from an earlier attempt: a resume worth keeping. Only a run that
        # started from nothing may throw everything away and re-download as one stream.
        resumed = sum(shard.stat().st_size for shard in shards if shard.exists())
        workers = max(1, min(len(shards), self.concurrency, MAX_SEGMENT_WORKERS))

        def shard_job(shard: Path, first: int, last: int) -> None:
            self._segment_attempt(
                client, shard, task.url, first, last, total, etag, attempts, timeout
            )
            reporter.tick(task.dest, part, segments)

        try:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(shard_job, shard, *span) for shard, span in zip(shards, spans)]
                for future in as_completed(futures):
                    future.result()
            _merge_segments(shards, part, total)
            marker.unlink(missing_ok=True)
        except (_RangesUnsupported, _SegmentMismatch):
            # Even previously resumed bytes are unsafe if this representation changed.
            _discard_parts(part, self._segments)
            return True
        except (httpx.HTTPError, OSError):
            # A shard ran out of retries. Same rule: fresh start falls back, a resume keeps its bytes.
            if not resumed:
                _discard_parts(part, self._segments)
                return True
            raise
        return False

    def _plan_segments(
        self,
        client: httpx.Client,
        task: DownloadTask,
        part: Path,
        timeout: httpx.Timeout | None = None,
    ) -> tuple[int, int, str] | None:
        """Shard count, total length and strong validator, or None for a single stream."""
        info = _probe_ranges(client, task.url, timeout)
        total = task.size or info.total
        # Size decides before the flag does: a resource without a length cannot be split at all, and
        # one too small to split is served faster by a single stream.
        if not info.supported or not total or total <= 0 or (info.total and info.total != total):
            logger.debug("未启用分片下载（探测未通过）: %s", task.url)
            return None
        try:
            if part.exists():
                # Shards carry their own offsets, so a leftover shard resumes fine; a leftover `.part`
                # means an older single-stream attempt, and its byte count would be read as shard data.
                logger.debug("清除单流残留 .part 以便分片: %s", part.name)
                part.unlink()
        except OSError:
            return None
        return min(self._segments, max(1, total // MIN_SEGMENT_BYTES)), total, info.etag

    def _segment_attempt(
        self,
        client: httpx.Client,
        shard: Path,
        url: str,
        first: int,
        last: int,
        total: int,
        etag: str,
        attempts: int,
        timeout: httpx.Timeout | None,
    ) -> None:
        retryer = tenacity.Retrying(
            stop=tenacity.stop_after_attempt(attempts),
            wait=tenacity.wait_exponential(
                multiplier=self.retry_wait, min=self.retry_wait, max=self.retry_wait * 8
            ),
            retry=tenacity.retry_if_exception_type((httpx.HTTPError, OSError)),
            reraise=True,
        )
        retryer(self._segment_piece, client, shard, url, first, last, total, etag, timeout)

    def _segment_piece(
        self,
        client: httpx.Client,
        shard: Path,
        url: str,
        first: int,
        last: int,
        total: int,
        etag: str,
        timeout: httpx.Timeout | None = None,
    ) -> None:
        span = last - first + 1
        try:
            offset = shard.stat().st_size if shard.exists() else 0
        except OSError:
            offset = 0
        if offset > span:
            # Longer than the span it belongs to: corrupt, or from a different resource - start over
            shard.unlink(missing_ok=True)
            offset = 0
        if offset >= span:
            return  # this shard is already complete
        if _cancelled.is_set():
            raise DownloadCancelled(url)
        start = first + offset
        headers = {"Range": f"bytes={start}-{last}", "Accept-Encoding": "identity"}
        if etag:
            headers["If-Range"] = etag
        with client.stream("GET", url, headers=headers, **_timeout_kwargs(timeout)) as resp:
            if resp.status_code == 416:
                # Not satisfiable. Unlike the single-stream case this cannot mean "already complete",
                # so ask the caller to fall back rather than loop on it.
                raise _RangesUnsupported("HTTP 416 for " + url)
            if resp.status_code == 200:
                # The server sent the whole resource: ranges are off, retrying would just repeat it.
                raise _RangesUnsupported("HTTP 200 for a Range request on " + url)
            resp.raise_for_status()
            expected = f"bytes {start}-{last}/{total}"
            if (
                resp.status_code != 206
                or resp.headers.get("Content-Range", "").strip().lower() != expected
                or resp.headers.get("Content-Encoding", "identity").lower() != "identity"
                or (etag and resp.headers.get("ETag", etag) != etag)
            ):
                raise _SegmentMismatch(expected)
            mode = "ab" if offset else "wb"
            with shard.open(mode) as f:
                for chunk in resp.iter_bytes(CHUNK):
                    if _cancelled.is_set():
                        raise DownloadCancelled(url)
                    offset += len(chunk)
                    if offset > span:
                        raise _SegmentMismatch(expected)
                    f.write(chunk)
                    self._limiter.throttle(len(chunk))
            if offset != span:
                raise _SegmentMismatch(expected)

    def _one_attempt(
        self,
        client: httpx.Client,
        task: DownloadTask,
        part: Path,
        reporter: _Progress | None = None,
        timeout: httpx.Timeout | None = None,
    ) -> None:
        headers: dict[str, str] = {}
        try:
            offset = part.stat().st_size if part.exists() else 0
        except OSError:
            offset = 0
        if offset:
            headers["Range"] = "bytes=" + str(offset) + "-"
        if _cancelled.is_set():
            raise DownloadCancelled(task.url)
        done = 0
        with client.stream("GET", task.url, headers=headers, **_timeout_kwargs(timeout)) as resp:
            if resp.status_code == 416 and offset:
                # server considers the range invalid (.part may already be complete/too large): re-download from scratch
                part.unlink(missing_ok=True)
                self._one_attempt(client, task, part, reporter, timeout)
                return
            resp.raise_for_status()
            resumed = resp.status_code == 206
            if not resumed and offset and reporter is not None:
                # The server ignored the Range and is sending the whole file again: the old bytes
                # are about to be truncated, so they must not count as progress any more.
                reporter.reset(task.dest)
            done = offset if resumed else 0
            if reporter is not None and not task.size:
                # The task did not know its length (a source can omit ``size``). The response does:
                # 206 carries the full length in Content-Range, 200 in Content-Length. Report it now
                # so the row switches from "unknown" to a real total before the first chunk.
                total = (
                    _content_range_total(resp.headers)
                    if resumed
                    else _content_length(resp.headers)
                )
                if total:
                    reporter.expect_total(task.dest, total)
            mode = "ab" if resumed else "wb"  # non-206 means the server ignored the Range header
            last_report = 0.0
            with part.open(mode) as f:
                for chunk in resp.iter_bytes(CHUNK):
                    # The chunk boundary is the cancellation point: nothing is written after the flag is
                    # set, and the bytes already flushed stay in the `.part` for the next launch. The
                    # default path (no shutdown, no speed limit) costs one event check per 64 KB.
                    if _cancelled.is_set():
                        raise DownloadCancelled(task.url)
                    f.write(chunk)
                    done += len(chunk)
                    self._limiter.throttle(len(chunk))
                    if reporter is not None:
                        now = time.monotonic()
                        if now - last_report >= PROGRESS_INTERVAL:
                            reporter.written(task.dest, done, task.dest.name)
                            last_report = now
        if reporter is not None:
            # The last partial interval is reported even for a file smaller than one interval; the
            # caller reports the final size again after verification, where the delta is zero.
            reporter.written(task.dest, done, task.dest.name)
