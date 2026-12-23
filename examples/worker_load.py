"""Measure a local queue shared by independent processes. Uses only disposable data."""

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

from runbricks import LOCAL, Limits, Postgres, SQLite, Workers
from runbricks.demo import build


async def measure(args, backend, dsn):
    tenants = ("north", "south")
    processes = []
    async with build(backend) as app:
        app.queue_only = True
        admins = [Workers(app, LOCAL.model_copy(update={"tenant": t})) for t in tenants]
        for admin in admins:
            await admin.configure(Limits(max_running=args.limit))
        try:
            for _ in range(args.workers):
                # Do not put the database connection string on the command line.
                processes.append(
                    await asyncio.create_subprocess_exec(
                        sys.executable,
                        "-m",
                        "runbricks.cli",
                        "--app",
                        "demo",
                        "worker",
                        "--tenant",
                        tenants[0],
                        "--tenant",
                        tenants[1],
                        "--slots",
                        str(args.slots),
                        "--poll",
                        "0.05",
                        env={**os.environ, "RUNBRICKS_DB": dsn},
                    )
                )
            async with asyncio.timeout(30):
                for admin in admins:
                    while len((await admin.snapshot())["workers"]) < args.workers:
                        if any(p.returncode is not None for p in processes):
                            raise RuntimeError("worker startup failed")
                        await asyncio.sleep(0.05)
            peak = {t: 0 for t in tenants}
            async with asyncio.timeout(180):
                started = time.perf_counter()
                pending = []
                for start in range(0, args.count, 16):
                    pending.extend(
                        await asyncio.gather(
                            *(
                                app.submit(
                                    "tracking",
                                    "Track 1042",
                                    principal=admins[i % 2].principal,
                                    key=f"case-{i}",
                                )
                                for i in range(start, min(args.count, start + 16))
                            )
                        )
                    )
                while True:
                    busy = 0
                    for admin in admins:
                        stats = await admin.snapshot()
                        tenant = admin.principal.tenant
                        peak[tenant] = max(peak[tenant], stats["active"])
                        assert stats["active"] <= args.limit and not stats["expired"]
                        busy += stats["active"] + stats["queued"]
                    if not busy:
                        break
                    await asyncio.sleep(0.025)
                elapsed = time.perf_counter() - started
            counts = Counter()
            assert len({h.id for h in pending}) == args.count
            for h in pending:
                result = await h.get()
                assert result.success and result.output == "Order 1042 · Shipped"
                (claim,) = [e for e in await h.trace() if e["name"] == "run.claimed"]
                counts[claim["worker"]] += 1
            print(
                json.dumps(
                    dict(
                        store=type(backend).__name__,
                        completed=len(pending),
                        seconds=round(elapsed, 3),
                        runs_per_second=round(len(pending) / elapsed, 2),
                        per_worker=sorted(counts.values()),
                        sampled_peak=peak,
                        slots=args.slots,
                        limit=args.limit,
                    )
                )
            )
        finally:
            for p in processes:
                if p.returncode is None:
                    p.terminate()
            for p in processes:
                try:
                    await asyncio.wait_for(p.wait(), 10)
                except TimeoutError:
                    p.kill()
                    await p.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=240)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--slots", type=int, default=4)
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument(
        "--postgres", action="store_true", help="Use pgserver and the postgres extra"
    )
    args = parser.parse_args()
    if not (
        2 <= args.count <= 2000
        and 1 <= args.workers <= 16
        and 1 <= args.slots <= 16
        and args.limit >= 1
    ):
        parser.error("use 2–2000 runs, 1–16 workers and slots, and a positive tenant limit")
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        if args.postgres:
            import pgserver

            server = pgserver.get_server(root)
            stack.callback(server.cleanup)
            dsn = server.get_uri()
            backend = Postgres(dsn)
        else:
            dsn = str(root / "queue.db")
            backend = SQLite(dsn)
        asyncio.run(measure(args, backend, dsn))


if __name__ == "__main__":
    main()
