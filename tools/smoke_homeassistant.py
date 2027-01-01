"""Exercise the installed HA Core, its real setup flow, registry migration and unload."""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
import argparse
import inspect
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from types import MappingProxyType
from unittest.mock import AsyncMock, Mock, patch

from homeassistant import bootstrap, loader
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import __version__
from homeassistant.core import HomeAssistant
from homeassistant.helpers import translation


async def check_rooms(hass, domain):
    """Check optional entity lifecycle with real HA entity platforms."""
    from homeassistant.helpers import entity_registry as er
    from custom_components.lueftungsberater.coordinator import get_room_coordinator

    registry = er.async_get(hass)
    hass.states.async_set("weather.fixture", "sunny", {"temperature": 18, "humidity": 40})
    for key, value in (("t",21),("h",70),("co2",2200),("ot",18),("oh",40),("h2",45),("co22",700)):
        hass.states.async_set("sensor." + key, str(value))
    hass.states.async_set("cover.roof", "closed")
    hass.states.async_set("binary_sensor.side", "off")
    rooms = [
        {"title": "Room " + str(i), "subentry_type": "room", "unique_id": None,
         "data": {"indoor_temperature": "sensor.t", "indoor_humidity": "sensor.h" + suffix,
                  "co2_entity": "sensor.co2" + suffix, "window_entities": ["cover.roof", "binary_sensor.side"]}}
        for i, suffix in enumerate(("", "2"))
    ]
    entry = ConfigEntry(
        version=1, minor_version=16, domain=domain, title="Rooms", options={},
        data={"entry_kind": "local", "weather_source_mode": "manual", "weather_entity": "weather.fixture",
              "outdoor_temperature": "sensor.ot", "outdoor_humidity": "sensor.oh", "notify_target": "notify.demo",
              "warning_source_mode": "manual", "warning_source": "none"},
        source="user", unique_id=None, subentries_data=rooms, discovery_keys=MappingProxyType({}),
    )
    await hass.config_entries.async_add(entry)
    await hass.async_block_till_done()
    assert entry.state == ConfigEntryState.LOADED
    ids = [registry.async_get_entity_id("binary_sensor", domain, f"{sid}_ventilation_recommended")
           for sid in entry.subentries]
    assert len(set(ids)) == 2 and all(ids)
    for eid in ids:
        assert registry.async_get(eid).disabled_by is None
        assert hass.states.get(eid) is not None

    from homeassistant.components.lovelace.const import LOVELACE_DATA
    from custom_components.lueftungsberater.history_support import history_data, history_sensor_unique_id
    from custom_components.lueftungsberater.history_usage import HistoryUsage
    from custom_components.lueftungsberater.const import CONF_NOTIFY_TARGET

    for row in er.async_entries_for_config_entry(registry, entry.entry_id):
        if row.disabled_by is None:
            assert (row.hidden_by is None) == row.unique_id.endswith(("_advisor", "_ventilation_recommended")), row
    room_id = next(iter(entry.subentries))
    live = registry.async_get_entity_id("sensor", domain, f"{room_id}_advisor")
    board = hass.data[LOVELACE_DATA].dashboards[None]
    watcher = HistoryUsage(hass, entry)
    saved_view = {"views": [{"title": "Rooms", "cards": [
        {"type": "conditional", "conditions": [], "card": {
            "type": "custom:lueftungsberater-history-card", "entity": live, "metrics": ["absolute_delta"]}}
    ]}]}
    await board.async_save(saved_view)
    await watcher.reconcile(0)
    await hass.async_block_till_done()
    assert set(history_data(hass, entry.entry_id)[room_id]) == {"decision", "absolute_delta"}
    uid = history_sensor_unique_id(room_id, "absolute_delta")
    helper = registry.async_get_entity_id("sensor", domain, uid)
    assert registry.async_get(helper).hidden_by == er.RegistryEntryHider.INTEGRATION
    assert hass.states.get(helper).state not in ("unknown", "unavailable")
    await board.async_save({"views": []})
    await watcher.reconcile(0)
    await hass.async_block_till_done()
    assert hass.states.get(helper).state == "unknown"
    assert (await watcher.store.async_load())[uid] > 0
    await board.async_save(saved_view)
    await watcher.reconcile(0)
    await hass.async_block_till_done()
    assert hass.states.get(helper).state not in ("unknown", "unavailable")
    assert (await watcher.store.async_load())[uid] is None
    watcher.close()

    # Real HA menu routing with a local, isolated notify action.
    hass.states.async_set("notify.demo", "unknown")
    sent = []
    async def record(call):
        sent.append(dict(call.data))

    hass.services.async_register("notify", "send_message", record)
    assert entry.data.get(CONF_NOTIFY_TARGET) == "notify.demo"
    edit = await hass.config_entries.flow.async_init(
        domain, context={"source": "reconfigure", "entry_id": entry.entry_id})
    from custom_components.lueftungsberater.config_flow import _local_form_defaults
    defaults = _local_form_defaults(entry)
    defaults = {section: {k: v for k, v in values.items() if v is not None} if isinstance(values, dict) else values for section, values in defaults.items()}
    defaults["notifications"]["prepare_test"] = True
    fid = edit["flow_id"]
    menu = await hass.config_entries.flow.async_configure(fid, defaults)
    assert menu["step_id"] == "notification_test" and not sent
    reply = await hass.config_entries.flow.async_configure(fid, {"next_step_id": "send_notification_test"})
    assert reply["step_id"] == "test_accepted" and len(sent) == 1, (reply, sent)
    back = await hass.config_entries.flow.async_configure(fid, {"next_step_id": "back_to_notifications"})
    assert back["step_id"] == "reconfigure"
    aborted = hass.config_entries.flow.async_abort(fid)
    if inspect.isawaitable(aborted):
        await aborted
    hass.services.async_remove("notify", "send_message")
    print("PASS registry visibility, nested dashboard activation, persisted grace and cancellation, notification menu")
    def coordinators():
        return [get_room_coordinator(hass, entry, room) for room in entry.subentries.values()]

    sizes = []
    for _ in range(6):
        prior = coordinators()
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert all(obj._reason_unsub is None for obj in prior)
        states = [hass.states.get(eid).state for eid in ids]
        assert states == ["on", "off"], states
        sizes.append((sum(c._reason_unsub is not None for c in coordinators()),
                      sum(1 for task in asyncio.all_tasks() if domain in getattr(
                          getattr(task.get_coro(), "cr_code", None), "co_filename", ""))))
    assert len(set(sizes)) == 1, sizes
    # Exercise the real resolver and entity registry, substituting only the
    # authenticated WebSocket client. A remote peer must get the same reason.
    from custom_components.lueftungsberater import api
    client = Mock(subscriptions={})
    client.user.permissions.check_entity.return_value = True
    target = next(iter(entry.subentries))
    advisor = registry.async_get_entity_id("sensor", domain, f"{target}_advisor")
    api.websocket_reason(hass, client, {"id": 17, "entity": advisor})
    assert 17 in client.subscriptions
    first = client.send_event.call_args.args[1]["attributes"]
    assert first["reason_category"] == "inside_co2"
    assert first["reason"] == hass.states.get(advisor).attributes["reason"]
    exported = api._local_instances(hass, "°C", remote_export=True)
    assert exported[0]["rooms"][0]["attributes"]["reason"] == first["reason"]
    client.subscriptions.pop(17)()
    hass.states.async_set("sensor.t", "unavailable")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    states = [hass.states.get(eid).state for eid in ids]
    assert states == ["unavailable", "unavailable"], states
    for eid in ids:
        registry.async_update_entity(eid, disabled_by=er.RegistryEntryDisabler.USER)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert all(hass.states.get(eid) is None for eid in ids)
    assert await hass.config_entries.async_unload(entry.entry_id)
    print(f"PASS HA {__version__} two rooms, enable/disable, mixed contacts, missing values, 8 reloads. "
          f"(rotation timers, matching tasks) {sizes}")


