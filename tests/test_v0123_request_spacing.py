"""Spacing at the client boundary, including tasks delayed after dispatch."""

import asyncio
from unittest.mock import patch

import pytest

from test_v0119_http_concurrency_pure import job, setup, started


def delay_first_transport(monkeypatch, pacer):
    """Hold only the first transport, leaving the queue and later tasks runnable."""
    waiting, release = asyncio.Event(), asyncio.Event()
    start = pacer._start_transport
    create = asyncio.create_task

    def defer(coro):
        async def run_later():
            waiting.set()
            await release.wait()
            return await coro

        task = create(run_later())
        # Cancellation before the first turn must also dispose of the coroutine.
        task.add_done_callback(lambda _: coro.close())
        return task

    def intercept(request):
        monkeypatch.setattr(pacer, "_start_transport", start)
        with patch.object(asyncio, "create_task", defer):
            start(request)

    monkeypatch.setattr(pacer, "_start_transport", intercept)
    return waiting, release


@pytest.mark.parametrize("eager", [False, True])
@pytest.mark.parametrize("delay", [0, 0.006, 0.025])
async def test_real_client_spacing_even_when_dispatch_is_late(
    monkeypatch, delay, eager
):
    gap = 0.010
    async with setup(monkeypatch, gap=gap) as (pacer, client):
        loop = asyncio.get_running_loop()
        previous = loop.get_task_factory()
        loop.set_task_factory(asyncio.eager_task_factory if eager else None)
        try:
            if delay:
                waiting, release = delay_first_transport(monkeypatch, pacer)
            session = job(pacer)
            calls = asyncio.gather(
                *(session.fetch("json", f"station{i // 2}") for i in range(10))
            )
            try:
                if delay:
                    await asyncio.wait_for(waiting.wait(), 1)
                    await asyncio.sleep(delay)
                    assert not client.calls
                    release.set()
                results = await asyncio.wait_for(calls, 2)
            finally:
                if not calls.done():
                    calls.cancel()
                    await asyncio.gather(calls, return_exceptions=True)
            assert [r["url"] for r in results] == [
                f"station{i // 2}" for i in range(10)
            ]
            assert [c[2] for c in client.calls] == [f"station{i}" for i in range(5)]
            times = [c[0] for c in client.calls]
            assert all(b - a >= gap for a, b in zip(times, times[1:]))
            assert pacer.requests == session.count == 5
            assert pacer.deadline_overrides == pacer.urgent_bypasses == 0
        finally:
            loop.set_task_factory(previous)


@pytest.mark.parametrize("exception", ["warning", "deadline", "bootstrap"])
async def test_priority_can_overtake_a_delayed_start(monkeypatch, exception):
    gap = 0.030
    async with setup(monkeypatch, gap=gap) as (pacer, client):
        waiting, release = delay_first_transport(monkeypatch, pacer)
        first = asyncio.create_task(job(pacer).fetch("json", "station"))
        await asyncio.wait_for(waiting.wait(), 1)
        special = job(
            pacer,
            urgent=exception == "warning",
            bootstrap=exception == "bootstrap",
            deadline=pacer.clock() + (1 if exception == "deadline" else 1100),
        )
        await asyncio.wait_for(special.fetch("json", exception), 1)
        assert not first.done()
        release.set()
        assert (await asyncio.wait_for(first, 1))["url"] == "station"
        assert [c[2] for c in client.calls] == [exception, "station"]
        assert client.calls[1][0] - client.calls[0][0] >= gap
        assert pacer.requests == 2
        assert pacer.deadline_overrides == int(exception == "deadline")
        assert pacer.urgent_bypasses == int(exception == "warning")


async def test_preempted_shared_fetch_can_still_be_promoted(monkeypatch):
    async with setup(monkeypatch, gap=120) as (pacer, client):
        waiting, release = delay_first_transport(monkeypatch, pacer)
        first = asyncio.create_task(job(pacer).fetch("json", "shared"))
        await asyncio.wait_for(waiting.wait(), 1)
        urgent = job(pacer, urgent=True)
        await asyncio.wait_for(urgent.fetch("json", "warning"), 1)
        release.set()
        async with asyncio.timeout(1):
            while not pacer.queue and not first.done():
                await asyncio.sleep(0)
        assert len(pacer.queue) == 1 and not first.done()
        second = await asyncio.wait_for(urgent.fetch("json", "shared"), 1)
        assert await first == second
        assert [c[2] for c in client.calls] == ["warning", "shared"]
        assert pacer.requests == 2 and pacer.retries == 0


