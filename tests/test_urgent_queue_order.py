"""Verify request order independently of scheduler latency."""

import asyncio

import pytest

from test_v0119_http_concurrency_pure import job, setup, started


async def test_warning_overtakes_queued_station(monkeypatch):
    async with setup(monkeypatch, gap=120) as (pacer, client):
        await job(pacer).fetch("json", "station0")
        queued = asyncio.Event()
        enqueue = pacer._enqueue

        def observe(request):
            enqueue(request)
            if not request.urgent:
                queued.set()

        monkeypatch.setattr(pacer, "_enqueue", observe)
        station = job(pacer, deadline=pacer.clock() + 300)
        normal = asyncio.create_task(station.fetch("json", "station1"))
        client.gates["warning"] = asyncio.Event()
        try:
            await asyncio.wait_for(queued.wait(), 1)
            assert not client.started["station1"].is_set()
            warning = job(pacer, "warning", urgent=True, deadline=pacer.clock() + 1000)
            urgent = asyncio.create_task(warning.fetch("json", "warning"))
            try:
                await started(client, "warning")
                assert not urgent.done()
                assert [call[2] for call in client.calls] == ["station0", "warning"]
            finally:
                client.gates["warning"].set()
                assert (await urgent)["url"] == "warning"
            assert not client.started["station1"].is_set()
        finally:
            normal.cancel()
            with pytest.raises(asyncio.CancelledError):
                await normal