async def run(folder: str, isolated_network: bool):
    domain = "lueftungsberater"
    (Path(folder) / "custom_components").symlink_to(Path(__file__).resolve().parents[1] / "custom_components")
    await asyncio.to_thread(Path(folder, "configuration.yaml").touch, exist_ok=False)
    sys.path.insert(0, folder)
    hass = HomeAssistant(folder)
    hass.config.skip_pip = True
    loader.async_setup(hass)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    adapter_context = (patch("homeassistant.components.network.network.async_load_adapters", AsyncMock(return_value=[]))
                       if isolated_network else nullcontext())
    with adapter_context:
        try:
            config = {"homeassistant": {"name": "Test", "latitude": 0, "longitude": 0, "time_zone": "UTC",
                       "unit_system": "metric"}, "http": {"server_host": "127.0.0.1", "server_port": port},
                       "lovelace": {}}
            assert await bootstrap.async_from_config_dict(config, hass) is not None
            await hass.async_start()
            await check_rooms(hass, domain)
            flow = await hass.config_entries.flow.async_init(domain, context={"source": "user"})
            assert flow["type"] == "menu"
            local = await hass.config_entries.flow.async_configure(flow["flow_id"], {"next_step_id": "local"})
            assert local["step_id"] == "local" and local["type"] == "form"
            aborted = hass.config_entries.flow.async_abort(flow["flow_id"])
            if inspect.isawaitable(aborted):
                await aborted
            entry = ConfigEntry(version=1, minor_version=15, domain=domain, title="Fixture", options={},
                                data={"entry_kind": "local", "weather_source_mode": "manual", "weather_entity": "weather.fixture",
                                      "warning_source_mode": "manual", "warning_source": "removed_warning_source"},
                                source="user", unique_id=None, subentries_data=[], discovery_keys=MappingProxyType({}))
            await hass.config_entries.async_add(entry)
            assert entry.minor_version == 16 and entry.state == ConfigEntryState.LOADED
            from custom_components.lueftungsberater.language_packs import async_prepare_language, card_messages
            for language in ("de", "tr", "en"):
                await async_prepare_language(hass, language)
                assert card_messages(language)["editor_compact"]
                flow_text = await translation.async_get_translations(hass, language, "config", {domain})
                assert any(key.endswith("advanced_warnings.name") for key in flow_text)
                names = await translation.async_get_translations(hass, language, "entity", {domain})
                name = names[f"component.{domain}.entity.binary_sensor.ventilation_recommended.name"]
                assert name == {"de": "Lüftung empfohlen", "en": "Ventilation recommended",
                                "tr": "Havalandırma öneriliyor"}[language], name
            from custom_components.lueftungsberater.const import (
                CONF_INSTANCE_NAME, CONF_WARNING_SOURCE_MODE, CONF_WARNING_SOURCE, CONF_WEATHER,
                CONF_WEATHER_SOURCE_MODE, WEATHER_SOURCE_MANUAL, WARNING_SOURCE_AUTO, WARNING_SOURCE_NONE,
            )
            edit = await hass.config_entries.flow.async_init(
                domain, context={"source": "reconfigure", "entry_id": entry.entry_id})
            assert edit["errors"] == {"base": "warning_source_missing"}
            # Unload before choosing automatic warning feeds in the isolated smoke environment.
            assert await hass.config_entries.async_unload(entry.entry_id)
            result = await hass.config_entries.flow.async_configure(edit["flow_id"], {
                CONF_INSTANCE_NAME: "Renamed", "general": {CONF_WARNING_SOURCE_MODE: WARNING_SOURCE_AUTO,
                    CONF_WARNING_SOURCE: WARNING_SOURCE_NONE, CONF_WEATHER_SOURCE_MODE: WEATHER_SOURCE_MANUAL,
                    CONF_WEATHER: "weather.fixture"}})
            assert result["reason"] == "reconfigure_successful" and entry.title == "Renamed"
            assert entry.data[CONF_WARNING_SOURCE] == WARNING_SOURCE_NONE and entry.data[CONF_WEATHER] == "weather.fixture"
            print(f"PASS Home Assistant {__version__}: menu, local form, migration 1.15 -> 1.16, setup, "
                  "three catalogs, missing warning prompt, unload and reconfigure.")
        finally:
            await hass.async_stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated-network", action="store_true", help="Use an empty adapter list when the host blocks netlink.")
    options = parser.parse_args()
    with TemporaryDirectory() as directory:
        asyncio.run(run(directory, options.isolated_network))
