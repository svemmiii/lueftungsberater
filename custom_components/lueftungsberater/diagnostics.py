"""On-demand, entry-scoped HTTP polling diagnostics."""
from __future__ import annotations

import re

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN, DATA_AUTO_PROVIDER_CACHE


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict:
    state = hass.data.get(DOMAIN, {}).get(DATA_AUTO_PROVIDER_CACHE, {}).get(entry.entry_id)
    stats = getattr(state, "polling_diagnostics", {})
    polling = {key: stats[key] for key in (
        "requests", "retries", "spacing_seconds", "queued", "deadline_overrides",
        "urgent_bypasses", "expected_requests_per_hour",
    ) if key in stats}
    sources = {}
    for name, source in stats.get("sources", {}).items():
        # Provider exceptions may contain a URL, coordinates or credentials.
        error = source.get("error")
        safe = re.fullmatch(r"(?:[A-Za-z]+(?:Error|Exception)(?:: HTTP [1-5][0-9]{2})?|provider_unavailable|refresh_budget_exhausted|nina_partial_failure)", str(error))
        sources[name] = {
            "last_attempt": source.get("last_attempt"),
            "last_success": source.get("last_success"),
            "error": safe.group() if safe else "**REDACTED**" if error else None,
        }
    polling["sources"] = sources
    return {"http_polling": polling}
