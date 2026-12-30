const $ = (q) => document.querySelector(q),
  all = (q) => [...document.querySelectorAll(q)];
const icon = (name, cls = "") => `<i data-lucide="${name}" class="${cls}"></i>`;
const btn = (action, label, title, cls = "") =>
  `<button type="button" class="${cls}" data-action="${action}" title="${title}" aria-label="${title}">${label}</button>`;
const dot = '<i class="dot"></i>';
const pages = {
  Overview: "layout-dashboard",
  Topology: "network",
  Guests: "monitor",
  Storage: "database",
  Network: "share-2",
  Backups: "hard-drive",
  Metrics: "chart-column",
  Logs: "scroll-text",
  Alerts: "bell",
  Settings: "settings",
};
let chosen = 1,
  range = 24,
  zoom = 1,
  page = location.hash.slice(1) || "Overview",
  dark = localStorage.theme === "dark",
  now = Date.now(),
  timer,
  filter = "All";
const times = {
  6: "Last 6 hours",
  24: "Last 24 hours",
  168: "Last 7 days",
  720: "Last 30 days",
};
const fmt = (ms) => new Date(ms).toLocaleString("sv-SE");
function server() {
  return `<svg class="server" viewBox="0 0 180 140" aria-hidden="true">
<defs>${["#a6b4c6 #fafcff", "#e7edf4 #8998aa", "#485469 #162030", "#151d28 #495362"].map((c, i) => `<linearGradient id="s${i}" x2="1" y2=".6"><stop stop-color="${c.split(" ")[0]}"/><stop offset="1" stop-color="${c.split(" ")[1]}"/></linearGradient>`).join("")}</defs>
<path d="M10 47L77 5 169 25 104 72Z" fill="url(#s0)" stroke="#bbc6d3"/>
<path d="M104 72L169 25V86L104 135Z" fill="url(#s1)" stroke="#97a6ba"/>
<g transform="matrix(1 .265 0 1 10 47)"><rect width="94" height="63" rx="3" fill="url(#s2)" stroke="#8895a6" stroke-width="3"/>
${[4, 23, 42].map((y) => `<g transform="translate(4 ${y})"><rect width="86" height="16" rx="2" fill="url(#s3)" stroke="#050d19"/><path stroke="#99aabc" d="M3 3H82"/><path stroke="#030b19" stroke-width="6" stroke-dasharray="2 2" d="M6 10H58"/><rect x="65" y="5" width="12" height="8" fill="#0683ff"/><circle cx="81" cy="9" r="1.5" fill="#71e7ff"/></g>`).join("")}</g>
<path stroke="#485465" stroke-width="3" d="M137 63l24 -18m-24 24l24 -18m-24 24l24 -18m-24 24l24 -18"/>
<g transform="matrix(1 .23 -1 .68 80 15)">${Array.from({ length: 7 }, (_, i) => `<path d="M0 ${i * 4}h44" stroke="#536071" stroke-dasharray="2 2" stroke-width="2"/>`).join("")}</g></svg>`;
}
function table(headers, rows) {
  return (
    "<table><thead><tr>" +
    headers.map((s) => "<th>" + s + "</th>").join("") +
    "</tr></thead><tbody>" +
    rows
      .map(
        (row) =>
          "<tr>" +
          row
            .map((s, i) => '<td data-label="' + headers[i] + '">' + s + "</td>")
            .join("") +
          "</tr>",
      )
      .join("") +
    "</tbody></table>"
  );
}
function themes() {
  return (
    '<div class="tools">' +
    btn("light", icon("sun"), "Light mode", dark ? "" : "on") +
    btn("dark", icon("moon"), "Dark mode", dark ? "on" : "") +
    "</div>"
  );
}
function scale() {
  if (!$(".tree-scene")) return;
  $(".tree-scene").style.zoom = zoom;
  $(".percent").textContent = Math.round(zoom * 100) + "%";
  $('[data-action="out"]').disabled = zoom <= 0.6;
  $('[data-action="in"]').disabled = zoom >= 2;
}
const compact = matchMedia("(max-width: 1110px)");
function drawer(open) {
  $("aside").classList.toggle("open", open);
  $("main").inert = open;
  const toggle = $('[data-action="menu"]');
  toggle?.setAttribute("aria-expanded", String(open));
  if (open) $("nav .selected")?.focus();
  else if (compact.matches) toggle?.focus({ preventScroll: true });
}
compact.addEventListener("change", () => drawer(false));

function go(name) {
  if (page !== name) {
    page = name;
    history.pushState({}, "", "#" + name);
    window.scrollTo(0, 0);
  }
  render();
}
function notice(s) {
  clearTimeout(timer);
  $("#toast").textContent = s;
  $("#toast").style.display = "block";
  timer = setTimeout(() => ($("#toast").style.display = "none"), 2300);
}
let state,
  machines = [],
  events = [],
  host,
  alerts = [],
  request = 0;
const esc = (x) =>
  String(x ?? "—").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const bytes = (n) => (n == null ? "—" : (n / 2 ** 30).toFixed(1) + " GiB");
const pct = (n) => (n == null ? "—" : Number(n.toFixed(2)) + "%");
const status = (g) =>
  '<i class="dot ' +
  (["running", "online"].includes(g.status)
    ? ""
    : g.status === "unknown"
      ? "gray"
      : "off") +
  '"></i>' +
  esc(g.status);
function stateBadge(g) {
  const tone = ["running", "online"].includes(g.status)
    ? "up"
    : ["stopped", "offline"].includes(g.status)
      ? "down"
      : "neutral";
  const label = g.status || "unknown";
  return `<span class="state-badge ${tone}"><i aria-hidden="true"></i>${esc(label[0].toUpperCase() + label.slice(1))}</span>`;
}
const uptime = (g) => pct(g.availability);
const duration = (n) =>
  n == null
    ? "—"
    : Math.floor(n / 86400) +
      "d " +
      Math.floor((n % 86400) / 3600) +
      "h " +
      Math.floor((n % 3600) / 60) +
      "m";
