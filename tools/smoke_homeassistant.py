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
from unittest.mock import AsyncMock, patch

from homeassistant import bootstrap, loader
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import __version__
from homeassistant.core import HomeAssistant
from homeassistant.helpers import translation


async def run(folder: str, isolated_network: bool):
    domain = "lueftungsberater"
    (Path(folder) / "custom_components").symlink_to(Path(__file__).resolve().parents[1] / "custom_components")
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
