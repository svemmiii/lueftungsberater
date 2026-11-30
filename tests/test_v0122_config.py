"""Native reconfigure forms, stale warning references, registry and language fallback."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lueftungsberater import config_flow as flow, language_packs as packs
from custom_components.lueftungsberater.const import (
    CONF_ENTRY_KIND, CONF_INSTANCE_NAME, CONF_MANUAL_OUTDOOR, CONF_NOTIFY_TARGET,
    CONF_OUTDOOR_NO2, CONF_SHOW_GENERAL_WARNINGS, CONF_WARNING_SOURCE, CONF_WARNING_SOURCE_MODE,
    DOMAIN, ENTRY_KIND_LOCAL, WARNING_SOURCE_AUTO, WARNING_SOURCE_AUTO_PLUS_MANUAL,
    WARNING_SOURCE_MANUAL, WARNING_SOURCE_NONE,
)


def config(hass, mode, source):
    item = MockConfigEntry(domain=DOMAIN, title="Old", version=1, minor_version=16, data={
        CONF_ENTRY_KIND: ENTRY_KIND_LOCAL, CONF_WARNING_SOURCE_MODE: mode, CONF_WARNING_SOURCE: source,
        CONF_MANUAL_OUTDOOR: {CONF_OUTDOOR_NO2: "sensor.old_no2_index"}, CONF_NOTIFY_TARGET: "notify.phone",
        CONF_SHOW_GENERAL_WARNINGS: True, "future_flag": 1,
    })
    item.add_to_hass(hass)
    return item


async def open_flow(hass, item):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": item.entry_id}
    )


def suggested(result):
    schema = result["data_schema"].schema[flow.SECTION_GENERAL].schema.schema
    marker = next(k for k in schema if k == CONF_WARNING_SOURCE)
    return marker.description["suggested_value"], schema[marker].config["options"]


@pytest.mark.parametrize("old", ["removed-12345", WARNING_SOURCE_NONE, "retained"])
async def test_rename_from_native_schema_in_auto_mode(hass, enable_custom_integrations, old):
    warning = MockConfigEntry(domain="nina", title="Local warnings", entry_id="retained", data={})
    warning.add_to_hass(hass)
    item = config(hass, WARNING_SOURCE_AUTO, old)
    result = await open_flow(hass, item)
    source, options = suggested(result)
    assert source == ("retained" if old == "retained" else WARNING_SOURCE_NONE)
    assert not result["errors"] and source in [v["value"] for v in options]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        CONF_INSTANCE_NAME: "New", flow.SECTION_GENERAL: {CONF_WARNING_SOURCE_MODE: WARNING_SOURCE_AUTO,
                                                        CONF_WARNING_SOURCE: source}})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    assert item.title == "New" and item.data[CONF_WARNING_SOURCE] == source
    assert item.data[CONF_NOTIFY_TARGET] == "notify.phone" and item.data["future_flag"] == 1
    assert item.data[CONF_MANUAL_OUTDOOR][CONF_OUTDOOR_NO2] == "sensor.old_no2_index"
    assert item.data[CONF_SHOW_GENERAL_WARNINGS]


@pytest.mark.parametrize("mode", [WARNING_SOURCE_MANUAL, WARNING_SOURCE_AUTO_PLUS_MANUAL])
async def test_deleted_reinstalled_warning_requires_explicit_replacement(hass, enable_custom_integrations, mode):
    new = MockConfigEntry(domain="nina", title="Same name", data={})
    new.add_to_hass(hass)
    item = config(hass, mode, "removed-12345")
    result = await open_flow(hass, item)
    assert result["errors"] == {"base": "warning_source_missing"}
    source, options = suggested(result)
    assert source == WARNING_SOURCE_NONE and "removed-12345" not in str(options)
    form = {CONF_INSTANCE_NAME: "New", flow.SECTION_GENERAL: {CONF_WARNING_SOURCE_MODE: mode,
                                                              CONF_WARNING_SOURCE: source}}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert result["errors"]["base"] == "warning_source_missing" and item.title == "Old"
    form[flow.SECTION_GENERAL][CONF_WARNING_SOURCE] = new.entry_id
    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert result["reason"] == "reconfigure_successful" and item.data[CONF_WARNING_SOURCE] == new.entry_id


async def test_provider_removed_between_open_and_save(hass, enable_custom_integrations):
    # Use a built-in helper with no external cloud dependency for real HA removal.
    old = MockConfigEntry(domain="input_boolean", title="Old service", data={})
    old.add_to_hass(hass)
    item = config(hass, WARNING_SOURCE_MANUAL, old.entry_id)
    result = await open_flow(hass, item)
    await hass.config_entries.async_remove(old.entry_id)
    form = {CONF_INSTANCE_NAME: "New", flow.SECTION_GENERAL: {CONF_WARNING_SOURCE_MODE: WARNING_SOURCE_MANUAL,
                                                              CONF_WARNING_SOURCE: old.entry_id}}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert result["errors"] == {"base": "warning_source_missing"}
    form[flow.SECTION_GENERAL] = {CONF_WARNING_SOURCE_MODE: WARNING_SOURCE_AUTO, CONF_WARNING_SOURCE: WARNING_SOURCE_NONE}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert result["reason"] == "reconfigure_successful"


async def test_friendly_duplicate_titles_unloaded_registry_and_stored_entity(hass, enable_custom_integrations):
    secret = "01KVZH3VXPAHMXG9TT483JC4AP"
    for eid, title in (("first", "Town"), ("second", "Town"), (secret, secret)):
        MockConfigEntry(domain="nina", title=title, entry_id=eid, data={}).add_to_hass(hass)
    options = flow._warning_source_options(hass)
    labels = {o["value"]: o["label"] for o in options}
    assert labels["first"] != labels["second"] and labels[secret] == "NINA"
    assert all("Town" in labels[k] for k in ("first", "second"))
    generic = MockConfigEntry(domain="example", data={})
    generic.add_to_hass(hass)
    item = config(hass, WARNING_SOURCE_MANUAL, generic.entry_id)
    result = await open_flow(hass, item)
    assert not result["errors"] and suggested(result)[0] == generic.entry_id
    registry = er.async_get(hass)
    sensor = registry.async_get_or_create("sensor", "example", "no2", suggested_object_id="old_no2_index")
    assert hass.states.get(sensor.entity_id) is None
    selector = flow._air_sensor_selector("no2", hass, sensor.entity_id)
    assert sensor.entity_id in selector.config["include_entities"]


@pytest.mark.parametrize("failure", ["import", "removed_helper", "read", "malformed"])
async def test_profile_failures_preserve_system_language(hass, monkeypatch, failure):
    hass.config.language = "de"
    obj = SimpleNamespace()
    if failure == "read":
        obj.async_user_store = AsyncMock(side_effect=OSError("broken profile"))
    elif failure == "malformed":
        obj.async_user_store = AsyncMock(return_value=SimpleNamespace(data=None))
    importer = AsyncMock(side_effect=ImportError if failure == "import" else None, return_value=obj)
    monkeypatch.setattr(packs, "async_import_module", importer)
    caller = SimpleNamespace(hass=hass, context={"user_id": "opaque"})
    assert await flow.LueftungsberaterConfigFlow._async_form_language(caller) == "de"
    hass.config.language = "eo"
    assert await flow.LueftungsberaterConfigFlow._async_form_language(caller) == "en"


async def test_legacy_modes_and_nested_assignments_survive_rename(hass, enable_custom_integrations):
    from custom_components.lueftungsberater.const import CONF_WEATHER, CONF_WEATHER_SOURCE_MODE, WEATHER_SOURCE_MANUAL
    provider = MockConfigEntry(domain="nina", title="Local", data={})
    provider.add_to_hass(hass)
    old = MockConfigEntry(domain=DOMAIN, title="Legacy", data={
        CONF_WEATHER: "weather.house", CONF_WARNING_SOURCE: provider.entry_id,
        CONF_MANUAL_OUTDOOR: {"extra_sensor_option": "untouched"}, CONF_OUTDOOR_NO2: "sensor.legacy_no2",
    })
    old.add_to_hass(hass)
    form = await open_flow(hass, old)
    general = {str(key): key.description["suggested_value"] for key in
               form["data_schema"].schema[flow.SECTION_GENERAL].schema.schema if key.description}
    assert general[CONF_WARNING_SOURCE_MODE] == WARNING_SOURCE_MANUAL
    assert general[CONF_WEATHER_SOURCE_MODE] == WEATHER_SOURCE_MANUAL
    updated = await hass.config_entries.flow.async_configure(form["flow_id"], {
        CONF_INSTANCE_NAME: "Renamed", flow.SECTION_GENERAL: {k: v for k, v in general.items() if v is not None},
    })
    assert updated["reason"] == "reconfigure_successful"
    assert old.data[CONF_MANUAL_OUTDOOR] == {"extra_sensor_option": "untouched", CONF_OUTDOOR_NO2: "sensor.legacy_no2"}