function blocks(g, count) {
  return (
    '<div class="blocks">' +
    Array.from({ length: count }, (_, i) => {
      const b = g.bins.slice((i * 260) / count, ((i + 1) * 260) / count);
      const s = b.includes(0) ? "down" : b.includes(1) ? "up" : "unknown";
      return `<i class="${s}" data-tip="${fmt(now - range * 3600000 * (1 - i / count))} · ${s === "down" ? "Stopped sample" : s === "up" ? "Running observed" : "No data"}"></i>`;
    }).join("") +
    "</div>"
  );
}
function timeline(list) {
  if (!list.length)
    return '<p class="mut">No matching events in this window.</p>';
  return (
    '<div class="events">' +
    list
      .map(
        (e) =>
          `<div class="event"><span style="background:var(--${e.level === "error" ? "red" : e.level === "ok" ? "green" : "blue"})">${icon(e.level === "error" ? "alert-circle" : e.level === "ok" ? "check" : "info")}</span><time>${fmt(e.ts * 1000)} · ${esc(e.id)}</time><b>${esc(e.title)}</b><div class="event-detail">${esc(e.detail)}</div></div>`,
      )
      .join("") +
    "</div>"
  );
}
function bar(title, val, color) {
  return `<div class="line">${title}<b>${pct(val)}</b></div><div class="bar"><div style="width:${Math.min(100, val || 0)}%;background:var(--${color})"></div></div>`;
}
let showState = "all";
function mapView() {
  const allGuests = machines.slice(0, -1);
  const shown = allGuests.filter(
    (g) => showState === "all" || g.status === showState,
  );
  const groups = [];
  for (const type of ["VM", "LXC"]) {
    const group = shown.filter((g) => g.type === type);
    const cols = type === "LXC" && group.length > 8 ? 2 : 1;
    const per = Math.ceil(group.length / cols);
    for (let i = 0; i < group.length; i += per) {
      const title = type === "VM" ? "Virtual machines" : "Containers";
      groups.push({
        type,
        title:
          title +
          (cols > 1
            ? " " + (i + 1) + "–" + Math.min(group.length, i + per)
            : ""),
        rows: group.slice(i, i + per),
      });
    }
  }
  const active = groups.findIndex((group) =>
    group.rows.some((g) => chosen === g.i),
  );
  const tabs = ["all", "running", "stopped"]
    .map((key, i) => {
      const n = allGuests.filter(
        (g) => key === "all" || g.status === key,
      ).length;
      return `<button data-action="show-${key}" aria-pressed="${showState === key}">${i ? '<i class="lamp ' + key + '"></i>' : ""}${["All", "Running", "Stopped"][i]} <b>${n}</b></button>`;
    })
    .join("");
  const branches = groups
    .map(({ type, title, rows }, index) => {
      const selected = index === active;
      const end = rows.findIndex((g) => g.i === chosen);
      return `<div class="branch ${selected ? "lit" : ""}">
    <div class="branch-label">${icon(type === "VM" ? "monitor" : "box")}${title}<small>${rows.length}</small></div>
    ${rows
      .map(
        (
          g,
          j,
        ) => `<div class="twig ${j <= end ? "path" : ""} ${j === end ? "current" : ""}">
    <button class="leaf" data-action="guest${g.i}" title="${esc(g.name)} · ${esc(g.status)} · ${uptime(g)} availability" aria-pressed="${chosen === g.i}">
    <i class="lamp ${esc(g.status)}" role="img" aria-label="${esc(g.status)}"></i><span>${esc(g.name)}</span><small>${esc(g.id)}</small>
    </button></div>`,
      )
      .join("")}</div>`;
    })
    .join("");
  return `<section class="tree">
  <div class="tree-head"><div class="switches">${tabs}</div>
  <div class="tree-zoom">${btn("out", icon("minus"), "Zoom out") + btn("reset", "100%", "Reset zoom", "percent") + btn("in", icon("plus"), "Zoom in")}</div></div>
  <div class="viewport"><div class="tree-scene">
  <button class="root-node" data-action="guest${host.i}" aria-pressed="${chosen === host.i}">${server()}<span><b>${esc(host.name)}</b><span class="status">${status(host)}</span></span></button>
  ${groups.length ? `<div class="branches" style="--count:${groups.length};--arm:${100 / (2 * groups.length)}%;--offset:${((active + 0.5) * 100) / groups.length}%">${active >= 0 ? '<i class="trace"></i>' : ""}${branches}</div>` : '<p class="mut">' + (state.error ? "Host inventory unavailable" : "No matching guests") + "</p>"}
  </div></div>
  <div class="tree-foot">${icon("network")} ${shown.length} of ${allGuests.length} guests <span>Guest IDs on the right</span></div></section>`;
}
function inspector() {
  const g = machines[chosen];
  return `<section class="info"><div class="line"><div class="flex">${icon(g.icon, "titleicon")}<div><h2>${esc(g.name)}</h2><div class="status">${status(g)} <span class="tag">${g.type}</span> ${esc(g.id)}</div></div></div>${btn("logs", "View logs " + icon("arrow-right"), "View logs", "link")}</div>
 <hr><div class="line">Observed running time <b class="big">${uptime(g)}</b></div>${blocks(g, 26)}
 <div class="line"><small>${times[range]}</small><small>${pct(g.coverage)} coverage</small></div>
 <small class="mut">Running state only · Gray means no data</small><hr>
 ${bar("CPU usage", g.status === "stopped" ? null : g.cpu, "orange") + bar("Memory usage", g.status === "stopped" ? null : g.mem, "purple")}${g.mem > 100 ? '<p class="mut">Proxmox reports more memory in use than the configured allocation.</p>' : ""}<hr>
 <h3>Recent events</h3>${timeline(events.filter((e) => g === host || e.id === String(g.id)).slice(0, 3))}<hr>
 <dl><dt>Uptime</dt><dd>${duration(g.uptime)}</dd><dt>CPU cores</dt><dd>${esc(g.cores)}</dd><dt>Memory</dt><dd>${bytes(g.ram)}</dd><dt>Disk</dt><dd>${bytes(g.disk)}</dd></dl></section>`;
}
function chartTarget() {
  return page === "Topology" ? machines[chosen] : host;
}

