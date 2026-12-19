"""Remote field presence is independent of readings and carries no identifiers."""

import json
from types import SimpleNamespace

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lueftungsberater import api
from custom_components.lueftungsberater.const import DOMAIN, CONF_REMOTE_ROOM_SHARE


@pytest.mark.parametrize("configured", [False, True])
@pytest.mark.parametrize("available", [False, True])
def test_export_whitelists_only_known_display_names(configured, available):
    private = "sensor.private_location"
    attrs = {
        "configured_metrics": [private, "unknown"],
        "source_ignored": private,
        "source_window_entities": ["cover.secret"],
        "indoor_air_quality_values": {"pm2_5": 3, "voc_parts": 0} if available else {},
        "air_quality_values": {"o3": 0} if available else {},
    }
    config = {"access_token": private, "manual_outdoor": {"provider_secret": private}}
    if configured:
        attrs.update(
            source_pm25_inside=private,
            source_voc_inside=private,
            source_surface_temperature=private,
            source_outdoor_co2=private,
        )
        config["manual_outdoor"]["outdoor_o3"] = private
        config["outdoor_wind_speed"] = private
    local = api._export_attributes(attrs, "°C", remote_export=False, entry_data=config)
    assert local == {**attrs, "temperature_display_unit": "°C"}
    exported = api._export_attributes(
        attrs, "°C", remote_export=True, entry_data=config
    )
    assert private not in json.dumps(exported) and "cover.secret" not in json.dumps(
        exported
    )
    assert not any(key.startswith("source_") for key in exported)
    assert exported.get("configured_metrics", []) == (
        [
            "co2_out",
            "mold_risk",
            "o3_out",
            "pm25_in",
            "surface_humidity",
            "surface_temp",
            "voc_in",
            "wind",
        ]
        if configured
        else []
    )
    instances = [{"rooms": [{"attributes": exported}]}]
    assert (
        "configured_metrics"
        not in api._remote_instances_for_protocol(instances, 2)[0]["rooms"][0][
            "attributes"
        ]
    )
    assert api._remote_instances_for_protocol(instances, 3) is instances
    assert ("configured_metrics" in exported) is configured
    assert exported["air_quality_values"] == attrs["air_quality_values"]


@pytest.mark.parametrize("shared", [False, True])
async def test_partial_outage_and_recovery_only_for_shared_room(
    hass, monkeypatch, shared
):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"manual_outdoor": {"outdoor_pm10": "sensor.p"}},
        subentries_data=[
            {
                "title": "Room",
                "subentry_type": "room",
                "unique_id": None,
                "data": {CONF_REMOTE_ROOM_SHARE: shared},
            }
        ],
    )
    entry.add_to_hass(hass)
    monkeypatch.setattr(api, "_advisor_entity_id", lambda *_: "sensor.advisor")
    monkeypatch.setattr(
        api, "get_room_coordinator", lambda *_: SimpleNamespace(data=None)
    )
    for readings in ({"pm10": 12}, {}, {"pm10": 0}):
        hass.states.async_set(
            "sensor.advisor",
            "wait",
            {"source_no2_inside": "sensor.n", "air_quality_values": readings},
        )
        instances = api._local_instances(hass, "°C", remote_export=True)
        rooms = [r for i in instances for r in i["rooms"]]
        assert len(rooms) == int(shared)
        if shared:
            attrs = rooms[0]["attributes"]
            assert attrs["configured_metrics"] == ["no2_in", "pm10_out"]
            assert attrs["air_quality_values"] == readings
            assert "sensor." not in json.dumps(rooms)
        assert not any(
            i["rooms"]
            for i in api._local_instances(
                hass, "°C", remote_export=True, selected_room_keys=set()
            )
        )


async def test_grace_preserves_snapshot_without_confirming_cached_contact(
    hass, freezer, monkeypatch
):
    from datetime import timedelta
    from unittest.mock import AsyncMock
    from custom_components.lueftungsberater import remote

    entry = MockConfigEntry(domain=DOMAIN, data={"entry_kind": "remote"})
    entry.add_to_hass(hass)
    peer = remote.LueftungsberaterRemoteCoordinator(hass, entry)
    monkeypatch.setattr(api, "get_remote_coordinator", lambda *_: peer)
    payload = {
        "instances": [
            {
                "id": "id",
                "name": "Test",
                "rooms": [
                    {
                        "attributes": {
                            "window_open": True,
                            "has_window_contacts": True,
                            "window_data_status": "current",
                        }
                    }
                ],
            }
        ]
    }
    error = remote.RemoteConnectionError("test")
    fetch = AsyncMock(side_effect=[payload, error, error, payload])
    monkeypatch.setattr(remote, "async_fetch_remote_snapshot", fetch)
    try:
        for index in range(4):
            if index == 2:
                freezer.tick(timedelta(minutes=4))
            peer.data = await peer._async_update_data()
            group = api._remote_instances(hass)[0]
            assert group["available"] is (index != 2)
            assert group.get("cached", False) is (index == 1)
            assert bool(group["rooms"]) is (index != 2)
        assert fetch.await_count == 4
        assert (
            payload["instances"][0]["rooms"][0]["attributes"]["window_data_status"]
            == "current"
        )
    finally:
        await peer.async_shutdown()
