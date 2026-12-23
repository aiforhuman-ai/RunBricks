"""The current CLI without an actor registry or RPC sidecar. A separate reference workload."""

import argparse
import asyncio
import contextlib
import json
import os
import signal
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

from pool import ORDERS, payload
from run import measure, start, stop

from runbricks import SQLite, Workers
from runbricks.demo import build


async def prepare(db, workers, count):
    async with build(SQLite(db)) as app:
        admin = Workers(app)
        async with asyncio.timeout(20):
            while True:
                rows = (await admin.snapshot())["workers"]
                if len(rows) == workers:
                    break
                await asyncio.sleep(0.05)
        for w in rows:
            await admin.set_drain(w["id"], True, expected=0)
        for i in range(count):
            await app.enqueue("tracking", payload(i).decode())
        return [w["id"] for w in rows]


async def release(db, ids):
    async with build(SQLite(db)) as app:
        admin = Workers(app)
        for id in ids:
            await admin.set_drain(id, False, expected=1)


def stock(size, count):
    with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
        root = Path(tmp)
        db = root / "shared.db"
        workers = []
        for _ in range(size):
            p = start(
                [
                    sys.executable,
                    "-m",
                    "runbricks.cli",
                    "--app",
                    "demo",
                    "--db",
                    str(db),
                    "worker",
                    "--tenant",
                    "local",
                    "--slots",
                    str(16 // size),
                ],
                root,
            )
            stack.callback(stop, p)
            workers.append(p)
        ids = asyncio.run(prepare(db, size, count))
        conn = sqlite3.connect(db)
        stack.callback(conn.close)

        def drain_queue():
            asyncio.run(release(db, ids))
            while True:
                assert all(p.poll() is None for p in workers)
                states = dict(
                    conn.execute("""SELECT state,count(*) FROM rb_objects
                  WHERE tenant='local' AND kind='run' GROUP BY state""")
                )
                assert not set(states) - {"completed", "queued", "running"}, states
                if states.get("completed") == count:
                    return
                time.sleep(0.025)

        idle, _ = measure(None, workers, lambda: time.sleep(1))
        stats, _ = measure(None, workers, drain_queue)
        seen = set()
        for (row,) in conn.execute("SELECT body FROM rb_objects WHERE kind='run'"):
            item = json.loads(row)
            index = int(item["input"][:8])
            assert item["input"] == payload(index).decode()
            order, status = ORDERS[index % len(ORDERS)]
            assert item["output"] == f"Order {order} · {status}"
            assert sum(e["name"] == "run.claimed" for e in item["trace"]) == 1
            seen.add(index)
        assert seen == set(range(count))
        return dict(
            stats,
            per_sec=count / stats["seconds"],
            count=count,
            idle_pss=idle["total_pss"],
            idle_cores=idle["cores"],
            storage_mib=sum(p.stat().st_size for p in root.glob("shared.db*")) / 2**20,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--runs", type=int, default=1024)
    args = parser.parse_args()
    assert __debug__ and 1 <= args.runs <= 1024
    os.environ.pop("RUNBRICKS_TENANT", None)
    with args.out.open("x") as f:
        for rep in range(1, args.repeats + 1):
            for size in [1, 4] if rep % 2 else [4, 1]:
                signal.alarm(120)
                row = dict(
                    runtime="stock",
                    trial=rep,
                    workers=size,
                    stage="stock",
                    **stock(size, args.runs),
                )
                signal.alarm(0)
                print(json.dumps(row), flush=True)
                f.write(json.dumps(row) + "\n")
                f.flush()
