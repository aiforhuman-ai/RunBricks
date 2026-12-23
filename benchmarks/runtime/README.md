# RunBricks runtime comparison

Open [results/report.html](results/report.html) in a browser. The standalone report includes the measurements, a pool size selector and CSV export. The [summary](results/summary.csv) contains medians. The [trial data](results/trials.csv) includes each repetition.

## Findings from the included trials

The four-process Python pool used about 99 MiB across all four coordinators in the 1,024-run tests. The coordinator contributed another 29 MiB with Rust, 48 MiB with Go, 79 MiB with Python and 104 MiB with Elixir. The pool accounted for 93–99% of combined CPU time. Rust saved about 49 MiB compared with Python. All four throughput ranges overlap across three repetitions.

The CLI test showed a different scaling limit. On a single shared SQLite file, moving from one to four workers increased peak PSS from 29.5 to 100.9 MiB and median throughput from 148 to 154 runs/s. The direct RPC test also increased the number of independent databases. The difference cannot be attributed to the coordinator language alone.

For the current SDK, prioritize worker pool and store tuning. Consider Rust for coordinator memory pressure and Go for high-volume local routing. This exercise does not compare OTP supervision with native alternatives. The failure test uses a common supervisor.

## What ran

These are four small coordinators built for the experiment. They keep one mailbox for each active agent. The asyncio version uses tasks and queues, Rust uses Tokio tasks and channels, Go uses goroutines and channels, and Elixir uses linked BEAM processes. Elixir is compiled before launch. All four coordinate the same installed Python SDK. Only the separate CLI test runs the existing pull worker command.

The machine was a single Linux x86-64 environment with four CPUs of quota and a 16 GiB memory limit. See the first line of [trials.jsonl](results/trials.jsonl) for measured toolchain versions, limits and parameters. The runs used RunBricks 0.1.0a2. The driver runs one coordinator at a time in a seeded shuffled order. Each coordinator starts fresh for each of three repetitions. The order within a trial is fixed, including one worker before four. The Go runtime, Tokio and BEAM each use four schedulers or executor threads for ordinary work. Python runs one asyncio event loop per process. No vendor credentials, online inference or external services are required to run the workload.

## Reproduce

Use Linux with readable process statistics under /proc, cgroup v2, Python 3.11+, Rust with Cargo, Go and Elixir with Erlang/OTP. The reference versions are CPython 3.12.14, Rust 1.85.1, Go 1.27.5, Elixir 1.18.3 and OTP 27. Use a trusted machine with the normal Python interpreter and assertions enabled. The benchmark opens unauthenticated loopback sockets, creates temporary SQLite databases, and intentionally exits a child process in the recovery test. It does not use your configured application database. The first Cargo build downloads dependencies listed in the lock file.

From the extracted benchmark ZIP, install the included SDK wheel. Alternatively install RunBricks from the source root. Set the working directory to the folder containing run.py. Choose new paths for measurements if you want to preserve previously recorded data. The measurement commands refuse to overwrite existing files.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install dist/runbricks-0.1.0a2-py3-none-any.whl
python run.py --registered 1000 --active 160 --runs 32 --repeats 1 --out smoke.jsonl
python run.py --stress --out repeat.jsonl
python stock.py --out stock-repeat.jsonl
```

For a new report use a fresh copy of the scripts with an empty results directory, run the default commands below in order, then open results/report.html. The report generator validates the expected trial count and configuration. Run benchmark processes serially to avoid introducing contention between tests.

```sh
mkdir -p results
python run.py --stress --out results/trials.jsonl
python stock.py --out results/stock.jsonl
python summarize.py
```

## Workloads

1. **Registry.** The driver creates a 97.66 MiB file with 100,000 unique fixed-size records. Each coordinator builds an in-memory integer ID to file offset map, checks the offset sum, and keeps it. It does not keep all 100,000 payloads in its heap. The first 10,000 become resident, leaving 90,000 dormant.
2. **Activation.** Load 10,000 distinct 1 KiB state blocks and create 10,000 tasks, goroutines or BEAM processes. The driver verifies IDs, offsets and mailbox readiness before measuring parked memory. Each implementation uses its own standard library and allocator. The results reflect these choices.
3. **Simulated wait.** Every agent receives a one-second timer message. The driver waits for all 10,000 replies and verifies the ID sum. This measures timers and scheduling. A live request would additionally need transport, client buffers and provider quota.
4. **Routing.** Ten fan-out and fan-in rounds, each with one message per agent, yield 100,000 request/reply pairs. Each reply references the actor's payload. No off-machine communication occurs in this phase.
5. **Tool calls.** One or four independent Python processes each open a local TCP server. Sixteen persistent request lanes are divided evenly across the processes. A lane requests one actor payload, sends a one-byte opcode and 1 KiB payload, then waits for the verified eight-byte ID before accepting another item. The Python server validates the payload and calls the typed RunBricks order lookup directly for each of 10,000 agents.
6. **Complete runs.** The same actors, payloads, protocol and 16 lanes now call the installed Python SDK's Application.run. Each of 1,024 runs makes two local deterministic model calls, invokes a typed read tool and persists checkpoints and traces to file-backed SQLite. The server checks the output against the expected order ID and status. The 32 warm-up runs per pool are excluded. A single extended batch of 10,000 complete runs follows the four-process case in the first trial of each runtime.
7. **Recovery.** After the four-process phase, one worker exits immediately after committing a simulated lookup and before replying. The common driver detects the closed socket, observes the expected exit code, starts a replacement with the same shard and retries with the same key. It checks for the original run ID and a single recorded claim. Recovery time begins at observed exit. This tests a lost reply and process replacement. It cannot establish safe replay of external mutations or compare native supervision policies.
8. **Stock CLI.** Separate trials use one or four unmodified RunBricks CLI pull workers with 16 total slots and one shared SQLite file. Workers are drained while 1,024 jobs are preloaded. Measurement begins at resume and includes draining the queue and detecting completion at 25 ms polling intervals. The driver checks every result and verifies a single claim per job. The shared store serializes transactions. The test has no resident actor registry and no RPC layer. Idle memory is sampled while drained after preloading.

## Interpreting the numbers

- **Peak PSS** measures the coordinator and Python processes together. Shared pages are proportionally charged, including pages shared with processes outside the measured set. The driver reads Linux smaps_rollup at both boundaries and approximately every 50 ms. Component values come from the same sample as the combined peak. RSS is also included and double-counts shared pages. Short spikes may be missed.
- **CPU seconds** are process CPU clock deltas including threads. Average cores equal combined CPU seconds divided by elapsed seconds. CPU attribution includes Python worker costs such as the SQLite client, validation, model simulation and RPC. The driver is excluded. The measured footprint excludes external database services, filesystem cache outside the processes, load generation, cluster infrastructure and sidecars.
- **Throughput** counts verified completions over elapsed time. RPC phase timings include connecting, collecting responses and transferring measurements to the driver. Per-request percentiles use nearest ranks from admission to the validated reply, excluding queue delay before admission. A round's average throughput is not a latency percentile.
- **Aggregation** uses the median trial by peak PSS for memory and independent medians for other metrics. Throughput ranges show all three trials. Each 10,000-run extended batch is a single observation. Fixed phase ordering and cold files can affect results. One shard per Python process means adding workers also adds SQLite write capacity.
- **Scope.** The results compare these concrete implementations under one synthetic workload. They cannot establish a universal fastest language, safe Kubernetes requests or production model capacity. Agent state size, databases, provider latency, sandboxing and workload mix can all change the result.
