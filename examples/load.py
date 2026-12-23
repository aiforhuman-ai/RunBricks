"""Reproducible smoke load. This uses local models, no internet and a fresh SQLite database."""

import argparse
import asyncio
import json
import math
import tempfile
import time
from pathlib import Path

from runbricks import LOCAL, SQLite
from runbricks.demo import build


async def main(count, workers):
    timings = []
    tenants = 10
    jobs = iter(range(count))
    with tempfile.TemporaryDirectory() as tmp:
        async with build(SQLite(Path(tmp) / "bench.sqlite")) as app:

            async def client():
                for i in jobs:
                    principal = LOCAL.model_copy(update={"tenant": f"t{i % tenants}"})
                    start = time.perf_counter()
                    r = await app.run(
                        "tracking", "1042", principal=principal, key=f"id-{i // tenants}"
                    )
                    if r.output != "Order 1042 · Shipped":
                        raise AssertionError(r)
                    timings.append((time.perf_counter() - start) * 1000)

            started = time.perf_counter()
            await asyncio.gather(*(client() for _ in range(workers)))
            duration = time.perf_counter() - started
    assert count == len(timings)
    timings.sort()
    print(
        json.dumps(
            {
                "runs": count,
                "clients": workers,
                "tenants": tenants,
                "seconds": round(duration, 3),
                "runs_per_second": round(count / duration, 2),
                **{
                    f"p{p}_ms": round(timings[math.ceil(count * p / 100) - 1], 2)
                    for p in (50, 95, 99)
                },
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--clients", type=int, default=32)
    args = parser.parse_args()
    asyncio.run(main(args.count, args.clients))