function chart() {
  const target = chartTarget();
  const guest = target !== host;
  const title = guest ? (target.type === "VM" ? "VM" : "Container") + " performance"
    : page === "Network" ? "Network traffic" : state.error ? "Container performance" : "Host performance";
  const subtitle = guest ? [target.name, target.type + " " + target.id, target.status, times[range]].join(" · ")
    : target.name + " · Recorded samples";
  const net = page === "Network";
  const values = net ? [host.rx, host.tx] : guest && target.status !== "running"
    ? [null, null] : [target.cpu, target.mem];
  const latest = values.map(value => value == null ? "—" :
    net ? Number(value.toFixed(2)) + " Mbps" : pct(value));
  return `<section class="chart"><div class="line"><div><h2>${title}</h2><p class="mut">${esc(subtitle)}</p></div><div class="flex legend"><span class="flex"><i class="dot" style="background:var(--orange)"></i>${net ? "RX" : "CPU"} <b>${latest[0]}</b></span><span class="flex"><i class="dot" style="background:var(--purple)"></i>${net ? "TX" : "RAM"} <b>${latest[1]}</b></span></div></div><div class="plot"></div></section>`;
}
// One keyboard stop per series, with the same readings as the pointer tooltip.
function browseSeries(element, label, count, reading, position) {
  let index = count - 1;
  element.tabIndex = 0;
  element.setAttribute("role", "slider");
  element.setAttribute("aria-label", label);
  element.setAttribute("aria-valuemin", "0");
  element.setAttribute("aria-valuemax", count - 1);
  function select(next, show) {
    index = Math.max(0, Math.min(next, count - 1));
    const text = reading(index);
    element.setAttribute("aria-valuenow", index);
    element.setAttribute("aria-valuetext", text);
    element.style.setProperty("--cursor", position(index) * 100 + "%");
    if (!show) return;
    const tip = $("#tip"), box = element.getBoundingClientRect();
    tip.textContent = text;
    tip.hidden = false;
    tip.style.left = Math.max(4, Math.min(innerWidth - tip.offsetWidth - 4,
      box.left + position(index) * box.width - tip.offsetWidth / 2)) + "px";
    tip.style.top = Math.max(4, box.top - tip.offsetHeight - 6) + "px";
  }
  element.onfocus = () => select(index, true);
  element.onblur = () => { $("#tip").hidden = true; };
  element.onkeydown = (e) => {
    const keys = { Home: 0, End: count - 1, ArrowLeft: index - 1, ArrowRight: index + 1,
      ArrowDown: index - 1, ArrowUp: index + 1 };
    if (!Object.hasOwn(keys, e.key)) return;
    e.preventDefault();
    select(keys[e.key], true);
  };
  select(index, false);
}

// Share the request across resize events. A new selection or sample invalidates it.
let guestSeries;
function graph() {
  for (const row of all(".blocks")) {
    const bins = row.children;
    browseSeries(row, "Observed running time", bins.length,
      i => bins[i].dataset.tip, i => (i + 0.5) / bins.length);
  }
  const p = $(".plot");
  const target = p && state && chartTarget();
  const key = target && target !== host ? target.key : null;
  if (guestSeries && (guestSeries.key !== key || guestSeries.range !== range || guestSeries.ts !== state?.ts)) {
    guestSeries.controller.abort();
    guestSeries = null;
  }
  if (!target) return;
  if (!key) return drawSeries(p, state);
  if (guestSeries?.data) return drawSeries(p, guestSeries.data);
  p.textContent = "Loading guest history…";
  if (guestSeries) return;
  const controller = new AbortController();
  const request = guestSeries = { key, range, ts: state.ts, controller };
  fetch("/api/guests/" + key + "/metrics?hours=" + range, {
    cache: "no-store", signal: AbortSignal.any([controller.signal, AbortSignal.timeout(12000)]),
  }).then(response => {
    if (!response.ok) throw Error("Guest metrics unavailable");
    return response.json();
  }).then(data => {
    if (guestSeries !== request || !state || !$(".plot")) return;
    request.data = data;
    drawSeries($(".plot"), data);
  }).catch(() => {
    if (guestSeries !== request) return;
    guestSeries = null;
    const plot = $(".plot");
    if (plot) plot.textContent = "Guest history unavailable. Refresh to retry.";
  });
}

