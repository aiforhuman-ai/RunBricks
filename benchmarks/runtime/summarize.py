"""Validate the complete default benchmark, then generate a standalone report and CSV."""

import csv
import json
from collections import Counter
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
langs = ["python", "rust", "go", "elixir"]


def read(name):
    return [json.loads(x) for x in (OUT / name).read_text().splitlines()]


def validate(meta, rows):
    cfg = meta["config"]
    assert cfg["stress"] and set(cfg["languages"]) == set(langs)
    assert (cfg["registered"], cfg["active"], cfg["runs"], cfg["pools"], cfg["repeats"]) == (
        100000,
        10000,
        1024,
        [1, 4],
        3,
    )
    expected = []
    for rep in range(1, 4):
        for language in langs:
            for stage in [
                "startup",
                "cold",
                "index",
                "dormant",
                "activate",
                "parked",
                "timer",
                "route",
            ]:
                expected.append((language, rep, 0, stage))
            for w in (1, 4):
                for stage in ["idle_pool", "tool", "full"]:
                    expected.append((language, rep, w, stage))
            expected.append((language, rep, 4, "recovery"))
            if rep == 1:
                expected.append((language, rep, 4, "stress"))
        expected.extend([("stock", rep, w, "stock") for w in (1, 4)])
    got = [(r["runtime"], r["trial"], r["workers"], r["stage"]) for r in rows]
    assert Counter(got) == Counter(expected), "Expected exactly one row per stage and trial"
    for r in rows:
        assert r["seconds"] > 0
        if r["stage"] in ("startup", "recovery"):
            continue
        assert abs(r["coord_pss"] + r["pool_pss"] - r["total_pss"]) < 0.001
        assert r["rss"] >= r["total_pss"] > 0 and r["samples"] >= 2
        assert abs(r["coord_cpu"] + r["pool_cpu"] - r["total_cpu"]) < 0.00001
        if "count" in r:
            assert (
                r["count"]
                == {
                    "index": 100000,
                    "activate": 10000,
                    "timer": 10000,
                    "route": 100000,
                    "tool": 10000,
                    "full": 1024,
                    "stress": 10000,
                    "stock": 1024,
                }[r["stage"]]
            )
        if "p95_ms" in r:
            assert 0 <= r["p50_ms"] <= r["p95_ms"] <= r["p99_ms"]
    print(len(rows), "validated stages")


def summary(rows):
    for stage, w in [
        ("cold", 0),
        ("dormant", 0),
        ("parked", 0),
        ("timer", 0),
        ("route", 0),
        ("tool", 1),
        ("tool", 4),
        ("full", 1),
        ("full", 4),
        ("stress", 4),
        ("recovery", 4),
        ("stock", 1),
        ("stock", 4),
    ]:
        for lang in langs if stage != "stock" else ["stock"]:
            sample = [
                r
                for r in rows
                if r["stage"] == stage and r["workers"] == w and r["runtime"] == lang
            ]
            if not sample:
                continue
            d = {"stage": stage, "workers": w, "runtime": lang, "trials": len(sample)}
            for key in (
                "seconds",
                "per_sec",
                "cores",
                "total_cpu",
                "coord_cpu",
                "pool_cpu",
                "total_pss",
                "coord_pss",
                "pool_pss",
                "rss",
                "p50_ms",
                "p95_ms",
                "p99_ms",
                "restart_replay_ms",
                "idle_pss",
                "storage_mib",
            ):
                if key in sample[0]:
                    d[key] = round(median(r[key] for r in sample), 3)
            if "total_pss" in sample[0]:
                selected = sorted(sample, key=lambda r: r["total_pss"])[len(sample) // 2]
                for key in ("coord_pss", "pool_pss"):
                    d[key] = round(selected[key], 3)
            if "per_sec" in sample[0]:
                d["min_rate"] = round(min(r["per_sec"] for r in sample), 2)
                d["max_rate"] = round(max(r["per_sec"] for r in sample), 2)
            if w and "pool_cpu" in sample[0]:
                d["pool_cpu_percent"] = round(
                    100 * median(r["pool_cpu"] / r["total_cpu"] for r in sample), 2
                )
            yield d


def save_csv(name, rows):
    with (OUT / name).open("w", newline="") as f:
        writer = csv.DictWriter(
            f, lineterminator="\n", fieldnames=list(dict.fromkeys(k for r in rows for k in r))
        )
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    meta, *rows = read("trials.jsonl")
    rows += read("stock.jsonl")
    validate(meta, rows)
    save_csv("trials.csv", rows)
    save_csv("summary.csv", list(summary(rows)))
    source = json.dumps(dict(meta=meta, rows=rows), separators=(",", ":")).replace("<", "\\u003c")
    page = (
        (HERE / "template.html")
        .read_text()
        .replace("__DATA__", source)
        .replace("__SCRIPT__", (HERE / "report.js").read_text())
    )
    (OUT / "report.html").write_text(page)
