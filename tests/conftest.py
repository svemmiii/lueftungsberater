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


@pytest.fixture(scope="session")
def region_database():
    import os
    database = Path(os.environ.get(
        "LB_REGION_DB", Path(__file__).resolve().parents[1] / ".geotests" / "regions.sqlite",
    )).resolve()
    if not database.is_file():
        pytest.fail("Prepare the approved test fixture first: python tools/prepare_region_tests.py")
    return database


@pytest.fixture(scope="session", autouse=True)
def standalone_regions():
    """Only direct synchronous parser tests need an implicit database."""
    if importlib.util.find_spec("homeassistant") is None:
        yield
        return
    import os
    from custom_components.lueftungsberater import warning_regions as wr

    original = wr._DATABASE
    path = Path(os.environ.get("LB_REGION_DB", Path(__file__).resolve().parents[1] / ".geotests/regions.sqlite"))
    if path.is_file():
        wr._DATABASE = path.resolve()
    try:
        yield
    finally:
        wr.geocode_geometry.cache_clear()
        wr._DATABASE = original


@pytest.fixture
async def installed_regions(hass, region_database, tmp_path):
    """Provide an actual, preinstalled cache for the existing simulated feed tests."""
    from custom_components.lueftungsberater import region_store as store
    import shutil
    manager = store.Store(tmp_path, tmp_path / "absent.sqlite")
    await hass.async_add_executor_job(shutil.copyfile, region_database, manager.active)
    hass.data[store.KEY] = manager
    manager.request(hass)
    await manager.task
    assert manager.version == manager.release
    yield manager
    await manager.task