function drawSeries(p, series) {
  const net = page === "Network",
    hist = series.history.map((r) => [
      r[0],
      ...r.slice(net ? 3 : 1, net ? 5 : 3),
    ]);
  if (!hist.some((r) => r[1] != null || r[2] != null)) {
    p.textContent = chartTarget() === host ? "No samples yet" :
      "No running samples for this guest in the selected time range.";
    return;
  }
  const w = p.clientWidth,
    h = p.clientHeight,
    start = hist[0][0],
    span = Math.max(30, series.ts - start),
    max = net ? Math.max(0.01, ...hist.flatMap((r) => r.slice(1))) * 1.1
      : Math.ceil(Math.max(100, ...hist.flatMap(r => r.slice(1))) / 10) * 10;
  let svg = "",
    labels = "";
  for (let i = 0; i <= 4; i++) {
    svg +=
      '<path d="M0 ' + (h * i) / 4 + "H" + w + '" stroke="var(--border)"/>';
    labels +=
      '<span style="top:' +
      25 * i +
      '%;right:102%;transform:translateY(-50%)">' +
      Number((max * (1 - i / 4)).toPrecision(3)) +
      (net ? "" : "%") +
      "</span>";
  }
  for (let j = 1; j <= 2; j++) {
    let path = "",
      prev = null;
    hist.forEach(([t, ...row]) => {
      const v = row[j - 1];
      if (v == null) {
        prev = null;
        return;
      }
      const x = ((t - start) * w) / span,
        y = h - (v * h) / max;
      path +=
        (prev && t - prev < Math.max(80, (series.bucket_seconds || 30) * 2.5)
          ? "L"
          : "M") +
        x +
        " " +
        y +
        "l.1 0 ";
      prev = t;
    });
    svg +=
      '<path d="' +
      path +
      '" fill="none" stroke-width="2.4" stroke-linecap="round" stroke="var(--' +
      (j === 1 ? "orange" : "purple") +
      ')"/>';
  }
  const steps = w < 500 ? 2 : 4;
  for (let i = 0; i <= steps; i++)
    labels +=
      '<span class="tick" style="top:105%;left:' +
      (100 * i) / steps +
      "%;transform:translateX(" +
      (i === 0 ? 0 : i === steps ? -100 : -50) +
      '%)">' +
      fmt((start + (span * i) / steps) * 1000).slice(
        span > 86400 ? 5 : 11,
        span > 86400 ? 10 : 19,
      ) +
      "</span>";
  p.innerHTML = "<svg>" + svg + "</svg>" + labels;
  const reading = (r) => fmt(r[0] * 1000) + " · " +
    r.slice(1).map((v, i) =>
      (net ? ["RX", "TX"] : ["CPU", "RAM"])[i] + " " +
      (v == null ? "—" : Number(v.toFixed(3)) + (net ? " Mbps" : "%"))
    ).join(" · ");
  browseSeries(p, net ? "Network traffic" : "Resource usage", hist.length,
    i => reading(hist[i]), i => (hist[i][0] - start) / span);
  p.onpointermove = (e) => {
    const t = start + ((e.clientX - p.getBoundingClientRect().left) * span) / w;
    const r = hist.reduce((a, b) =>
      Math.abs(a[0] - t) < Math.abs(b[0] - t) ? a : b,
    );
    if (Math.abs(t - r[0]) > Math.max(45, series.bucket_seconds || 30)) {
      p.dataset.tip = "No measurements";
      return;
    }
    p.dataset.tip = reading(r);
  };
}
function capacityBanner() {
  return (state.capacity || [])
    .map((issue) => {
      const available = state.disks.some((d) => d.name === issue.name);
      const summary = issue.unverified
        ? "Unverified · Last seen " + fmt(issue.last_seen * 1000)
        : (issue.usage == null ? "" : pct(issue.usage) + " used · ") +
          "Since " +
          fmt(issue.since * 1000);
      return `<div class="capacity ${issue.severity}" role="status">
    ${icon("alert-triangle")}<div><b>${issue.severity === "critical" ? "Critical" : "Warning"} · ${esc(issue.name)} · ${esc(issue.reason)}</b>
    <p>${summary}</p></div>
    ${available ? btn("pageStorage", "View storage " + icon("arrow-right"), "View affected storage", "link") : ""}</div>`;
    })
    .join("");
}
function StoragePools({ model }) {
  const issues = new Map(model.snapshot.capacity.map(issue => [issue.name, issue]));
  const pools = [...model.snapshot.disks].sort((a, b) =>
    Number(issues.has(b.name)) - Number(issues.has(a.name)));
  return h("section", [
    h("h2", "Storage pools"),
    ...pools.flatMap(d => {
      const issue = issues.get(d.name);
      const usage = d.total && d.used != null ? 100 * d.used / d.total : null;
      const available = d.available == null ? "Available space unknown" : bytes(d.available) + " available";
      return [
        h("hr"),
        h("div", { class: "line" }, [d.name, h("b", pct(usage))]),
        h("div", { class: "bar" }, [h("div", { style: {
          width: Math.min(100, usage || 0) + "%",
          background: issue ? "var(--red)" : "var(--purple)",
        } })]),
        h("p", { class: "mut" }, bytes(d.used) + " used of " + bytes(d.total) + " · " + available),
        issue && h("div", { class: "storage-action" }, [
          h("b", (issue.severity === "critical" ? "Critical" : "Warning") + " · " + issue.reason),
          h("p", "Check the pool in Proxmox and identify guests writing to it. Verify backups before moving data or expanding capacity. Confirm available space after remediation."),
        ]),
      ];
    }),
    h("hr"),
    h("small", { class: "mut" }, "Warning at 90% used. Critical at 95%, zero available space, or inactive storage."),
  ]);
}

const taskLabels = {
  qmstart: "Start VM", qmstop: "Stop VM", qmshutdown: "Shut down VM",
  qmreboot: "Reboot VM", qmreset: "Reset VM", qmcreate: "Create VM",
  qmigrate: "Migrate VM", vzstart: "Start container", vzstop: "Stop container",
  vzshutdown: "Shut down container", vzreboot: "Reboot container",
  vzcreate: "Create container", vzclone: "Clone container", vzdump: "Backup",
  vncproxy: "Console session", spiceproxy: "SPICE session", termproxy: "Terminal session",
};

function activityRow(e) {
  const [color, symbol] = e.level === "error" ? ["red", "circle-alert"]
    : e.level === "ok" ? ["green", "check"] : ["blue", "info"];
  const observation = e.kind === "observation";
  const details = [];
  if (observation) {
    details.push("Observed " + e.detail, "CPU " + pct(e.cpu), "RAM " + pct(e.mem),
      "Uptime " + duration(e.uptime));
    if (e.previous) details.push("Previous reading " + fmt(e.previous * 1000));
  } else if (e.start) {
    details.push(e.title, "Started " + fmt(e.start * 1000));
    if (e.end) details.push("Finished " + fmt(e.end * 1000), (e.end - e.start) + "s");
  }
  return h("div", { class: "event" }, [
    h("span", { style: { background: "var(--" + color + ")" } }, [glyph(symbol)]),
    h("time", fmt(e.ts * 1000) + " · " + e.id + (observation ? " · Monitor" : "")),
    h("b", Object.hasOwn(taskLabels, e.title) ? taskLabels[e.title] : e.title),
    !observation && h("div", { class: "event-detail" }, e.detail),
    details.length > 0 && h("small", { class: "mut" }, details.join(" · ")),
  ]);
}

