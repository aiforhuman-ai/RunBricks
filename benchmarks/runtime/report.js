"use strict";
const $ = (id) => document.getElementById(id);
const { meta, rows } = JSON.parse($("source").textContent);
const fmt = (x, d = 1) =>
  Number(x).toLocaleString("en-US", {
    minimumFractionDigits: d,
    maximumFractionDigits: d,
  });
const names = { rust: "Rust", go: "Go", python: "Python", elixir: "Elixir" };
const langs = Object.keys(names);
function trials(language, stage, workers = 0) {
  return rows.filter(
    (r) => r.runtime === language && r.stage === stage && r.workers === workers,
  );
}
const median = (values) => {
  const vs = [...values].sort((a, b) => a - b),
    k = Math.floor(vs.length / 2);
  return vs.length % 2 ? vs[k] : (vs[k - 1] + vs[k]) / 2;
};
function results(language, stage, workers = 0) {
  const matching = trials(language, stage, workers).sort(
    (a, b) => a.total_pss - b.total_pss,
  );
  const data = Object.fromEntries(
    Object.keys(matching[0])
      .filter((k) => typeof matching[0][k] === "number")
      .map((k) => [k, median(matching.map((r) => r[k]))]),
  );
  const selected = matching[Math.floor(matching.length / 2)];
  return {
    ...data,
    coord_pss: selected.coord_pss,
    pool_pss: selected.pool_pss,
    total_pss: selected.total_pss,
    share: median(matching.map((r) => r.pool_cpu / r.total_cpu)),
    low: Math.min(...matching.map((r) => r.per_sec)),
    high: Math.max(...matching.map((r) => r.per_sec)),
  };
}
function table(headers, body) {
  return (
    "<table><thead><tr>" +
    headers.map((c) => "<th>" + c + "</th>").join("") +
    "</tr></thead><tbody>" +
    body
      .map(
        (r) => "<tr>" + r.map((c) => "<td>" + c + "</td>").join("") + "</tr>",
      )
      .join("") +
    "</tbody></table>"
  );
}
let count = 4;
function update(pool = count) {
  const phase = $("stage").value;
  count = phase === "stress" ? 4 : pool;
  $("one").disabled = phase === "stress";
  $("one").setAttribute("aria-pressed", String(count === 1));
  $("four").setAttribute("aria-pressed", String(count === 4));
  $("sample").textContent =
    phase === "stress"
      ? "One extended batch · 4 Python processes"
      : "Median of 3 trials · " +
        (count === 4 ? "4 slots per process" : "16 slots in one process");
  $("rate").textContent = phase === "tool" ? "Calls/s" : "Runs/s";
  const unit = phase === "tool" ? " calls/s" : " runs/s";
  const series = langs.map((l) => results(l, phase, count));
  const max =
    Math.ceil(
      Math.max(
        ...rows
          .filter(
            (r) =>
              r.stage === "full" || r.stage === "tool" || r.stage === "stress",
          )
          .map((r) => r.total_pss),
      ) / 25,
    ) * 25;
  const bar = (v) =>
    '<i style="width:' +
    (100 * v) / max +
    '%">' +
    (v / max > 0.12 ? fmt(v) : "") +
    "</i>";
  $("bars").innerHTML = series
    .map(
      (d, i) =>
        '<div class="key"><strong>' +
        names[langs[i]] +
        '</strong><div class="track" title="Coordinator ' +
        fmt(d.coord_pss) +
        " MiB · Pool " +
        fmt(d.pool_pss) +
        ' MiB">' +
        bar(d.coord_pss) +
        bar(d.pool_pss) +
        "</div><strong>" +
        fmt(d.total_pss) +
        "</strong>" +
        '<span data-unit=" CPU">' +
        fmt(d.cores, 2) +
        '</span><span data-unit="' +
        unit +
        '">' +
        fmt(d.per_sec, 0) +
        '</span><span data-unit=" ms">' +
        fmt(d.p95_ms, 1) +
        "</span></div>",
    )
    .join("");
  const shares = series.map((d) => d.share * 100);
  const low = Math.min(...series.map((r) => r.total_pss));
  const lightest = names[langs[series.findIndex((r) => r.total_pss === low)]];
  $("takeaway").textContent =
    "Python execution used " +
    fmt(Math.min(...shares), 1) +
    "–" +
    fmt(Math.max(...shares), 1) +
    "% of combined CPU time across these configurations. " +
    lightest +
    " had the lowest combined memory at " +
    fmt(low) +
    " MiB.";
  $("definition").textContent =
    phase === "tool"
      ? "Each actor sends one validated order lookup to a Python process. This isolates tool execution and the cost of messaging."
      : "Each run includes two deterministic model turns, a typed Python tool, SQLite checkpoints and a verified result. The p95 column measures admitted requests and excludes time waiting for an available slot.";
  $("breakdown").innerHTML = table(
    [
      "Runtime",
      "Coord. MiB",
      "Pool MiB",
      "Sum RSS MiB",
      "Coord. CPU s",
      "Pool CPU s",
      "p99 ms",
      "Throughput range",
    ],
    series.map((d, i) => [
      names[langs[i]],
      fmt(d.coord_pss),
      fmt(d.pool_pss),
      fmt(d.rss),
      fmt(d.coord_cpu, 2),
      fmt(d.pool_cpu, 2),
      fmt(d.p99_ms),
      phase === "stress"
        ? "Single trial"
        : fmt(d.low, 0) + " – " + fmt(d.high, 0),
    ]),
  );
}
$("one").onclick = () => update(1);
$("four").onclick = () => update(4);
$("stage").onchange = () => update();
update();
$("coordinators").innerHTML = table(
  [
    "Runtime",
    "Cold MiB",
    "Indexed MiB",
    "Active MiB",
    "Timer peak MiB",
    "Timer batch",
    "Local pairs/s",
  ],
  langs.map((l) => {
    const d = (s) => results(l, s);
    return [
      names[l],
      fmt(d("cold").total_pss),
      fmt(d("dormant").total_pss),
      fmt(d("parked").total_pss),
      fmt(d("timer").total_pss),
      fmt(d("timer").seconds, 3) + " s",
      fmt(d("route").per_sec, 0),
    ];
  }),
);
$("stock").innerHTML = table(
  [
    "Processes × slots",
    "Idle MiB",
    "Peak MiB",
    "Avg. cores",
    "Runs/s",
    "Elapsed",
    "DB files MiB",
  ],
  [1, 4].map((w) => {
    const d = results("stock", "stock", w);
    return [
      w + " × " + 16 / w,
      fmt(d.idle_pss),
      fmt(d.total_pss),
      fmt(d.cores, 2),
      fmt(d.per_sec, 0),
      fmt(d.seconds, 2) + " s",
      fmt(d.storage_mib),
    ];
  }),
);
function span(vs, d = 1) {
  return fmt(Math.min(...vs), d) + "–" + fmt(Math.max(...vs), d);
}
const speeds = langs.map(
  (l) => results(l, "full", 4).per_sec / results(l, "full", 1).per_sec,
);
const mem = langs.map(
  (l) => results(l, "full", 4).total_pss - results(l, "full", 1).total_pss,
);
$("scaling").textContent =
  "With 16 execution slots, going from one to four Python processes delivered " +
  span(speeds, 2) +
  "× the throughput and added " +
  span(mem) +
  " MiB of peak memory across the four prototypes. Each added process also gets a separate SQLite file.";
