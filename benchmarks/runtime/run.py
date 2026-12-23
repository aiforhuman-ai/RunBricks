"""Build and measure the four local coordinators on Linux. Use an installed RunBricks wheel."""

import argparse
import contextlib
import json
import math
import os
import platform
import random
import signal
import subprocess as sp
import sys
import tempfile
import threading
import time
from pathlib import Path

from pool import payload

import runbricks

SRC = Path(__file__).resolve().parent
clock = time.monotonic
PY = sys.executable


def build(root):
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target")).resolve()
    sp.run(["go", "build", "-trimpath", "-o", root / "go", SRC / "coordinator.go"], check=True)
    sp.run(
        ["cargo", "build", "--release", "--locked", "--target-dir", target],
        cwd=SRC / "rust",
        check=True,
    )
    sp.run(["elixirc", "-o", root / "beam", SRC / "coordinator.ex"], check=True)
    return {
        "python": [PY, SRC / "coordinator.py"],
        "rust": [target / "release/rb-bench"],
        "go": [root / "go"],
        "elixir": ["elixir", "-pa", root / "beam", "-e", "Coordinator.run()"],
    }


def start(cmd, root):
    return sp.Popen(cmd, cwd=root, stdin=sp.PIPE, stdout=sp.PIPE, text=True, bufsize=1)


def stop(p):
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=3)
        except sp.TimeoutExpired:
            p.kill()
            p.wait()
    p.stdin.close()
    p.stdout.close()


def children(pid):
    proc = Path(f"/proc/{pid}/task")
    yield pid
    for task in proc.iterdir():
        try:
            ids = (task / "children").read_text().split()
        except FileNotFoundError:
            continue
        for child in ids:
            yield from children(int(child))


def cpu(ids):
    # Linux MAKE_PROCESS_CPUCLOCK(pid, CPUCLOCK_SCHED), across all threads.
    return sum(time.clock_gettime((~pid << 3) | 2) for pid in ids)


def memory(ids):
    rss = pss = 0
    for pid in ids:
        with open(f"/proc/{pid}/smaps_rollup") as f:
            for line in f:
                if line.startswith("Rss:"):
                    rss += int(line.split()[1])
                elif line.startswith("Pss:"):
                    pss += int(line.split()[1])
                    break
    return rss / 1024, pss / 1024


def measure(coordinator, workers, action):
    coord = list(children(coordinator.pid)) if coordinator else []
    pools = [child for p in workers for child in children(p.pid)]
    done = threading.Event()
    rows = []

    def sample():
        r1, m1 = memory(coord)
        r2, m2 = memory(pools)
        rows.append((r1, m1, r2, m2, m1 + m2, r1 + r2))

    def poll():
        while not done.wait(0.05):
            sample()

    sample()
    monitor = threading.Thread(target=poll)
    monitor.start()
    try:
        c0, p0 = cpu(coord), cpu(pools)
        t0 = clock()
        result = action()
        seconds = clock() - t0
        c, p = cpu(coord) - c0, cpu(pools) - p0
    finally:
        done.set()
        monitor.join()
    sample()
    peak = max(rows, key=lambda r: r[4])
    data = dict(
        seconds=seconds,
        coord_cpu=c,
        pool_cpu=p,
        total_cpu=c + p,
        cores=(p + c) / seconds,
        coord_pss=peak[1],
        pool_pss=peak[3],
        total_pss=peak[4],
        rss=max(r[5] for r in rows),
        final_pss=rows[-1][4],
        samples=len(rows),
    )
    return data, result


def command(proc, cmd):
    proc.stdin.write(cmd + "\n")
    proc.stdin.flush()
    fields = proc.stdout.readline().split()
    if not fields or fields[0] != "ok":
        raise RuntimeError(f"{cmd} failed {fields[:5]}")
    return list(map(int, fields[1:]))


