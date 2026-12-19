"""Demand-driven MeteoAlarm provisioning. No startup hook or independent polling."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import fcntl
from functools import partial
from hashlib import sha256
import logging
import os
from pathlib import Path
import shutil
import tempfile
import time

import aiohttp
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import region_snapshot as data
from . import warning_regions as regions

_LOGGER = logging.getLogger(__name__)
# A HomeAssistant instance owns one task, independent of room and config entry.
KEY = "lueftungsberater.region_store"
DIRECTORY = "lueftungsberater_geodata"
ACTIVE = "regions.sqlite"
CHUNK = 128 * 1024
RETRY = (300, 900, 3600, 21600)


def _append(path, chunk):
    with path.open("ab") as file:
        file.write(chunk)


async def _disk(hass, fn, *args):
    # A cancelled coroutine must not delete its staging area while a worker is
    # still using it. Publishing is a separate, final step after validation.
    pending = hass.async_add_executor_job(fn, *args)
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        try:
            await pending
        finally:
            raise


async def download(hass, folder, release, source):
    dest = folder / source.name
    size = 0
    digest = sha256()
    timeout = aiohttp.ClientTimeout(total=240, sock_connect=15, sock_read=45)
    # This request contains only the fixed, public file URL. A changed target
    # requires review. It does not go through a room's live warning queue.
    async with async_get_clientsession(hass).get(
        release.url(source), allow_redirects=False, timeout=timeout,
    ) as response:
        if response.status != 200:
            raise OSError(f"Unexpected geodata status {response.status}")
        buffered = bytearray()
        async for chunk in response.content.iter_chunked(CHUNK):
            size += len(chunk)
            if size > source.size:
                raise ValueError("Oversized geodata")
            digest.update(chunk)
            buffered.extend(chunk)
            if len(buffered) >= CHUNK:
                await _disk(hass, _append, dest, buffered)
                buffered = bytearray()
        if buffered:
            await _disk(hass, _append, dest, buffered)
    if size != source.size or digest.hexdigest() != source.digest:
        raise ValueError("Incomplete or unexpected geodata download")


def _stamp(path):
    try:
        stat = path.stat()
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns
    except FileNotFoundError:
        return None


def _cleanup(directory):
    for old in directory.glob(".building-*"):
        if old.is_dir() and not old.is_symlink():
            shutil.rmtree(old)


def _tidy(directory):
    """Clean up crash remnants only if present and not owned by another builder."""
    try:
        if not any(directory.glob(".building-*")):
            return
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            _cleanup(directory)
        finally:
            os.close(fd)
    except OSError:
        pass  # Housekeeping never affects read access.


def _begin(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _cleanup(directory)
        return fd, Path(tempfile.mkdtemp(prefix=".building-", dir=directory))
    except BaseException:
        os.close(fd)
        raise


def _end(fd, folder):
    try:
        shutil.rmtree(folder, ignore_errors=True)
    finally:
        os.close(fd)


def _local(active, legacy, approved):
    before = _stamp(active)
    existing = data.inspect_database(active, approved)
    if before != _stamp(active):
        raise OSError("Region database replaced during inspection")
    if existing is not None:
        return existing, before, None
    # Only the exact compatible and fully reviewed combined edition qualifies.
    for path in (active, legacy):
        if (data.APPROVED[0] in approved and path.is_file()
                and path.stat().st_size == 14618624 and data.sha(path) == data.LEGACY_SHA):
            return data.APPROVED[0], _stamp(path), path
    return None, None, None


@dataclass
class Store:
    directory: Path
    legacy: Path
    release: data.Release = data.CURRENT
    approved: tuple[data.Release, ...] = data.APPROVED
    task: asyncio.Task | None = None
    snapshot: regions.Snapshot | None = None
    version: data.Release | None = None
    failures: int = 0
    retry_at: float = 0
    inspected: asyncio.Event | None = None
    attempts: list[float] = field(default_factory=list)
    feed_offline: bool = False
    listeners: set = field(default_factory=set, repr=False)

    @property
    def active(self):
        return self.directory / ACTIVE

    def request(self, hass):
        if self.task and not self.task.done():
            return
        now = time.monotonic()
        self.attempts = [start for start in self.attempts if now - start < 86400]
        if self.snapshot and self.retry_at > now:
            return
        self.inspected = asyncio.Event()
        self.task = hass.async_create_background_task(
            self._prepare(hass), "Lüftungsassistent MeteoAlarm regions", eager_start=False,
        )

        event = self.inspected
        self.task.add_done_callback(lambda _: event.set())

    def _select(self, release, stamp, path=None):
        selected = regions.Snapshot(path or self.active, stamp) if release else None
        changed = self.snapshot != selected
        if changed:
            regions.geocode_geometry.cache_clear()
        self.version = release
        self.snapshot = selected
        if changed and selected is not None:
            for listener in tuple(self.listeners):
                listener()

    async def inspect(self, hass):
        """Check published files without write access, network or retry budget."""
        if (self.snapshot and self.snapshot.path == self.active
                and self.snapshot.stamp == await _disk(hass, _stamp, self.active)):
            return self.version, None
        current, stamp, migrate = await _disk(
            hass, _local, self.active, self.legacy, self.approved,
        )
        self._select(current, stamp, migrate)
        return current, migrate

    async def _prepare(self, hass):
        acquired = None
        try:
            previous = self.snapshot
            current, migrate = await self.inspect(hass)
            self.inspected.set()
            if current == self.release and migrate is None:
                self.failures = self.retry_at = 0
                if previous != self.snapshot:
                    await _disk(hass, _tidy, self.directory)
                return
            if (migrate is None and (self.retry_at > time.monotonic() or len(self.attempts) >= 4)):
                return
            # If another process shares the config directory, never race its
            # publisher. A future ordinary warning fetch will check again.
            pending = hass.async_add_executor_job(_begin, self.directory)
            try:
                acquired = await asyncio.shield(pending)
            except asyncio.CancelledError:
                acquired = await pending
                raise
            _, folder = acquired
            # Another writer could have completed between inspection and lock.
            current, migrate = await self.inspect(hass)
            staged = folder / ACTIVE
            if migrate is not None:
                # The verified donor is already readable during the local copy.
                await _disk(hass, partial(data.build, staged, folder, current, legacy=migrate))
                await _disk(hass, data.publish, staged, self.active)
                self._select(current, await _disk(hass, _stamp, self.active))
            if current != self.release:
                if self.retry_at > time.monotonic() or len(self.attempts) >= 4:
                    return
                self.attempts.append(time.monotonic())
                # Validate single-chunk files before committing bandwidth to
                # multi-chunk transfers. Keep manifest order within each group.
                sources = (self.release.shapes, self.release.aliases)
                for source in sorted(sources, key=lambda item: item.size > CHUNK):
                    await download(hass, folder, self.release, source)
                await _disk(hass, data.build, staged, folder, self.release)
                await _disk(hass, data.publish, staged, self.active)
                self._select(self.release, await _disk(hass, _stamp, self.active))
            self.failures = 0
            self.retry_at = 0
        except Exception as exc:  # noqa: BLE001 - supplementary data must never stop live alerts
            if not self.failures:
                _LOGGER.warning("MeteoAlarm regions could not be prepared (%s). "
                                "Unresolved areas remain uncertain", type(exc).__name__)
            delay = RETRY[min(self.failures, len(RETRY) - 1)]
            if isinstance(exc, ValueError):
                delay = RETRY[-1]
            self.failures = min(self.failures + 1, len(RETRY))
            self.retry_at = time.monotonic() + delay
        finally:
            self.inspected.set()
            if acquired:
                await _disk(hass, _end, *acquired)


def _store(hass):
    store = hass.data.get(KEY)
    if store is None:
        store = hass.data[KEY] = Store(
            Path(hass.config.path(".storage", DIRECTORY)), data.ASSETS / "geodata.sqlite",
        )
    return store


async def read_regions(hass):
    """NINA may use a verified local edition. Never start a transfer or a build."""
    store = _store(hass)
    if store.task and not store.task.done():
        await store.inspected.wait()
        return
    try:
        await store.inspect(hass)
    except OSError:
        _LOGGER.debug("No readable optional region database", exc_info=True)


def request_regions(hass):
    """Call only from an active MeteoAlarm fetch. Do not wait for the transfer."""
    store = _store(hass)
    store.request(hass)
    return store


def regional_job(hass, target):
    """Capture a system-local snapshot for a worker, without starting a download."""
    store = getattr(hass, "data", {}).get(KEY)
    if store is None:
        return target
    return partial(regions.run_at, store.snapshot, target)