const recovery = rows.filter((r) => r.stage === "recovery");
$("recovery").textContent =
  "All " +
  recovery.length +
  " injected process exits recovered the original committed result. Median restart and retry took " +
  fmt(median(recovery.map((r) => r.restart_replay_ms)), 0) +
  " ms. A common test supervisor replaced the process. The test covers a lost reply after a read, with no external writes.";
$("env").textContent =
  "Linux " +
  meta.kernel +
  " · Python " +
  meta.python +
  " · " +
  meta.rust +
  " · " +
  meta.go +
  " · " +
  meta.elixir.split("\n").at(-1) +
  " · " +
  meta.elixir.split(" [")[0] +
  ". Peak PSS is the median trial by combined memory. Other figures are independent medians, including per-trial latency percentiles. RSS counts shared pages in each process.";
if (location.protocol.startsWith("http")) {
  for (const id of ["download", "studio"]) {
    fetch($(id).href, { method: "HEAD" })
      .then((r) => {
        if (r.ok) $(id).hidden = false;
      })
      .catch(() => {});
  }
}
const fields = Array.from(new Set(rows.flatMap((r) => Object.keys(r))));
const csv = [
  fields.join(","),
  ...rows.map((row) => fields.map((f) => row[f] ?? "").join(",")),
].join("\n");
$("csv").href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