def trial(opts, root, name, program, rep, emit):
    active = opts.active
    start_time = clock()
    with contextlib.ExitStack() as stack:
        proc = start(program, root)
        stack.callback(stop, proc)
        assert proc.stdout.readline().strip() == "ready"
        startup = clock() - start_time
        workers = []
        ports = []

        def record(stage, metrics):
            emit(dict(runtime=name, trial=rep, workers=len(workers), stage=stage, **metrics))

        def snapshot(stage):
            time.sleep(0.15)
            metrics, _ = measure(proc, workers, lambda: time.sleep(0.15))
            record(stage, metrics)

        def stage(label, cmd, count, checksum=None):
            metrics, reply = measure(proc, workers, lambda: command(proc, cmd))
            assert reply[0] == count, (cmd, reply[:3])
            if checksum is not None:
                assert reply[1:] == [checksum], (cmd, reply[:3])
            else:
                times = sorted(reply[1:])
                assert len(times) == count
                for q in (50, 95, 99):
                    metrics[f"p{q}_ms"] = times[math.ceil(q * count / 100) - 1] / 1000
            metrics.update(count=count, per_sec=count / metrics["seconds"])
            record(label, metrics)

        def attach(i):
            shard = root / f"{name}-{rep}-{len(workers)}-{i}"
            shard.mkdir(exist_ok=True)
            p = start([PY, SRC / "pool.py", shard], root)
            stack.callback(stop, p)
            workers[i] = p
            return p

        def rpc(label, mode, count):
            args = " ".join(map(str, ports))
            stage(label, f"{mode} {count} 16 {args}", count)

        def checksum(k):
            return k * (k - 1) // 2

        record("startup", dict(seconds=startup))
        snapshot("cold")
        stage(
            "index", f"index {opts.registered}", opts.registered, 1024 * checksum(opts.registered)
        )
        snapshot("dormant")
        stage("activate", f"spawn {active}", active, 1024 * checksum(active))
        assert command(proc, "ping 1") == [active, checksum(active)]
        snapshot("parked")
        stage("timer", "wait 1000", active, checksum(active))
        stage("route", "ping 10", 10 * active, 10 * checksum(active))
        for size in opts.pools:
            workers[:] = [None] * size
            processes = [attach(i) for i in range(size)]
            ports[:] = [int(p.stdout.readline()) for p in processes]
            snapshot("idle_pool")
            args = " ".join(map(str, ports))
            # Warm every lane, including SQLite files, validation and executor threads.
            assert command(proc, f"F 32 16 {args}")[0] == 32
            rpc("tool", "T", active)
            rpc("full", "F", opts.runs)
            if opts.stress and rep == 1 and size == 4:
                rpc("stress", "F", active)
            if size == 4:
                begin = clock()
                assert command(proc, f"C 1 1 {ports[0]}")[0] == 1
                assert workers[0].wait(timeout=5) == 37
                detected = clock()
                ports[0] = int(attach(0).stdout.readline())
                assert command(proc, f"R 1 1 {ports[0]}")[0] == 1
                record(
                    "recovery",
                    dict(seconds=clock() - begin, restart_replay_ms=(clock() - detected) * 1000),
                )
            for p in workers:
                stop(p)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--registered", type=int, default=100000)
    parser.add_argument("--active", type=int, default=10000)
    parser.add_argument("--runs", type=int, default=1024)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--pools", type=int, nargs="+", default=[1, 4])
    parser.add_argument("--stress", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--languages", nargs="+", default=["python", "rust", "go", "elixir"])
    opts = parser.parse_args()
    assert __debug__ and 16 <= opts.runs <= opts.active <= opts.registered <= 10000000
    assert all(k > 0 and 16 % k == 0 for k in opts.pools)
    os.environ.update(GOMAXPROCS="4", ERL_FLAGS="+S 4:4")

    def timeout(*args):
        raise TimeoutError("trial deadline exceeded")

    signal.signal(signal.SIGALRM, timeout)
    with tempfile.TemporaryDirectory() as path:
        root = Path(path)
        programs = build(root)
        with open(root / "agents.bin", "wb") as f:
            for i in range(opts.registered):
                f.write(payload(i))
        with opts.out.open("x") as f:

            def emit(row):
                f.write(json.dumps(row) + "\n")
                f.flush()
                if "stage" in row:
                    print(
                        row["trial"],
                        row["runtime"],
                        row["workers"],
                        row["stage"],
                        round(row["seconds"], 3),
                        round(row.get("total_pss", 0), 1),
                        flush=True,
                    )

            def ver(*cmd):
                return sp.check_output(cmd, text=True).strip()

            emit(
                dict(
                    config=vars(opts) | {"out": opts.out.name},
                    python=platform.python_version(),
                    runbricks=runbricks.__version__,
                    rust=ver("rustc", "--version"),
                    go=ver("go", "version"),
                    elixir=ver("elixir", "--version"),
                    kernel=platform.release(),
                    cpu_max=Path("/sys/fs/cgroup/cpu.max").read_text().strip(),
                    memory_max=Path("/sys/fs/cgroup/memory.max").read_text().strip(),
                )
            )
            rng = random.Random(29)
            for rep in range(1, opts.repeats + 1):
                order = opts.languages.copy()
                rng.shuffle(order)
                for lang in order:
                    signal.alarm(300)
                    try:
                        trial(opts, root, lang, programs[lang], rep, emit)
                    finally:
                        signal.alarm(0)


if __name__ == "__main__":
    main()
