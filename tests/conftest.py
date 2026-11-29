"""Prepare the system and profile catalogs once for direct sync renderer tests."""
import importlib.util
from pathlib import Path

import pytest


@pytest.fixture(scope="session", autouse=True)
def installed_test_catalogs():
    if importlib.util.find_spec("homeassistant") is not None:
        from custom_components.lueftungsberater import language_packs
        for path in Path(language_packs.__file__).with_name("translations").glob("*.json"):
            language_packs._prepare(path.stem)