@pytest.mark.parametrize("close", [False, True])
async def test_cancel_before_start_neither_uses_a_gap_nor_strands_the_queue(
    monkeypatch, close
):
    async with setup(monkeypatch, gap=120) as (pacer, client):
        waiting, _ = delay_first_transport(monkeypatch, pacer)
        first = asyncio.create_task(job(pacer).fetch("json", "cancelled"))
        await asyncio.wait_for(waiting.wait(), 1)
        assert pacer.last_request is None and pacer.requests == 0
        if close:
            await pacer.close()
        else:
            first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        if not close:
            await asyncio.wait_for(job(pacer).fetch("json", "next"), 1)
            assert [c[2] for c in client.calls] == ["next"]
        else:
            assert not client.calls
    assert not pacer._starting and not pacer.queue and not pacer._transports


async def test_slow_response_does_not_hold_the_start_gate(monkeypatch):
    gap = 0.010
    async with setup(monkeypatch, gap=gap) as (pacer, client):
        client.gates["slow"] = asyncio.Event()
        session = job(pacer)
        first = asyncio.create_task(session.fetch("json", "slow"))
        await started(client, "slow")
        await asyncio.wait_for(session.fetch("json", "next"), 1)
        assert not first.done() and client.normal_peak == 2
        assert client.calls[1][0] - client.calls[0][0] >= gap
        client.gates["slow"].set()
        await first


@pytest.mark.parametrize("fail_first", [False, True])
async def test_client_call_sets_the_clock_even_on_immediate_failure(
    monkeypatch, fail_first
):
    async with setup(monkeypatch, gap=0.010) as (pacer, client):
        original = client.request
        clock = pacer.clock
        offset = 0.0
        stamps = []

        def request(*args, **kwargs):
            nonlocal offset
            if not stamps:
                # Model a pause between scheduling and calling the HTTP client.
                offset += 1
            stamps.append(pacer.clock())
            if fail_first and len(stamps) == 1:
                raise OSError("no response")
            return original(*args, **kwargs)

        monkeypatch.setattr(pacer, "clock", lambda: clock() + offset)
        monkeypatch.setattr(client, "request", request)
        session = job(pacer)
        await session.fetch("json", "first")
        if not fail_first:
            await session.fetch("json", "second")
        assert len(stamps) == 2 and stamps[1] - stamps[0] >= 0.010
        assert pacer.retries == int(fail_first)


async def test_queue_wakes_for_freshness_deadline_during_a_delayed_start(monkeypatch):
    async with setup(monkeypatch, gap=120) as (pacer, client):
        waiting, _ = delay_first_transport(monkeypatch, pacer)
        first = asyncio.create_task(job(pacer).fetch("json", "held"))
        await asyncio.wait_for(waiting.wait(), 1)
        # One queued call still has its original 20 s HTTP budget.
        latest = pacer.clock() + 0.030
        expires = job(pacer, deadline=latest + 20)
        await asyncio.wait_for(expires.fetch("json", "expiring"), 1)
        assert [c[2] for c in client.calls] == ["expiring"]
        assert client.calls[0][0] >= latest and pacer.deadline_overrides == 1
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first


async def test_interrupted_launch_keeps_fifo_with_other_waiting_requests(monkeypatch):
    gap = 0.015
    async with setup(monkeypatch, gap=gap) as (pacer, client):
        waiting, release = delay_first_transport(monkeypatch, pacer)
        session = job(pacer)
        first = asyncio.create_task(session.fetch("json", "station1"))
        await asyncio.wait_for(waiting.wait(), 1)
        second = asyncio.create_task(session.fetch("json", "station2"))
        await asyncio.wait_for(job(pacer, urgent=True).fetch("json", "warning"), 1)
        release.set()
        await asyncio.wait_for(asyncio.gather(first, second), 1)
        assert [c[2] for c in client.calls] == ["warning", "station1", "station2"]
        times = [c[0] for c in client.calls]
        assert all(b - a >= gap for a, b in zip(times, times[1:]))
        assert session.count == 2 and pacer.requests == 3


async def test_gap_includes_synchronous_http_context_entry(monkeypatch):
    """ClientSession.request builds a manager, the request starts on entry."""
    async with setup(monkeypatch, gap=0.010) as (pacer, client):
        original = client.request
        clock = pacer.clock
        offset = 0.0
        stamps = []

        class DeferredContext:
            def __init__(self, *args, **kwargs):
                self.context = original(*args, **kwargs)

            async def __aenter__(self):
                nonlocal offset
                # Advance a virtual clock, without sleeping or blocking.
                if not stamps:
                    offset += 1
                stamps.append(pacer.clock())
                return await self.context.__aenter__()

            async def __aexit__(self, *args):
                return await self.context.__aexit__(*args)

        monkeypatch.setattr(pacer, "clock", lambda: clock() + offset)
        monkeypatch.setattr(client, "request", DeferredContext)
        session = job(pacer)
        await asyncio.gather(session.fetch("json", "a"), session.fetch("json", "b"))
        assert len(stamps) == 2 and stamps[1] - stamps[0] >= 0.010