const TaskLog = {
  props: ["model"],
  setup(props) {
    const result = shallowRef(null), message = ref(""), query = ref(""), category = ref("all");
    const guest = Vue.computed(() => props.model.page === "Logs" &&
      props.model.snapshot.machines.find(g => g.key === props.model.filter));
    Vue.watch([() => guest.value?.key, () => props.model.range, () => props.model.now],
      async ([key, hours], previous, cleanup) => {
        if (key !== previous[0] || hours !== previous[1]) {
          result.value = null;
          message.value = "";
        }
        if (!key || key === "local" || !/^(qemu|lxc)\/[0-9]+$/.test(key)) return;
        const controller = new AbortController();
        cleanup(() => controller.abort());
        try {
          const r = await fetch('/api/guests/' + key + '/events?hours=' + hours,
            { signal: controller.signal, cache: "no-store" });
          if (!r.ok) throw Error();
          const data = await r.json();
          if (controller.signal.aborted) return;
          result.value = data;
          message.value = "";
        } catch {
          if (!controller.signal.aborted) {
            result.value = null;
            message.value = "Guest history unavailable. Retrying with the next sample.";
          }
        }
      }, { immediate: true });
    return () => {
      const model = props.model, backups = model.page === "Backups", g = guest.value;
      const guests = model.snapshot.machines.filter(m => /^(qemu|lxc)\//.test(m.key));
      const source = g ? result.value?.events || [] : model.snapshot.events.filter(e => !backups || e.backup);
      const term = query.value.trim().toLowerCase();
      const rows = source.filter(e =>
        (category.value === "all" ||
         (category.value === "errors" && e.level === "error") ||
         (category.value === "activity" && e.kind !== "console") ||
         e.kind === category.value) &&
        (!term || [e.id, e.title, taskLabels[e.title], e.detail].join(" ").toLowerCase().includes(term)));
      const loading = g && !result.value;
      return h("section", { class: "task-log" }, [
        h("div", { class: "line" }, [
          h("h2", backups ? "Backup tasks" : g ? g.name + " · " + g.type + " " + g.id : "Proxmox tasks and collector log"),
          !backups && h("select", { id: "filter", "aria-label": "Filter logs", value: model.filter,
            onChange: e => { filter = e.target.value; category.value = "all"; query.value = ""; render(); } }, [
            h("option", { value: "All" }, "All systems"),
            ...guests.map(m => h("option", { value: m.key }, m.name + " · " + m.type + " " + m.id)),
          ]),
        ]),
        h("p", { class: "mut" }, times[model.range] + " · " + (g
          ? "Proxmox tasks and sampled state changes" + (result.value?.limited ? " · Latest 500 events" : "")
          : "Up to 250 recent Proxmox tasks")),
        h("div", { class: "log-controls" }, [
          h("input", { type: "search", placeholder: "Search activity or result", "aria-label": "Search logs",
            value: query.value, onInput: e => { query.value = e.target.value; } }),
          !backups && h("select", { "aria-label": "Activity type", value: category.value,
            onChange: e => { category.value = e.target.value; } }, [
            h("option", { value: "all" }, "All activity"),
            h("option", { value: "activity" }, "Hide console sessions"),
            h("option", { value: "errors" }, "Failures"),
            g && h("option", { value: "observation" }, "Monitor observations"),
            h("option", { value: "console" }, "Console sessions"),
          ]),
          !loading && h("small", { class: "mut" }, rows.length + (rows.length === 1 ? " event" : " events")),
        ]),
        rows.length ? h("div", { class: "events" }, rows.map(activityRow))
          : h("p", { role: "status", class: "mut" }, loading
            ? message.value || "Loading guest history…" : "No matching events in this window."),
      ]);
    };
  },
};

const panels = { Storage: StoragePools, Logs: TaskLog, Backups: TaskLog };

function Content({ model }) {
  const panel = panels[model.page];
  if (!panel) return h("div", { id: "content", innerHTML: model.html });
  const warnings = [model.snapshot.error, ...model.snapshot.warnings].filter(Boolean);
  return h("div", { id: "content" }, [
    ...warnings.map(message => h("p", { class: "warn" }, message)),
    h("div", { class: "stack" }, [h(panel, { model })]),
  ]);
}

function signals() {
  const p = state.inventory_polls || {};
  const net = host.rx != null && host.tx != null;
  const readings = [
    [
      "Inventory latency",
      p.p95 == null ? "—" : Math.round(p.p95) + " ms",
      "p95 · Successful API polls",
    ],
    [
      "Inventory failures",
      p.count ? p.failed + " / " + p.count : "—",
      "Failed / attempted polls",
    ],
    [
      "Network RX / TX",
      net
        ? [host.rx, host.tx].map((n) => Number(n.toFixed(2))).join(" / ")
        : "—",
      "Mbps · Latest network sample",
    ],
    [
      "Node load",
      state.load1 == null ? "—" : state.load1.toFixed(2),
      "1 min average · " + (host.cores ?? "—") + " cores",
    ],
  ];
  return `<section><h2>Infrastructure signals</h2><p class="mut">Proxmox inventory checks · ${times[range].toLowerCase()} · ${p.count || 0} polls</p><div class="signal-grid">${readings.map(([label, val, desc]) => `<div>${label}<strong>${val}</strong><small>${desc}</small></div>`).join("")}</div><p class="mut">Application requests, latency and errors are not instrumented.</p></section>`;
}
function notificationStatus() {
  const delivery = state.notifications;
  if (!delivery?.enabled) return "LINE · Not paired";
  const label = esc(delivery.provider)+" · ";
  if (delivery.problem) return label + esc(delivery.problem);
  if (delivery.pending) return label + delivery.pending + " queued";
  return delivery.sent ? label+"Last accepted "+fmt(delivery.sent*1000) : label+"Paired";
}
function issues() {
  const active = (state.checks || []).map((a) => ({
    ts: a.since,
    id: a.name,
    title: (a.unverified ? "Unverified · " : "") + a.severity,
    detail: a.reason,
    level: a.severity === "critical" ? "error" : "info",
  }));
  const failed = events.filter((e) => e.level === "error");
  return `<section><div class="line"><h2>Active issues (${alerts.length})</h2><small class="mut">${notificationStatus()}</small></div>
 ${capacityBanner()}${active.length ? timeline(active) : !state.capacity?.length ? '<p class="mut">No current storage or collection warnings.</p>' : ""}
 <hr><h2>Alert history</h2><p class="mut">${times[range]} · Up to 100 changes</p>${timeline(state.changes || [])}
 <hr><h2>Task failures</h2><p class="mut">Recent task history · ${times[range].toLowerCase()}</p>${timeline(failed)}</section>`;
}
function secondary() {
  const list = () =>
    "<section><h2>Monitored systems</h2>" +
    table(
      [
        "Name",
        "Type",
        "Status",
        "CPU",
        "RAM",
        "Running · " + (range < 24 * 7 ? range + "h" : range / 24 + "d"),
        "Activity",
      ],
      machines.map((g) => [
        btn(
          "guest" + g.i,
          icon(g.icon) + esc(g.name),
          "Inspect " + esc(g.name),
          "link",
        ),
        g.type,
        stateBadge(g),
        g.status === "stopped" ? "—" : pct(g.cpu),
        g.status === "stopped" ? "—" : pct(g.mem),
        uptime(g),
        btn("logs-" + g.i, "Logs", "View logs for " + esc(g.name), "link"),
      ]),
    ) +
    "</section>";
  if (page === "Guests") return list();
  if (page === "Alerts") return issues();
  if (page === "Network") return chart();
  if (page === "Metrics")
    return (
      signals() +
      chart() +
      list() +
      "<section><h2>Recent events</h2>" +
      timeline(events.slice(0, 6)) +
      "</section>"
    );
  if (page === "Settings")
    return (
      '<section><h2>Appearance</h2><hr><div class="flex">' +
      themes() +
      "</div><hr><h3>" + esc(host.name) + "</h3><p>" +
      esc(state.error || "Read-only API connected") +
      "</p><p>Last sample · " +
      fmt(now) +
      "</p><p>Checks every 30 seconds · History retained for up to 31 days</p>" +
      (state.other_nodes
        ? "<p>This dashboard monitors the selected host only. Other cluster nodes are excluded.</p>"
        : "") +
      "<hr><h3>Notifications</h3><p>"+notificationStatus()+"</p><p>Private pairing on dashboard</p><code>python3 line_notify.py</code></section>"
    );
}
function overview() {
  const metrics = [
    [
      "cpu",
      "CPU usage",
      pct(host.cpu),
      host.cores == null ? "Processor" : host.cores + " cores",
      "Metrics",
    ],
    [
      "memory-stick",
      "Memory",
      pct(host.mem),
      bytes(host.ram) + " total",
      "Metrics",
    ],
    [
      "hard-drive",
      "Disk capacity",
      bytes(host.disk),
      esc(host.name),
      "Storage",
    ],
    ["clock-3", "Uptime", duration(host.uptime), "Since boot", "Topology"],
  ];
  const tiles = metrics
    .map(([i, label, value, sub, route], index) =>
      btn(
        "page" + route,
        '<span class="tint c' +
          index +
          '">' +
          icon(i) +
          "</span><span>" +
          label +
          "<strong>" +
          value +
          "</strong><small>" +
          sub +
          "</small></span>",
        label + " · " + value + " · Open " + route,
        "tile",
      ),
    )
    .join("");
  const shortcuts = ["Topology", "Guests", "Storage", "Logs"]
    .map((n, i) =>
      btn(
        "page" + n,
        '<span class="tint c' +
          i +
          '">' +
          icon(pages[n]) +
          "</span>" +
          n +
          icon("arrow-up-right"),
        "Open " + n,
        "shortcut",
      ),
    )
    .join("");
  return `<div class="home">
 ${[state.error, ...state.warnings]
   .filter(Boolean)
   .map((w) => '<div class="hint">' + icon("info") + esc(w) + "</div>")
   .join("")}
 <div class="tiles">${tiles}</div>
 <section class="availability"><div><b>${esc(host.name)}</b><small class="status">${status(host)}</small></div>
 <div><b>${uptime(host)}</b><small>Observed running time</small></div>
 <div class="history">${blocks(host, 52)}<small>${pct(host.coverage)} sample coverage · Gray means no data</small></div>
 ${btn("guest" + host.i, "Inspect " + icon("arrow-up-right"), "Inspect system", "link")}</section>
 <div class="panels">${chart()}<section class="shortcuts"><h2>Quick access</h2><p class="mut">Explore your infrastructure</p>${shortcuts}</section></div>
 <section class="activity"><div class="line"><h2>Recent activity</h2>${btn("pageLogs", "View logs " + icon("arrow-right"), "View logs", "link")}</div>${timeline(events.slice(0, 4))}</section></div>`;
}

// Runtime-only Vue keeps the dashboard compatible with the strict script policy.
const { createApp, h, shallowRef, ref, nextTick, onMounted, onUnmounted } = Vue;
const view = shallowRef(null);
const problem = ref("Connecting to monitor…");
const connected = ref(false);

function glyph(name) {
  const key = name.replace(/(^|-)([a-z0-9])/g, (_, dash, c) => c.toUpperCase());
  const [tag, attrs, children] = lucide.icons[key];
  return h(tag, { ...attrs, class: "lucide lucide-" + name, "aria-hidden": true },
    children.map(([type, props]) => h(type, props)));
}

function control(action, title, children, cls = "") {
  return h("button", { type: "button", class: cls, "data-action": action,
    title, "aria-label": title }, children);
}

function Navigation({ model }) {
  const groups = { Topology: "Infrastructure", Metrics: "Monitoring" };
  const g = model.host;
  return h("nav", Object.entries(pages).flatMap(([name, symbol]) => [
    groups[name] && h("div", { class: "group" }, groups[name]),
    name === "Settings" && h("div", { class: "sidefoot" }, [
      control("guest" + g.i, "Inspect system", [
        glyph(g.icon), h("span", [g.name, h("small", { class: "status", innerHTML: status(g) })]),
      ], "system"),
    ]),
    control("page" + name, name, [
      glyph(symbol), name,
      name === "Alerts" && model.count > 0 && h("small", model.count.toString()),
    ], model.page === name ? "selected" : ""),
  ]));
}

function Toolbar({ model }) {
  const title = ["Overview", "Topology"].includes(model.page)
    ? "Infrastructure " + model.page.toLowerCase() : model.page;
  return h("header", [
    control("menu", "Open navigation", [glyph("menu")], "mobile"),
    h("div", { class: "headline" }, [
      h("h1", title),
      h("p", [model.source, model.host.name,
        (connected.value ? "Live" : window.EventSource ? "Reconnecting" : "Polling") + " · " + fmt(model.now).slice(11)
      ].join(" · ")),
    ]),
    h("div", { class: "tools" }, [
      control("light", "Light mode", [glyph("sun")], model.dark ? "" : "on"),
      control("dark", "Dark mode", [glyph("moon")], model.dark ? "on" : ""),
    ]),
    h("details", { id: "range" }, [
      h("summary", { "aria-label": "Time range, " + times[model.range] },
        [glyph("calendar-days"), h("span", times[model.range]), glyph("chevron-down")]),
      h("div", { class: "range-options", role: "group", "aria-label": "Time range" },
        Object.entries(times).map(([value, label]) => {
          const selected = Number(value) === model.range;
          return h("button", { "data-hours": value, "aria-pressed": selected },
            [label, selected && glyph("check")]);
        })),
    ]),
    control("refresh", "Reload readings", [glyph("refresh-cw")], "refresh"),
  ]);
}

// Refresh replaces HTML panels. Keep keyboard users on the same control.
function restoreControls(active) {
  $("nav [aria-current]")?.removeAttribute("aria-current");
  $("nav .selected")?.setAttribute("aria-current", "page");
  $('[data-action="menu"]')?.setAttribute("aria-expanded", String(!!$("aside.open")));
  for (const button of all(".tools button"))
    button.setAttribute("aria-pressed", String(button.classList.contains("on")));
  if (active && document.activeElement === document.body)
    $(active)?.focus({ preventScroll: true });
}

function render() {
  if (!state) return;
  if (!Object.hasOwn(pages, page)) page = "Overview";
  const el = document.activeElement;
  const scope = el.closest("aside,header,main")?.localName;
  const active = el.dataset.action && scope ? scope + ' [data-action="' + el.dataset.action + '"]'
    : el.matches("#filter, .plot, .blocks") ? (el.id ? "#filter" : "." + el.className) : null;
  document.title = (alerts.length ? "(" + alerts.length + ") " : "") + page + " · PVE Pulse";
  document.documentElement.classList.toggle("dark", dark);
  const viewport = $(".viewport");
  const x = viewport?.scrollLeft || 0, y = viewport?.scrollTop || 0;
  const banner = (page === "Alerts" ? [] : [state.error, ...state.warnings])
    .filter(Boolean)
    .map((w) => '<p class="warn">' + esc(w) + "</p>")
    .join("");
  const html = panels[page] ? null :
    page === "Overview"
      ? capacityBanner() + overview()
      : banner +
        (page === "Topology"
          ? '<div class="explorer">' +
            mapView() +
            inspector() +
            chart() +
            "</div>"
          : '<div class="stack">' + secondary() + "</div>");
  view.value = { page, host, range, now, dark, snapshot: state, filter, count: alerts.length, html,
    source: state.error ? "Local LXC" : "Proxmox" };
  nextTick(() => {
    lucide.createIcons();
    graph();
    scale();
    restoreControls(active);
    $(".viewport")?.scrollTo(x, y);
  });
}

function unavailable(message) {
  if ($("aside.open")) drawer(false);
  state = null;
  view.value = null;
  problem.value = message;
}

async function load(background = false) {
  const id = ++request;
  try {
    const r = await fetch("/api/state?hours=" + range, { cache: "no-store", signal: AbortSignal.timeout(12000) });
    if (id !== request) return;
    if (r.status === 403) {
      unavailable("Open PVE Pulse directly from your home network.");
      return;
    }
    if (!r.ok) throw Error("State request failed");
    const s = await r.json();
    if (id !== request) return;
    if (!s.ts || Date.now() - s.ts * 1000 > 100000) throw Error("Stale sample");
    if (background && state?.ts === s.ts && view.value?.range === range &&
        JSON.stringify(state.notifications) === JSON.stringify(s.notifications)) return;
    const key = machines[chosen]?.key;
    if (s.source !== state?.source || !s.machines.some(g => g.key === filter)) filter = "All";
    state = s;
    now = s.ts * 1000;
    events = s.events;
    machines = s.machines.map((g, i) => ({
      ...g,
      i,
      icon: g.type === "Host" ? "server" : g.type === "VM" ? "monitor" : "box",
    }));
    host = machines.at(-1);
    alerts = [...(s.capacity || []), ...(s.checks || [])];
    chosen = Math.max(
      0,
      machines.findIndex((g) => g.key === key),
    );
    if (
      showState !== "all" &&
      chosen !== host.i &&
      machines[chosen].status !== showState
    )
      chosen = host.i;
    render();
  } catch (e) {
    if (id !== request) return;
    unavailable("Measurements unavailable. Checking the connection and collector again shortly.");
    console.error(e);
  }
}
document.addEventListener("click", (e) => {
  if (e.target.closest(".skip")) {
    e.preventDefault();
    $("main").focus();
    return;
  }
  const picker = $("#range");
  const option = e.target.closest("[data-hours]");
  if (picker && !picker.contains(e.target)) picker.open = false;
  if (option) {
    picker.open = false;
    range = Number(option.dataset.hours);
    picker.querySelector("summary").focus();
    load().then(() => {
      if (document.activeElement === document.body)
        $("#range summary")?.focus({ preventScroll: true });
    });
    return;
  }
  const a = e.target.closest("button")?.dataset.action;
  if ($("aside").classList.contains("open")) {
    drawer(false);
    if (!e.target.closest("aside")) return;
  }
  if (!a || a === "close") return;
  $("#tip").hidden = true;
  if ($("dialog").open) $("dialog").close();
  if (a === "menu") return drawer(true);
  if (a.startsWith("page")) {
    filter = "All";
    showState = "all";
    zoom = 1;
    go(a.slice(4));
    return;
  }
  if (a.startsWith("show-")) {
    showState = a.slice(5);
    const first = machines.find((g) => g !== host && g.status === showState);
    if (showState !== "all" && machines[chosen]?.status !== showState)
      chosen = (first || host).i;
    zoom = 1;
    render();
    return;
  }
  if (a.startsWith("guest")) {
    const id = Number(a.slice(5)),
      old = $(".viewport"),
      x = old?.scrollLeft,
      y = old?.scrollTop;
    if (page !== "Topology") showState = "all";
    chosen = id;
    go("Topology");
    nextTick(() => {
      $(".viewport")?.scrollTo(x || 0, y || 0);
      if (innerWidth <= 960) $(".info")?.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
    });
    return;
  }
  if (a === "logs" || a.startsWith("logs-")) {
    const target = a === "logs" ? machines[chosen] : machines[Number(a.slice(5))];
    filter = target === host ? "All" : target.key;
    go("Logs");
    return;
  }
  if (a === "light" || a === "dark") {
    localStorage.theme = a;
    dark = a === "dark";
    render();
  }
  if (a === "refresh") load();
  if (["in", "out", "reset"].includes(a)) {
    zoom =
      a === "reset"
        ? 1
        : Math.round((zoom + (a === "in" ? 0.2 : -0.2)) * 10) / 10;
    scale();
    const v = $(".viewport");
    v.scrollLeft = (v.scrollWidth - v.clientWidth) / 2;
    v.scrollTop = (v.scrollHeight - v.clientHeight) / 2;
  }
});
document.addEventListener("pointerout", (e) => {
  if (!e.relatedTarget?.closest?.("[data-tip]")) $("#tip").hidden = true;
});
window.addEventListener("scroll", () => { $("#tip").hidden = true; }, true);
document.addEventListener("pointermove", (e) => {
  const t = $("#tip"),
    s = e.target.closest("[data-tip]")?.dataset.tip;
  t.hidden = !s;
  if (!s) return;
  t.textContent = s;
  t.style.left =
    Math.max(4, Math.min(innerWidth - t.offsetWidth - 5, e.clientX + 12)) +
    "px";
  t.style.top = Math.max(4, e.clientY - t.offsetHeight - 10) + "px";
});
window.onpopstate = () => {
  page = location.hash.slice(1) || "Overview";
  render();
};
window.onresize = graph;
createApp({
  setup() {
    let stream, watchdog;
    onMounted(() => {
      if (window.EventSource) {
        stream = new EventSource("/api/events");
        stream.onopen = () => { connected.value = true; };
        stream.onerror = () => { connected.value = false; };
        stream.onmessage = () => load(true);
      }
      load();
      // Recover from a stalled collector, buffered stream or failed request.
      watchdog = setInterval(() => {
        if (!connected.value || !state || Date.now() - now > 60000) load(true);
      }, 15000);
    });
    onUnmounted(() => {
      stream?.close();
      clearInterval(watchdog);
    });
    return () => {
      const model = view.value;
      return [
        h("aside", [
          control("close", "Close navigation", [glyph("x")], "mobile close-nav"),
          h("div", { class: "brand" }, [glyph("activity"), "PVE Pulse"]),
          model && h(Navigation, { model }),
        ]),
        h("main", { id: "main", tabindex: -1 }, [
          model && h(Toolbar, { model }),
          model
            ? h(Content, { key: model.page, model })
            : h("div", { id: "content", key: "message" }, [
                h("section", { role: "status" }, problem.value),
              ]),
        ]),
      ];
    };
  },
}).mount("#dashboard");
document.addEventListener("focusin", (e) => {
  const picker = $("#range");
  if (picker && !picker.contains(e.target)) picker.open = false;
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    $("#tip").hidden = true;
    if ($("aside.open")) return drawer(false);
  }
  const picker = e.target.closest("#range");
  if (!picker) return;
  if (e.key === "Escape") {
    picker.open = false;
    picker.querySelector("summary").focus();
  } else if (["ArrowDown", "ArrowUp"].includes(e.key)) {
    e.preventDefault();
    const opts = [...picker.querySelectorAll("button")];
    const index = opts.indexOf(e.target);
    picker.open = true;
    const next =
      index < 0
        ? opts.find((o) => o.getAttribute("aria-pressed") === "true")
        : opts[
            (index + (e.key === "ArrowDown" ? 1 : -1) + opts.length) %
              opts.length
          ];
    next.focus();
  }
});
