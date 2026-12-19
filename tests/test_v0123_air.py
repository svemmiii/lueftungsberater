"""Location-specific, two-sided learning using the original storage format."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from custom_components.lueftungsberater.air_quality import OutdoorAirQualityTracker


def tracker(hass):
    result = OutdoorAirQualityTracker(hass, SimpleNamespace(entry_id="learn"))
    result._store = Mock()
    return result


START = datetime(2024, 1, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("count", (0, 23, 24, 49, 50))
async def test_two_sided_learning_and_restart(hass, count):
    learn = tracker(hass)
    for i in range(count):
        now = START + timedelta(minutes=30 * i)
        learn.observe_scope("a", {"pm2_5": 40, "o3": 5}, now=now)
        learn.observe_scope("a", {"pm2_5": 99}, now=now + timedelta(seconds=1799))
        learn.observe_scope("b", {"pm2_5": 10}, now=now)
    restored = tracker(hass)
    restored._restore_stored(learn._serialize())
    for item in (learn, restored):
        context = item.context_scope
        assert context("a", "pm2_5", 40).samples == count
        assert context("a", "pm2_5", 31.99).unusually_low is (count >= 24)
        assert not context("a", "pm2_5", 32).unusually_low
        assert not context("a", "pm2_5", 48).unusual
        assert context("a", "pm2_5", 48.01).unusual is (count >= 24)
        assert not context("b", "pm2_5", 20).unusually_low
        assert not context("a", "o3", 3).unusually_low
        assert context("a", "o3", 2.9).unusually_low is (count >= 24)
        for value in (None, float("nan"), float("inf"), -1, True, "bad"):
            assert not context("a", "pm2_5", value).unusually_low


async def test_long_term_and_bounds(hass):
    learn = tracker(hass)
    for i in range(1200):
        value = 40 if i < 50 else (20 + 10 * (i % 2) if i < 600 else 60)
        learn.observe_scope(
            "a", {"pm2_5": value}, now=START + timedelta(minutes=30 * i)
        )
        ctx = learn.context_scope("a", "pm2_5", value)
        if i == 50:
            assert ctx.unusually_low and ctx.baseline == pytest.approx(39.95)
        if i == 599:
            assert 25 < ctx.baseline < 30 and not ctx.unusually_low
    assert 50 < ctx.baseline < 60
    assert len(learn._buckets["a"]["pm2_5"]["recent"]) == 12
    for i in range(50):
        learn.observe_scope(str(i), {"pm10": 3}, now=START + timedelta(days=30 + i))
    assert len(learn._buckets) == len(learn._last_seen) == 32
