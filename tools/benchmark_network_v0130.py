"""Count requests for the existing air-model cache with a local synthetic transport."""
import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from custom_components.lueftungsberater.air_model import shared_response  # noqa: E402


async def run(count, scenario):
    hass = SimpleNamespace(data={})
    calls = 0

    async def transport():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0)
        if scenario == "outage":
            raise ValueError("unavailable")
        return SimpleNamespace(status={"co2": "fresh"}), {}

    async def request(index):
        location = SimpleNamespace(latitude=50.7, longitude=7.1 + (index * 0.01 if scenario == "different" else 0))
        keys = ("co2", "ozone") if scenario == "two_sets" and index % 2 else ("co2",)
        return await shared_response(hass, location, keys, transport)

    for _ in range(2):
        results = await asyncio.gather(*(request(i) for i in range(count)), return_exceptions=True)
        assert all(isinstance(item, ValueError) == (scenario == "outage") for item in results)
    assert calls == (count if scenario == "different" else min(count, 2) if scenario == "two_sets" else 1)
    return calls


async def main():
    print(json.dumps({n: {s: await run(n, s) for s in ("same", "two_sets", "different", "outage")}
                      for n in (1, 5, 10, 20)}))


if __name__ == "__main__":
    asyncio.run(main())
