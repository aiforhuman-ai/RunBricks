"use strict";
const $ = (id) => document.getElementById(id);
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const date = (t) =>
  new Date(t * 1000).toLocaleTimeString("en-GB", { hour12: false });
const badge = (s) => '<span class="badge ' + esc(s) + '">' + esc(s) + "</span>";
const titles = {
  Runs: "Run explorer",
  Fleets: "Fleet management",
  Workers: "Workers & queues",
  Evaluations: "Model evaluations",
  Audit: "Audit log",
  Components: "Application plan",
};
const hints = {
  Runs: "Inspect executions, review approvals and follow tool calls.",
  Workers:
    "Monitor this tenant’s pull workers and control how many runs can execute at once.",
  Fleets:
    "Control intake and route new sessions. Existing sessions keep their assigned model.",
  Evaluations:
    "Compare exact matches against three read-only order tracking fixtures.",
  Audit: "Inspect recorded decisions, write receipts and deployment changes.",
  Components:
    "Review registered tools, permission requirements and the resolved release configuration.",
};
let token = "",
  plan,
  tab = "Runs",
  runs = [],
  fleets = [],
  chosen = "",
  filter = "",
  cursor = 0,
  reports = null;
function report(e) {
  $("notices").textContent = e.message;
}
async function api(path, body, method) {
  const headers = { "X-RunBricks-Demo": "1" };
  if (token) headers.Authorization = "Bearer " + token;
  if (body) headers["Content-Type"] = "application/json";
  const res = await fetch("/v1/" + path, {
    headers,
    method: method || (body ? "POST" : "GET"),
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401) {
    if (!$("login").open) $("login").showModal();
    throw new Error("Authentication required");
  }
  const data = await res.json();
  if (!res.ok)
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : "Request failed (" + res.status + ")",
    );
  return data;
}
function option(value, label) {
  return (
    '<option value="' + esc(value) + '">' + esc(label || value) + "</option>"
  );
}
async function init() {
  try {
    plan = await api("plan");
    $("notices").textContent = "";
    $("connection").textContent = plan.demo ? "Local demo" : "Connected";
    $("project").textContent = plan.name + " / v" + plan.version;
    $("foot").textContent = plan.demo
      ? "Simulated orders · ephemeral data"
      : "Plan " + plan.fingerprint.slice(0, 10);
    $("examples").hidden = !plan.demo;
    $("disclosure").textContent = plan.demo
      ? "Demo only. Use fictional data. Refunds are simulated."
      : "Agent inputs and outputs are stored in the configured runtime database.";
    $("agent").innerHTML = plan.agents.map((a) => option(a.name)).join("");
    document.querySelector('[data-tab="Evaluations"]').hidden = !plan.demo;
    document.querySelector('[data-tab="Workers"]').hidden = !plan.workers_read;
    if (plan.demo) $("agent").value = "support";
    if (plan.demo)
      for (const key of ["download", "ref"]) {
        const el = $(key);
        fetch(el.href, { method: "HEAD" })
          .then((r) => {
            el.hidden = !r.ok;
          })
          .catch(() => {});
      }
    await load();
  } catch (e) {
    report(e);
  }
}
$("loginForm").onsubmit = async (e) => {
  e.preventDefault();
  token = $("token").value;
  $("token").value = "";
  $("login").close();
  await init();
};
function metrics() {
  const done = runs.filter((r) => r.status === "completed");
  const median = done.map((r) => r.updated - r.created).sort((a, b) => a - b)[
    Math.floor(done.length / 2)
  ];
  $("metrics").innerHTML = [
    ["Recent runs", runs.length],
    ["Completed", done.length],
    ["Awaiting approval", runs.filter((r) => r.status === "waiting").length],
    [
      "Median completion",
      median === undefined
        ? "—"
        : median >= 1
          ? median.toFixed(1) + " s"
          : (median * 1000).toFixed(1) + " ms",
    ],
  ]
    .map(
      ([k, v]) => '<div class="stat">' + k + "<strong>" + v + "</strong></div>",
    )
    .join("");
}
async function load() {
  const ticket = ++cursor;
  $("headline").textContent = titles[tab];
  $("hint").textContent =
    hints[tab] +
    (tab === "Runs" && plan.demo ? " These runs use simulated orders." : "");
  try {
    if (tab === "Workers") {
      const data = await api("workers");
      if (ticket === cursor) renderWorkers(data);
      return;
    }
    const values = await Promise.all([api("runs"), api("fleets")]);
    if (ticket !== cursor) return;
    [runs, fleets] = values;
    metrics();
    if (tab === "Runs") {
      $("content").innerHTML =
        '<div class="grid"><div class="card"><div class="head"><h2>Executions</h2><div class="filters"><select aria-label="Filter runs" id="filter">' +
        option("", "All statuses") +
        [
          "waiting",
          "completed",
          "failed",
          "review",
          "running",
          "cancelled",
          "queued",
        ]
          .map((s) => option(s))
          .join("") +
        '</select></div></div><div class="scroll" id="list"></div></div><div class="card" id="detail"></div></div>';
      $("filter").value = filter;
      $("filter").onchange = (e) => {
        filter = e.target.value;
        list();
      };
      list();
    } else if (tab === "Fleets") renderFleets();
    else if (tab === "Components")
      $("content").innerHTML =
        '<div class="card panel"><h2>' +
        esc(plan.name) +
        " · " +
        plan.agents.length +
        " agents</h2><pre>" +
        esc(JSON.stringify(plan, null, 2)) +
        "</pre></div>";
    else if (tab === "Audit") {
      const entries = await api("audit");
      if (ticket !== cursor) return;
      $("content").innerHTML =
        entries
          .map(
            (a) =>
              '<div class="card panel"><div class="row"><h3>' +
              esc(a.action) +
              "</h3><time>" +
              date(a.at) +
              "</time></div><p>" +
              esc(a.actor) +
              " · " +
              esc(a.target || a.agent) +
              " · " +
              esc(a.run?.slice(0, 10) || "Revision " + a.revision) +
              "</p></div>",
          )
          .join("") || '<div class="card panel">No decisions recorded.</div>';
    } else renderEval();
  } catch (e) {
    report(e);
  }
}
function list() {
  const items = runs.filter((r) => !filter || filter === r.status);
  if (!items.some((r) => r.id === chosen)) chosen = items[0]?.id;
  $("list").innerHTML =
    items
      .map(
        (r) =>
          '<button class="item" data-run="' +
          r.id +
          '" aria-pressed="' +
          (chosen === r.id) +
          '"><span><b>' +
          esc(r.agent) +
          '</b><small class="mono">' +
          r.id.slice(0, 8) +
          " · " +
          esc(r.model) +
          "</small></span>" +
          badge(r.status) +
          "<time>" +
          date(r.created) +
          "</time></button>",
      )
      .join("") || '<p class="panel">No matching runs.</p>';
  if (!chosen) {
    $("detail").innerHTML =
      '<div class="panel">Choose another filter or start a run.</div>';
    return;
  }
  detail(chosen).catch(report);
}
async function detail(id) {
  const [r, trace] = await Promise.all([
    api("runs/" + id),
    api("runs/" + id + "/trace"),
  ]);
  if (chosen !== id || tab !== "Runs") return;
  const total = Math.max(0.000001, r.updated - r.created);
  const output =
    typeof r.output === "string" ? r.output : JSON.stringify(r.output);
  const traceHTML = trace
    .map((t) => {
      const width = Math.max(0.6, (t.ms || 0) / (total * 10));
      const left = Math.min(
        99,
        Math.max(0, ((t.timestamp - r.created) * 100) / total - width),
      );
      return (
        '<div class="trace"><div class="mono">' +
        esc(t.name) +
        (t.worker ? "<br><small>" + esc(t.worker) + "</small>" : "") +
        (t.tool ? "<br><small>" + esc(t.tool) + "</small>" : "") +
        '</div><div class="track"><i class="' +
        (t.name.includes("approval") ? "wait" : "") +
        '" style="left:' +
        left +
        "%;width:" +
        Math.min(100 - left, width) +
        '%"></i></div><small>+' +
        ((t.timestamp - r.created) * 1000).toFixed(1) +
        " ms</small></div>"
      );
    })
    .join("");
  $("detail").innerHTML =
    '<div class="head"><h2>' +
    esc(r.agent) +
    ' <small class="mono">/ ' +
    id.slice(0, 8) +
    "</small></h2>" +
    badge(r.status) +
    '</div><div class="detail"><div class="meta"><span>Model · ' +
    esc(r.model) +
    "</span><span>Fleet · " +
    esc(r.fleet || "Direct") +
    "</span><span>Steps · " +
    r.step +
    "</span></div>" +
    (r.awaiting
      ? '<div class="callout"><h3>Approval required</h3><p>' +
        esc(r.awaiting.tool) +
        " · " +
        esc(r.awaiting.digest.slice(0, 12)) +
        '</p><div id="review"></div></div>'
      : '<div class="result"><div class="kicker">' +
        (r.error ? "Error" : "Output") +
        "</div><p>" +
        esc(r.error || (r.output === null ? "—" : output)) +
        "</p></div>") +
    '<div class="row"><h3>Execution trace</h3><small>Elapsed time</small></div>' +
    traceHTML +
    "<small>Release <code>" +
    esc(r.release.slice(0, 14)) +
    "</code></small></div>";
  if (r.awaiting) {
    const review = await api("runs/" + id + "/review");
    if (chosen !== id || !$("review")) return;
    $("review").innerHTML =
      "<pre>" +
      esc(JSON.stringify(review.arguments, null, 2)) +
      '</pre><button class="primary" id="approve">Approve</button> <button id="deny">Deny</button>';
    for (const name of ["approve", "deny"])
      $(name).onclick = () =>
        action(async () => {
          await api("runs/" + id + "/decision", {
            digest: r.awaiting.digest,
            approve: name === "approve",
          });
          filter = "";
        });
  }
  if (["queued", "running"].includes(r.status))
    setTimeout(() => {
      if (chosen === id && tab === "Runs") load();
    }, 350);
}
function renderWorkers(data, refresh = false) {
  const ready = data.workers.filter((w) => w.state === "ready").length;
  const oldest = data.oldest_seconds;
  const age =
    oldest < 60
      ? Math.floor(oldest) + " s"
      : oldest < 3600
        ? Math.floor(oldest / 60) + " min"
        : Math.floor(oldest / 3600) + " h";
  $("metrics").innerHTML = [
    ["Ready workers", ready],
    ["Active runs", data.active],
    ["Queued runs", data.queued],
    ["Oldest queued", data.queued ? age : "—"],
  ]
    .map(
      ([key, value]) =>
        `<div class="stat">${key}<strong>${value}</strong></div>`,
    )
    .join("");
  if (!refresh || !$("workerRows")) {
    $("content").innerHTML = `<div class="grid workerGrid">
    <div><div class="card">
      <div class="head"><h2>Worker pool</h2><small id="workersAt"></small></div>
      <div id="workerRows"></div></div>
      <p class="workerHelp">Draining stops new claims for this tenant. Active runs finish normally. A worker can share its slots across tenants.</p></div>
    <div class="stack">
      <div class="card panel"><h2>Tenant concurrency</h2><p id="limitNow"></p><div id="limitControls"></div></div>
      <div class="card panel"><h2>Queue health</h2><div id="workerHealth" class="stack"></div></div>
    </div></div>`;
  }
  $("workersAt").textContent = "Updated " + date(data.timestamp);
  $("limitNow").textContent =
    data.limits.max_running === null
      ? "No tenant cap. Worker slots still apply."
      : "Up to " +
        data.limits.max_running +
        (data.limits.max_running === 1 ? " run" : " runs") +
        " across this tenant’s workers.";
  const controls = $("limitControls");
  if (!data.can_manage) controls.textContent = "Read-only access";
  else if (
    !refresh ||
    !$("maxRunning") ||
    (!$("limitForm").dataset.dirty &&
      controls.dataset.rev !== String(data.limits.revision))
  ) {
    controls.dataset.rev = data.limits.revision;
    controls.innerHTML = `<form id="limitForm"><label>Maximum active runs
    <input type="number" id="maxRunning" min="1" step="1" max="9007199254740991" value="${data.limits.max_running ?? ""}" placeholder="Unlimited"></label>
    <p>Leave blank to remove the cap.</p><button class="primary">Save limit</button></form>`;
    $("maxRunning").oninput = () => ($("limitForm").dataset.dirty = "1");
    $("limitForm").onsubmit = (event) => {
      event.preventDefault();
      const val = $("maxRunning").value;
      action(() =>
        api(
          "workers/limits",
          {
            revision: data.limits.revision,
            max_running: val ? Number(val) : null,
          },
          "PUT",
        ),
      );
    };
  }
  $("workerHealth").innerHTML =
    [
      ["Expired leases", data.expired],
      ["Awaiting approval", data.waiting],
      ["Needs review", data.review],
    ]
      .map(
        ([name, value]) =>
          `<div class="row"><span>${name}</span><strong>${value}</strong></div>`,
      )
      .join("") +
    (plan.queue_only && !ready
      ? '<p class="callout">New runs will wait until a compatible worker is ready.</p>'
      : "");
  const focused = refresh ? document.activeElement.dataset.worker : null;
  $("workerRows").innerHTML =
    data.workers
      .map(
        (w, i) => `
    <div class="workerRow">
    <div class="row"><h3 class="mono">${esc(w.id)}</h3>${badge(w.state)}</div>
    <p>${esc(w.agents.join(" · "))}</p>
    <small>${w.fleets ? esc(w.fleets.join(", ")) : "All fleets and direct runs"} · v${esc(w.version)}</small>
    <div class="meter"><i style="width:${Math.min(100, (w.active * 100) / w.slots)}%"></i></div>
    <div class="row"><span>${w.active} active here · ${w.slots} slots</span>
    ${data.can_manage && !w.retiring && w.state !== "offline" ? `<button data-worker="${esc(w.id)}" data-drain="${i}">${w.drain ? "Resume" : "Drain"}</button>` : ""}</div>
    <small>Last heartbeat · ${date(w.seen)}</small></div>`,
      )
      .join("") ||
    '<p class="panel">No registered workers. Start a worker with <code>runbricks worker</code> using the same application and database.</p>';
  $("workerRows")
    .querySelectorAll("[data-drain]")
    .forEach((btn) => {
      const worker = data.workers[btn.dataset.drain];
      if (focused === worker.id) btn.focus({ preventScroll: true });
      btn.onclick = () =>
        action(() =>
          api("workers/" + encodeURIComponent(worker.id) + "/drain", {
            drain: !worker.drain,
            revision: worker.revision,
          }),
        );
    });
}

