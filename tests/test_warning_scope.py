"""Civil warning scope and manual NINA scheduling."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import outside, providers, warning_language

from test_warning_actions import manual, warning


@pytest.mark.parametrize("language,text,expected", [
    ("de", "Halten Sie alle Fenster geschlossen, bis diese Anweisung aufgehoben wird.", True),
    ("de", "Die Anweisung, Fenster geschlossen zu halten, gilt bis zum Widerruf.", True),
    ("de", "Die Anweisung, Fenster geschlossen zu halten, wurde nie aufgehoben.", True),
    ("de", "Die Anweisung, Fenster geschlossen zu halten, wurde aufgehoben.", False),
    ("de", "Die Empfehlung zur Räumung ist aufgehoben, Fenster weiterhin geschlossen halten.", True),
    ("de", "Betreten Sie nicht das Haus, alle Fenster und Türen schließen!", True),
    ("de", "Schließen Sie alle\nFenster, damit kein Rauch eindringt.", True),
    ("de", "Weder Fenster noch Türen müssen geschlossen werden.", False),
    ("de", "Wegen beschädigter Fenster muss die Schule geschlossen werden.", False),
    ("de", "Wegen Schäden an der Lüftungsanlage muss das Gebäude geschlossen werden.", False),
    ("de", "Falls Sie Rauch bemerken,<br>schließen Sie die Fenster.", False),
    ("de", "Müssen alle Fenster geschlossen werden?", False),
    ("de", "Schließen Sie\nalle Fenster.", True),
    ("de", "Schließen Sie Fenster nur dann, wenn Sie Rauch wahrnehmen.", False),
    ("de", "Schließen Sie die Fenster auch dann, wenn Sie keinen Rauch sehen.", True),
    ("en", "Keep windows closed even if you see no smoke.", True),
    ("de", "Halten Sie bis zur Entwarnung Fenster und Türen geschlossen.", True),
    ("de", "Halten Sie Fenster und Türen bis zur Entwarnung geschlossen!", True),
    ("de", "Halten Sie bis auf Weiteres alle Fenster geschlossen.", True),
    ("de", "Schließen Sie bis auf Weiteres alle Fenster.", True),
    ("de", "Öffnen Sie bis zur Entwarnung keine Fenster.", True),
    ("de", "Öffnen Sie bis auf Weiteres keine Fenster.", True),
    ("de", "Lüften Sie bis zur Entwarnung nicht!", True),
    ("de", "Bis zur Entwarnung: Nicht lüften!", True),
    ("de", "Schließen Sie vorsichtshalber Ihre Fenster und Türen.", True),
    ("de", "Halten Sie die Fenster in Ihrer Wohnung geschlossen.", True),
    ("de", "Schalten Sie die Lüftung und die Klimaanlage ab.", True),
    ("de", "Die Anweisung, Fenster bis zur Entwarnung zu schließen, wurde aufgehoben.", False),
    ("de", "Bis zur Entwarnung muss die Schule wegen beschädigter Fenster geschlossen werden.", False),
    ("de", "Öffnen Sie bis zur Entwarnung die Fenster.", False),
    ("de", "Schließen Sie bis zum Widerruf keine Fenster.", False),
    ("de", "Lüften Sie nicht.", True),
    ("de", "Öffnen Sie keine Fenster und Türen.", True),
    ("de", "Öffnen Sie bitte die Fenster nicht.", True),
    ("de", "Fenster dürfen nicht geöffnet werden.", True),
    ("de", "Wenn es wieder brennt, öffnen Sie keine Fenster.", False),
    ("de", "Öffnen Sie die Fenster.", False),
    ("de", "Schließen Sie keine Fenster.", False),
    ("en", "Do not open windows or doors.", True),
    ("en", "Do not ventilate.", True),
    ("fr", "Ne sortez pas et fermez les fenêtres.", True),
    ("fr", "Restez chez vous et ne fermez pas les fenêtres.", False),
    ("en", "If smoke returns, do not open windows.", False),
    ("en", "Do not\nclose the windows.", False),
    ("en", "Do not<br>turn off ventilation.", False),
    ("en", "Do not, under any circumstances, keep windows closed.", False),
    ("en", "Keep windows closed and use the phone only if necessary.", True),
    ("en", "Keep the windows closed until this order has been lifted.", True),
    ("en", "The order to keep windows closed has been lifted.", False),
])
@pytest.mark.parametrize("code", ["", "Shelter"])
def test_scoped_actions(language, text, expected, code):
    now = dt_util.utcnow()
    block = dict(language=language, instruction=text, severity="Severe")
    if code:
        block["responseType"] = [code]
    record = warning(now, [block])
    action, _, _ = warning_language.action_context(record, providers._evaluate_air_warning, now)
    assert (action == "danger") is expected
    for attrs in (block, {"info": [block]}):
        assert manual(record, attrs).official_close_instruction is expected


@pytest.mark.parametrize("description,release", [
    ("Die Warnung bleibt vorerst in Kraft.", False),
    ("Im Süden gilt die Warnung unverändert.", False),
    ("Die Warnung gilt nach wie vor.", False),
    ("Die Entwarnung ist nichtig.", False),
    ("Die Gefahr ist noch nicht gebannt.", False),
    ("Die Warnung wurde aufgehoben, die Straßensperrung bleibt in Kraft.", True),
    ("Die Gefahr ist vorüber, die Feuerwehr ist noch aktiv.", True),
    ("Nach Abschluss der Messungen gibt die Feuerwehr Entwarnung. Die Gefahr ist vorüber.", True),
])
@pytest.mark.parametrize("code", ["", "AllClear"])
def test_subject_of_withdrawal(description, release, code):
    now = dt_util.utcnow()
    block = dict(language="de", headline="Entwarnung", description=description)
    if code:
        block["responseType"] = [code]
    record = warning(now, [block], update=True)
    status, _, uncertain = warning_language.action_context(record, providers._evaluate_air_warning, now)
    assert (status, uncertain) == (("clear", False) if release else ("none", True))


def test_cached_language_does_not_cache_applicability():
    now = dt_util.utcnow()
    text = "Lüften Sie nicht."
    record = warning(now, [{"language": "de", "instruction": text,
                            "expires": (now + timedelta(seconds=30)).isoformat()}])
    cache = warning_language._cached_actions
    cache.cache_clear()
    for _ in range(10):
        assert warning_language.action_context(record, providers._evaluate_air_warning, now)[0] == "danger"
    assert cache.cache_info().hits >= 9
    assert cache.cache_info().maxsize == 256
    assert warning_language.action_context(record, providers._evaluate_air_warning, now + timedelta(minutes=1))[0] == "none"
    assert not providers._matches_close_instruction("Lüften Sie wieder.")
    size = cache.cache_info().currsize
    assert providers._matches_close_instruction("Hinweis. " * 600 + text)
    assert cache.cache_info().currsize == size


@pytest.fixture
def coordinator(hass, monkeypatch):
    cls = outside.LueftungsberaterOutsideCoordinator
    instance = cls.__new__(cls)
    instance.hass = hass
    instance.entry = SimpleNamespace(entry_id="sample")
    instance._started = True
    instance._awaiting_manual = False
    instance._manual_task = None
    instance._manual_starting = instance._manual_pending = instance._nina_retry = False
    instance._create_background_task = lambda coro, name: asyncio.create_task(coro, name=name, eager_start=True)
    instance.async_refresh = AsyncMock()
    instance.async_request_refresh = AsyncMock()
    monkeypatch.setattr(outside, "async_refresh_hourly_forecast", AsyncMock())
    monkeypatch.setattr(outside, "async_refresh_nina_details", AsyncMock(return_value=(False, False)))
    return instance


async def test_completed_refresh_does_not_occupy_slot(coordinator):
    coordinator._queue_manual_refresh()
    assert coordinator._manual_task is None
    outside.async_refresh_nina_details.return_value = (True, False)
    coordinator._queue_manual_refresh()
    assert coordinator._manual_task is None
    assert outside.async_refresh_nina_details.await_count == 2
    coordinator.async_refresh.assert_awaited_once()


@pytest.mark.parametrize("stop", [False, True])
async def test_single_follow_up_or_unload(coordinator, stop):
    release = asyncio.Event()

    async def details(*args):
        await release.wait()
        return True, False

    outside.async_refresh_nina_details.side_effect = details
    coordinator._queue_manual_refresh()
    task = coordinator._manual_task
    for _ in range(100):
        coordinator._queue_manual_refresh()
    assert outside.async_refresh_nina_details.await_count == 1
    if stop:
        coordinator._started = False
        task.cancel()
    release.set()
    await asyncio.gather(task, return_exceptions=stop)
    assert coordinator._manual_task is None
    assert outside.async_refresh_nina_details.await_count == (1 if stop else 2)


async def test_late_callback_cannot_erase_successor(coordinator):
    gate = asyncio.Event()

    async def wait(*args):
        await gate.wait()
        return False, False

    outside.async_refresh_nina_details.side_effect = wait
    coordinator._queue_manual_refresh()
    owner = coordinator._manual_task
    coordinator._manual_finished(asyncio.get_running_loop().create_future())
    assert coordinator._manual_task is owner
    gate.set()
    await asyncio.gather(owner)
    assert coordinator._manual_task is None


async def test_one_retry_at_existing_tick(coordinator):
    outside.async_refresh_nina_details.return_value = False, True
    coordinator._queue_manual_refresh()
    for _ in range(3):
        coordinator._handle_local_tick(None)
    assert outside.async_refresh_nina_details.await_count == 2
    assert outside.async_refresh_hourly_forecast.await_count == 1



async def test_failed_task_releases_slot(coordinator):
    gate = asyncio.Event()

    async def fail(*args):
        await gate.wait()
        raise RuntimeError("unavailable")

    outside.async_refresh_nina_details.side_effect = fail
    coordinator._queue_manual_refresh()
    gate.set()
    with pytest.raises(RuntimeError, match="unavailable"):
        await coordinator._manual_task
    assert coordinator._manual_task is None
    outside.async_refresh_nina_details.side_effect = None
    coordinator._queue_manual_refresh()
    assert outside.async_refresh_nina_details.await_count == 2
