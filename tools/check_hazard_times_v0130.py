"""Run with PYTHONPATH=.:tests python -m pytest tools/check_hazard_times_v0130.py."""

from datetime import timedelta

import pytest

from test_v0114_complete12_weather_records_pure import AUTO, _parts, _setup


@pytest.mark.parametrize("old_danger", [False, True])
@pytest.mark.parametrize("offset", [-600, None, "invalid", 600])
def test_late_weather_does_not_replace_current_observation(old_danger, offset):
    """A later HTTP delivery is not necessarily a later measurement."""
    clock, disk, memory, states, run, weather = _setup(automatic=True)
    observed = clock[0]
    hail = weather(sources=(AUTO,), provider_ready=True)
    hail.weather_reason_key = "weather_hail_danger"
    hail.measurement_sources["condition"]["observation_at"] = observed.isoformat()
    run(hail)
    deadline = _parts(disk)[AUTO]["valid_until"]
    for _ in range(2):
        memory.clear()
        clock[0] += timedelta(seconds=60)
        delayed = weather(sources=(AUTO,) if old_danger else (), provider_ready=True)
        if old_danger:
            delayed.weather_reason_key = "weather_hail_danger"
        if offset is not None:
            delayed.measurement_sources["condition"]["observation_at"] = (
                offset if isinstance(offset, str) else
                (observed + timedelta(seconds=offset)).isoformat()
            )
        run(delayed)
        assert delayed.weather_hard_lock
        assert _parts(disk)[AUTO]["observed_at"] == observed.isoformat()
        assert _parts(disk)[AUTO]["valid_until"] == deadline
    clock[0] += timedelta(seconds=60)
    clear = weather(provider_ready=True)
    clear.measurement_sources["condition"]["observation_at"] = clock[0].isoformat()
    run(clear)
    assert not clear.weather_hard_lock
    assert "weather" not in disk["channels"]
