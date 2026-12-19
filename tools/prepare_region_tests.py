"""Build the optional test fixture outside the component. Never upload this directory."""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import sys
import tempfile

import aiohttp

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from custom_components.lueftungsberater import region_snapshot as data  # noqa: E402


async def download(folder):
    async with aiohttp.ClientSession(trust_env=True, timeout=aiohttp.ClientTimeout(total=240)) as session:
        for source in (data.CURRENT.shapes, data.CURRENT.aliases):
            async with session.get(data.CURRENT.url(source), allow_redirects=False) as response:
                if response.status != 200:
                    raise RuntimeError(f"Unexpected download status {response.status}")
                size = 0
                with (folder / source.name).open("xb") as file:
                    async for piece in response.content.iter_chunked(131072):
                        size += len(piece)
                        if size > source.size:
                            raise ValueError("Oversized source file")
                        file.write(piece)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, help="Local copies of the original pinned downloads")
    parser.add_argument("--directory", type=Path, default=ROOT / ".geotests")
    args = parser.parse_args()
    output = args.directory.resolve()
    output.mkdir(parents=True, exist_ok=True)
    target = output / "regions.sqlite"
    if data.inspect_database(target) != data.CURRENT:
        with tempfile.TemporaryDirectory(dir=output) as temp:
            path = Path(temp)
            if args.sources is None:
                asyncio.run(download(path))
            data.build(path / target.name, args.sources or path, data.CURRENT)
            data.publish(path / target.name, target)
    print("Verified local test fixture", target)
