"""Local, read-only catalogs. Only installed language codes occupy the cache."""
from __future__ import annotations

import json
import logging
from pathlib import Path
import re
from threading import Lock
from string import Formatter

from homeassistant.helpers.importlib import async_import_module

_LOGGER = logging.getLogger(__name__)
_DIRECTORY = Path(__file__).parent / "translations"
_CODE = re.compile(r"[a-z]{2,8}(?:-[a-z0-9]{1,8})*")
_paths: dict[str, Path] | None = None
_catalogs: dict[str, dict[str, str]] = {}
_lock = Lock()


def _code(language: str | None) -> str:
    code = str(language or "en").lower().replace("_", "-")
    return code if len(code) <= 64 and _CODE.fullmatch(code) else "en"


def normalize_language(language: str | None) -> str:
    code = _code(language)
    return next((k for k in (code, code.split("-")[0]) if k in (_paths or {})), "en")


def placeholders(template: str) -> frozenset[str]:
    """Only named plain-text placeholders are part of the catalog format."""
    names = set()
    for _, name, spec, conversion in Formatter().parse(template):
        if name is not None:
            if not name.isidentifier() or spec or conversion:
                raise ValueError(f"Invalid placeholder {name!r}")
            names.add(name)
    return frozenset(names)


def _load_strings(key: str) -> dict[str, str]:
    values = json.loads(_paths[key].read_text(encoding="utf-8"))["common"]
    result = {}
    for name, value in values.items():
        if not isinstance(value, str) or not value.strip():
            continue
        try:
            names = placeholders(value)
            if key != "en" and (reference := _catalogs["en"].get(name)) is not None:
                if names != placeholders(reference):
                    continue
        except ValueError:
            continue
        result[name] = value
    return result


def _prepare(language: str | None) -> str:
    """Discover and load only English, the base and the requested variant, off-loop."""
    global _paths
    with _lock:
        if _paths is None:
            _paths = {p.stem.lower().replace("_", "-"): p for p in _DIRECTORY.glob("*.json")
                      if _CODE.fullmatch(p.stem.lower().replace("_", "-"))}
        code = normalize_language(language)
        for key in dict.fromkeys(("en", code.split("-")[0], code)):
            if key in _catalogs or key not in _paths:
                continue
            try:
                _catalogs[key] = _load_strings(key)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                _LOGGER.warning("Unable to load language pack %s", key)
                _catalogs[key] = {}
        return code


async def async_prepare_language(hass, language: str | None) -> str:
    code = normalize_language(language)
    if code in _catalogs:
        return code
    return await hass.async_add_executor_job(_prepare, language)


async def async_profile_language(hass, user_id: str | None) -> str:
    """Resolve an optional frontend profile without making it a setup dependency."""
    language = hass.config.language
    if user_id:
        try:
            storage = await async_import_module(hass, "homeassistant.components.frontend.storage")
            store = await storage.async_user_store(hass, user_id)
            preferences = store.data.get("language")
            if isinstance(preferences, dict) and isinstance(preferences.get("language"), str):
                language = preferences["language"].strip() or language
        except Exception:  # The frontend store is optional across HA versions.
            _LOGGER.debug("Frontend profile language unavailable", exc_info=True)
    return await async_prepare_language(hass, language)


def _layers(language):
    code = normalize_language(language)
    return (code, code.split("-")[0], "en")


def message(language: str | None, key: str, *, fallback: str | None = None, **values) -> str:
    for code in _layers(language):
        template = _catalogs.get(code, {}).get(key)
        if template is not None:
            try:
                return template.format_map(values)
            except (KeyError, ValueError, IndexError, AttributeError):
                continue
    return key if fallback is None else fallback


def card_messages(language: str) -> dict[str, str]:
    """Only send presentation copy used by the cards, over authenticated WS."""
    result = {}
    for code in reversed(_layers(language)):
        for k, text in _catalogs.get(code, {}).items():
            if k.startswith("ui_"):
                result[k[3:]] = text
            elif k.startswith("rec_"):
                result["recommendation_" + k[4:]] = text
    return result
