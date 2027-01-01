"""Time the optional pinned first download and build. No data leaves the temp directory."""
import asyncio
import json
from pathlib import Path
import resource
import sys
import tempfile
import time

sys.path.insert(0, str(Path(sys.argv[1]).resolve() / "tools"))
from prepare_region_tests import data, download  # noqa: E402

with tempfile.TemporaryDirectory() as work:
    folder = Path(work)
    prior = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    start, cpu = time.perf_counter(), time.process_time()
    asyncio.run(download(folder))
    downloaded = time.perf_counter()
    size = sum(p.stat().st_size for p in folder.iterdir())
    initial_peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    target = folder / "regions.sqlite"
    data.build(target, folder, data.CURRENT)
    assert data.inspect_database(target) == data.CURRENT
    print(json.dumps(dict(download_s=downloaded-start, source_bytes=size, transfer_kib=initial_peak-prior,
                          total_s=time.perf_counter()-start, cpu_s=time.process_time()-cpu,
                          peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss-prior,
                          database_bytes=target.stat().st_size)))
