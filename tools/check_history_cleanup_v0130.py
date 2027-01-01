"""Local Recorder verification. Run with pytest and project/tests on PYTHONPATH."""
import pytest
from datetime import timedelta
from unittest.mock import AsyncMock

from homeassistant.components.recorder.db_schema import States, StatesMeta, Statistics, StatisticsMeta
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.services import async_setup_services
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import async_recorder_block_till_done
from sqlalchemy import select

from custom_components.lueftungsberater import history_usage as usage, history_support as hs
from custom_components.lueftungsberater.const import DOMAIN
from test_room_upgrade_integrity import entry


@pytest.mark.parametrize("prior_statistics", [True, False])
async def test_real_recorder_cleanup(recorder_mock, hass, monkeypatch, prior_statistics):
    """The imported hour predates the helper. Its ownership is unprovable."""
    owner = entry(hass)
    registry = er.async_get(hass)
    room = "room0"
    uid = hs.history_sensor_unique_id(room, "absolute_delta")
    row = registry.async_get_or_create("sensor", DOMAIN, uid, config_entry=owner, config_subentry_id=room,
                                       hidden_by=er.RegistryEntryHider.INTEGRATION)
    helper, original = row.entity_id, "sensor.mein_sensor"
    await hs.async_load_history(hass, owner)
    settings = hs.history_data(hass, owner.entry_id)
    settings[room] = ["absolute_delta", "decision"]
    watcher = usage.HistoryUsage(hass, owner)
    monkeypatch.setattr(usage, "_dashboards", AsyncMock(return_value=({}, set())))
    monkeypatch.setattr(usage, "async_hass_config_yaml", AsyncMock(return_value={}))
    if not hass.services.has_service("recorder", "purge_entities"):
        async_setup_services(hass)
    now = dt_util.utcnow()

    def rows():
        with recorder_mock.get_session() as session:
            histories = select(StatesMeta.entity_id).select_from(States).join(
                StatesMeta, States.metadata_id == StatesMeta.metadata_id
            ).where(StatesMeta.entity_id.in_([helper, original]))
            stats = select(StatisticsMeta.statistic_id).select_from(Statistics).join(
                StatisticsMeta, Statistics.metadata_id == StatisticsMeta.id
            ).where(StatisticsMeta.statistic_id.in_([helper, original]))
            return set(session.scalars(histories)), set(session.scalars(stats))

    async def read():
        await hass.async_block_till_done()
        await async_recorder_block_till_done(hass)
        return await recorder_mock.async_add_executor_job(rows)

    for name in (original, helper):
        hass.states.async_set(name, "35", {"history_room": room, "history_metric": "absolute_delta"}
                              if name == helper else {"unit_of_measurement": "g/m³"})
        if name == helper and not prior_statistics:
            continue
        async_import_statistics(hass, {
            "statistic_id": name, "source": "recorder", "unit_class": None,
            "unit_of_measurement": "g/m³", "name": None, "has_sum": False,
            "mean_type": StatisticMeanType.ARITHMETIC,
        }, [{"start": now.replace(minute=0, second=0, microsecond=0)-timedelta(hours=1),
             "mean": 35, "min": 35, "max": 35}])
    both = {helper, original}
    baseline = both if prior_statistics else {original}
    assert await read() == (both, baseline)
    await watcher.store.async_save({uid: now.timestamp() - 86401})
    await watcher.reconcile(0)
    assert settings[room] == ["decision"]
    assert registry.async_get(helper) is None
    watcher.close()
    if prior_statistics:
        assert await read() == ({original}, both)
    else:
        assert await read() == ({original}, {original})
    assert hass.states.get(original).state == "35"
