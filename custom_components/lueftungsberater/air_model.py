"""Bounded, per-field evidence and coordinate-independent CAMS run metadata."""
from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# The request and plausibility limits match the pre-0.12.2 air provider.
FIELDS = {
    "pm2_5": ("pm2_5", 0, 5000),
    "pm10": ("pm10", 0, 5000),
    "no2": ("nitrogen_dioxide", 0, 5000),
    "o3": ("ozone", 0, 5000),
    "co2": ("carbon_dioxide", 250, 2000),
}
MAX_AGE = timedelta(hours=3)
META_URL = "https://air-quality-api.open-meteo.com/data/cams_global_greenhouse_gases/static/meta.json"
META_INTERVAL = timedelta(hours=6)


class TimedValues(dict):
    """Successful values retain their own evidence when another field fails."""

    def __init__(self):
        super().__init__()
        self.observed_at: dict[str, datetime] = {}
        self.fetched_at: dict[str, datetime] = {}
        self.status: dict[str, str] = {}


@dataclass
class MetricEvidence:
    response: str = "not_requested"
    attempted: datetime | None = None
    success: datetime | None = None
    observed: datetime | None = None
    value: float | None = None

    def fresh(self, now):
        return (self.value is not None and self.observed is not None and self.success is not None
                and timedelta(0) <= now - self.observed < MAX_AGE
                and timedelta(0) <= now - self.success < MAX_AGE)


@dataclass
class ModelEvidence:
    metrics: dict[str, MetricEvidence] = field(default_factory=dict)
    retried_partial: bool = False
    retry_at: datetime | None = None
    next_poll: datetime | None = None

    def record(self, keys, result, attempted, now):
        values, _, co2 = result
        statuses = getattr(values, "status", {})
        for key in keys:
            item = self.metrics.setdefault(key, MetricEvidence())
            stamp_key = "_co2" if key == "co2" else key
            value = co2 if key == "co2" else values.get(key)
            item.attempted = attempted
            item.response = statuses.get(key, "fresh" if value is not None else "missing")
            if item.response == "fresh":
                item.value = value
                item.observed = getattr(values, "observed_at", {}).get(stamp_key)
                item.success = getattr(values, "fetched_at", {}).get(stamp_key, now)
        if self.complete:
            self.retried_partial = False

    def failed(self, keys, attempted):
        for key in keys:
            item = self.metrics.setdefault(key, MetricEvidence())
            item.attempted = attempted
            item.response = "provider_error"

    @property
    def complete(self):
        return all(key in self.metrics and self.metrics[key].response == "fresh" for key in FIELDS)

    @property
    def missing(self):
        return tuple(k for k, item in self.metrics.items() if item.response != "fresh")

    def result(self, now):
        values, sources, co2 = TimedValues(), {}, None
        for key, item in self.metrics.items():
            if not item.fresh(now):
                continue
            stamp_key = "_co2" if key == "co2" else key
            values.observed_at[stamp_key] = item.observed
            values.fetched_at[stamp_key] = item.success
            if key == "co2":
                co2 = item.value
            else:
                values[key] = item.value
                sources[key] = "cams_air_quality_model"
        return values, sources, co2


@dataclass
class _CoordinateResponse:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    until: datetime | None = None
    result: Any = None


async def shared_response(hass, location, keys, fetch):
    """Different coordinates never share measurements. Cancellation releases the lock."""
    cache = hass.data.setdefault(DOMAIN, {}).setdefault("air_model_responses", OrderedDict())
    key = (location.latitude, location.longitude, tuple(keys))
    slot = cache.get(key)
    if slot is None:
        if len(cache) >= 32:
            oldest = next((k for k, v in cache.items() if not v.lock.locked()), None)
            if oldest is None:
                return await fetch()
            del cache[oldest]
        slot = cache[key] = _CoordinateResponse()
    cache.move_to_end(key)
    async with slot.lock:
        if slot.until and dt_util.utcnow() < slot.until:
            if slot.result is None:
                raise ValueError("air_model_unavailable")
            return slot.result
        try:
            result = await fetch()
        except Exception:
            slot.result = None
            slot.until = dt_util.utcnow() + timedelta(seconds=30)
            raise
        slot.result = result
        all_valid = all(status == "fresh" for status in getattr(result[0], "status", {}).values())
        slot.until = dt_util.utcnow() + (timedelta(minutes=5) if all_valid else timedelta(seconds=30))
        return result


@dataclass
class RunMetadata:
    attempted: datetime | None = None
    success: datetime | None = None
    initialization: datetime | None = None
    available: datetime | None = None
    end: datetime | None = None
    interval: int | None = None
    task: asyncio.Task | None = None
    requests: int = 0

    def status(self, now):
        if not self.success:
            return "unknown"
        if now >= self.end:
            return "horizon_ended"
        if now - self.initialization >= timedelta(seconds=2 * self.interval):
            return "delayed"
        return "on_schedule"

    async def refresh(self, fetch):
        def stamp(value):
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError("invalid_model_timestamp")
            return datetime.fromtimestamp(value, timezone.utc)

        try:
            async with asyncio.timeout(10):
                raw = await fetch()
            init = stamp(raw["last_run_initialisation_time"])
            end = stamp(raw["data_end_time"])
            available = stamp(raw["last_run_availability_time"])
            interval = raw["update_interval_seconds"]
            if not (init <= available < end and init <= dt_util.utcnow() and
                    type(interval) is int and 0 < interval <= 7 * 86400):
                return
            self.initialization, self.end, self.available = init, end, available
            self.interval, self.success = interval, dt_util.utcnow()
        except Exception:
            _LOGGER.debug("CAMS run metadata unavailable", exc_info=True)
        finally:
            self.task = None


def request_metadata(hass, get_json):
    """One task per HA, including during outages. It never delays room evaluations."""
    bucket = hass.data.setdefault(DOMAIN, {})
    meta = bucket.get("cams_run_metadata")
    if meta is None:
        meta = bucket["cams_run_metadata"] = RunMetadata()
    now = dt_util.utcnow()
    if meta.task is None and (meta.attempted is None or now - meta.attempted >= META_INTERVAL):
        meta.attempted = now
        meta.requests += 1
        meta.task = hass.async_create_background_task(
            meta.refresh(lambda: get_json(async_get_clientsession(hass), META_URL)),
            "Lüftungsassistent CAMS run metadata", eager_start=False,
        )
    return meta