function renderFleets() {
  $("content").innerHTML =
    '<div class="grid">' +
    fleets
      .map(
        (f, i) =>
          '<div class="card panel"><div class="row"><h2>' +
          esc(f.name) +
          "</h2>" +
          badge(f.status) +
          "</div><p>" +
          esc(f.agent) +
          " · revision " +
          f.revision +
          '</p><div class="meter"><i style="width:' +
          (100 - f.percent) +
          '%"></i></div><div class="row"><span>' +
          esc(f.model) +
          " · " +
          (100 - f.percent) +
          "%</span><span>" +
          esc(f.candidate || "No candidate") +
          " · " +
          f.percent +
          '%</span></div><label>Candidate traffic (%)<input type="number" value="' +
          f.percent +
          '" min="0" max="100" id="pct' +
          i +
          '" ' +
          (f.candidate ? "" : "disabled") +
          '></label><div class="row"><button class="primary" data-apply="' +
          i +
          '">Apply traffic</button><button data-pause="' +
          i +
          '">' +
          (f.paused ? "Resume" : "Pause") +
          "</button>" +
          (f.revision > 1
            ? '<button data-roll="' + i + '">Roll back</button>'
            : "") +
          "</div></div>",
      )
      .join("") +
    "</div>";
  if (!fleets.length)
    $("content").innerHTML =
      '<div class="card panel">No fleets configured. Create one with the SDK or management API.</div>';
}
function renderEval() {
  $("content").innerHTML =
    '<div class="card panel"><div class="row"><h2>Tracking · exact match</h2><button class="primary" id="eval">Run comparison</button></div><p>The standard response includes the order ID. Brief responses omit it. Compare how a format change affects the same three assertions.</p></div><br><div class="grid">' +
    Object.entries(reports || {})
      .map(
        ([k, r]) =>
          '<div class="card panel"><h2>' +
          esc(k) +
          " · " +
          Math.round(r.pass_rate * 100) +
          "%</h2>" +
          r.rows
            .map(
              (v, i) =>
                '<div class="row"><button data-run="' +
                v.run +
                '">Case ' +
                (i + 1) +
                " ↗</button>" +
                badge(v.passed ? "completed" : "failed") +
                "</div>",
            )
            .join("<br>") +
          "</div>",
      )
      .join("") +
    "</div>";
  $("eval").onclick = () =>
    action(async () => {
      reports = await api("evaluate", {});
    });
}
async function action(fn) {
  $("notices").textContent = "";
  try {
    await fn();
    await load();
  } catch (e) {
    report(e);
  }
}
function go(t) {
  tab = t;
  document
    .querySelectorAll("[data-tab]")
    .forEach((b) =>
      b.dataset.tab === tab
        ? b.setAttribute("aria-current", "page")
        : b.removeAttribute("aria-current"),
    );
  return load();
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  const d = b.dataset;
  if (d.tab && plan) go(d.tab);
  if (d.run) {
    chosen = d.run;
    if (tab === "Runs") {
      list();
      if (innerWidth < 880) $("detail").scrollIntoView({ behavior: "smooth" });
    } else {
      filter = "";
      go("Runs");
    }
  }
  if (d.example) {
    $("agent").value = "support";
    fleetOptions();
    $("prompt").value = d.example;
  }
  if (d.apply !== undefined || d.pause !== undefined || d.roll !== undefined) {
    const i = d.apply ?? d.pause ?? d.roll,
      f = { ...fleets[i] },
      path = "fleets/" + encodeURIComponent(f.name);
    if (d.roll !== undefined)
      return action(() =>
        api(
          path +
            "/rollback?revision=" +
            (f.revision - 1) +
            "&expected=" +
            f.revision,
          {},
        ),
      );
    if (d.pause !== undefined) f.paused = !f.paused;
    else f.percent = Number($("pct" + i).value);
    action(() => api(path, f, "PUT"));
  }
});
function fleetOptions() {
  const choices = fleets.filter(
    (f) => f.agent === $("agent").value && !f.paused,
  );
  $("fleet").innerHTML =
    choices.map((f) => option(f.name)).join("") + option("", "Direct");
}
$("agent").onchange = fleetOptions;
$("newRun").onclick = () => {
  if (!plan) return;
  fleetOptions();
  $("prompt").value = plan.demo ? "Track order 1042" : "";
  $("runBox").showModal();
};
$("close").onclick = () => $("runBox").close();
$("runForm").onsubmit = async (e) => {
  e.preventDefault();
  const body = {
    agent: $("agent").value,
    input: $("prompt").value,
    fleet: $("fleet").value || null,
    key: crypto.randomUUID(),
  };
  $("runBox").close();
  await action(async () => {
    chosen = (await api("runs", body)).id;
    filter = "";
    tab = "Runs";
    document
      .querySelectorAll("[data-tab]")
      .forEach((b) =>
        b.dataset.tab === tab
          ? b.setAttribute("aria-current", "page")
          : b.removeAttribute("aria-current"),
      );
  });
};
setInterval(async () => {
  if (document.hidden || !plan || $("runBox").open || $("login").open) return;
  if (tab === "Workers") {
    const ticket = cursor;
    try {
      const data = await api("workers");
      if (ticket === cursor && tab === "Workers") renderWorkers(data, true);
    } catch (e) {
      report(e);
    }
    return;
  }
  if (tab !== "Runs") return;
  try {
    const data = await api("runs");
    if (tab === "Runs" && JSON.stringify(data) !== JSON.stringify(runs)) {
      runs = data;
      metrics();
      list();
    }
  } catch (e) {
    report(e);
  }
}, 4000);
init();
