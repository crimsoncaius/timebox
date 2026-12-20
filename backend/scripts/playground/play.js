const $ = (id) => document.getElementById(id);
const config = await (await fetch("/config")).json();
const runs = [];
const json = (v) => JSON.stringify(v, null, 2);
const time = (ms) =>
  ms == null
    ? "—"
    : ms >= 1000
      ? (ms / 1000).toFixed(2) + " s"
      : ms.toFixed(1) + " ms";
const money = (usd) => (usd == null ? "Unknown" : "$" + usd.toFixed(6));
const rate = (id) => ($(id).value === "" ? null : $(id).valueAsNumber);
const demo = {
  message: "Show my planned and recorded time for this day.",
  screen: { page: "day", date: $("date").value },
  demo: true,
  source: "sample",
  routing: "auto",
};
function add(parent, tag, text, cls = "") {
  const el = document.createElement(tag);
  el.className = cls;
  el.textContent = text;
  parent.append(el);
  return el;
}
function details(parent, title, data) {
  const box = add(parent, "details", "");
  add(box, "summary", title);
  add(box, "pre", json(data));
}
for (const p of config.pages)
  $("page").add(new Option(p.replaceAll("_", " "), p));
for (const p of ["auto", "continue", "internal", ...config.pages])
  $("routing").add(new Option(p, p));
$("model").placeholder = config.model;
$("connection").textContent =
  (config.provider || "No model key") +
  "  ·  " +
  (config.router ? "SubQ enabled" : "SubQ off") +
  "  ·  Local only";
$("note").textContent = config.provider
  ? "Live calls send context to configured providers and may incur charges. Changes stay in a disposable copy."
  : "For live runs, set OPENAI_API_KEY or OPENROUTER_API_KEY in backend/.env and restart. The scripted example runs offline.";
$("source").onchange = () => {
  $("date").value =
    $("source").value === "sample"
      ? demo.screen.date
      : new Date().toLocaleDateString("sv-SE");
};
function read() {
  const fields = JSON.parse($("fields").value);
  if (!fields || Array.isArray(fields) || typeof fields !== "object")
    throw Error("Screen fields must be a JSON object.");
  return {
    message: $("message").value,
    screen: {
      ...fields,
      page: $("page").value,
      date: $("date").value,
      selected_ids: $("ids")
        .value.split(",")
        .map((s) => s.trim())
        .filter(Boolean),
    },
    source: $("source").value,
    history: JSON.parse($("history").value),
    model: $("model").value.trim(),
    input_mode: $("mode").value,
    instructions: $("instructions").value,
    routing: $("routing").value,
    rates: ["input", "cached", "output"].map(rate),
    router_usd: rate("router"),
  };
}
function restore(spec) {
  const { page, date, selected_ids, ...fields } = spec.screen;
  for (const id of ["message", "source", "routing", "model", "instructions"])
    $(id).value = spec[id] ?? "";
  $("page").value = page;
  $("date").value = date;
  $("ids").value = (selected_ids || []).join(", ");
  $("fields").value = json(fields);
  $("history").value = json(spec.history || []);
  $("mode").value = spec.input_mode || "text";
  ["input", "cached", "output"].forEach(
    (id, i) => ($(id).value = spec.rates?.[i] ?? ""),
  );
  $("router").value = spec.router_usd ?? "";
  $("message").focus();
}
function draw(index) {
  const { spec, result: r } = runs[index];
  const panel = add($("traces"), "article", "");
  const head = add(panel, "div", "", "heading");
  add(head, "h2", "Run " + (Number(index) + 1));
  add(
    head,
    "small",
    (spec.demo ? "Scripted · " : spec.source + " · ") + r.status,
    r.status === "completed" ? "" : "failed",
  );
  const actions = add(head, "div", "", "heading");
  actions.style.marginLeft = "auto";
  add(actions, "button", "Edit inputs").onclick = () => restore(spec);
  add(actions, "button", "Replay").onclick = () => execute(spec, index);
  add(panel, "h3", spec.message);
  const models = r.rows.filter((x) => x.kind === "model");
  const billed = r.rows.filter((x) => ["router", "model"].includes(x.kind));
  const cost = (x) => (x.kind === "router" ? x.usd : x.usage?.usd);
  const priced = billed.filter((x) => cost(x) != null);
  const total = priced.reduce((v, x) => v + cost(x), 0);
  const tokens = models.reduce(
    (v, x) => v + (x.usage?.input || 0) + (x.usage?.output || 0),
    0,
  );
  const stats = add(panel, "div", "", "metrics");
  const first = models
    .filter((x) => x.ttft != null)
    .map((x) => x.start + x.ttft);
  for (const [name, value] of [
    ["Elapsed", time(r.duration)],
    ["First model token", time(first.length ? Math.min(...first) : null)],
    ["Decisions", r.rows.filter((x) => x.kind === "router").length],
    ["Chat calls", models.length],
    [
      "Tokens",
      !models.length
        ? 0
        : models.some((x) => x.usage?.input == null)
          ? tokens
            ? tokens + "+"
            : "—"
          : tokens,
    ],
    [
      "Est. cost",
      spec.demo
        ? "Offline"
        : priced.length === billed.length
          ? money(total)
          : priced.length
            ? money(total) + "+"
            : "Unknown",
    ],
  ]) {
    const stat = add(stats, "div", "");
    add(stat, "small", name);
    add(stat, "b", value);
  }
  if (!spec.demo && priced.length < billed.length)
    add(
      panel,
      "p",
      "Missing usage or rates for " +
        (billed.length - priced.length) +
        " calls. Partial figures show known amounts only.",
    );
  const discarded = models.filter((m) => m.discarded);
  if (discarded.length)
    add(
      panel,
      "p",
      "Discarded model calls · " +
        discarded.length +
        " · " +
        (discarded.every((m) => cost(m) != null)
          ? money(discarded.reduce((sum, m) => sum + cost(m), 0))
          : "cost unknown"),
    );
  add(panel, "strong", "Execution timeline");
  add(panel, "small", " · Select a step to inspect it");
  const table = add(panel, "div", "", "timeline");
  const axis = add(table, "div", "", "row axis");
  add(axis, "small", "Step");
  const ticks = add(axis, "div", "");
  add(ticks, "small", "0");
  add(ticks, "small", time(r.duration));
  add(axis, "small", "Duration");
  for (const row of r.rows) {
    const box = add(table, "details", "");
    const line = add(
      box,
      "summary",
      "",
      "row " + row.kind + (row.status !== "ok" ? " failed" : ""),
    );
    const title = add(line, "span", "");
    add(
      title,
      "small",
      [row.details.page, row.kind, row.status === "ok" ? "" : row.status]
        .filter(Boolean)
        .join(" · "),
    );
    add(title, "div", row.name);
    if (row.kind === "router") {
      const { response, accepted } = row.details;
      const questions = Object.keys(row.details.request?.questions ?? {});
      for (const question of questions) {
        const answer = response?.answers?.[question];
        const confidence = row.details.scripted
          ? " · scripted"
          : typeof answer?.confidence === "number"
            ? " · " + (100 * answer.confidence).toFixed(1) + "%"
            : "";
        const outcome =
          row.status === "cancelled" ? "Cancelled" : (accepted?.[question] ?? "Fallback");
        const label = questions.length > 1 ? question + " " : "";
        add(title, "div", label + "→ " + outcome + confidence);
      }
    }
    if (row.kind === "model") {
      const tools = row.details.response?.tool_calls?.map((call) => call.name);
      add(
        title,
        "small",
        row.discarded
          ? "Discarded"
          : tools?.length
            ? "→ " + tools.join(", ")
            : row.status === "ok"
              ? "Response"
              : "",
      );
      if (row.usage?.input != null)
        add(
          title,
          "div",
          row.usage.input + row.usage.output + " tokens · " + money(cost(row)),
        );
    }
    const track = add(line, "div", "", "track");
    const bar = add(track, "i", "");
    bar.style.left = Math.min(99, (100 * row.start) / r.duration) + "%";
    bar.style.width = (100 * (row.end - row.start)) / r.duration + "%";
    add(line, "small", time(row.end - row.start));
    const info = {
      start_ms: row.start,
      end_ms: row.end,
      first_token_ms: row.ttft,
      usage: row.usage,
      estimated_usd: cost(row),
      response: row.details.response,
      ...row.details,
    };
    const { messages, tools, ...summary } = info;
    add(box, "pre", json(summary));
    if (messages) details(box, "Messages · " + messages.length, messages);
    if (tools?.length) details(box, "Available tools · " + tools.length, tools);
  }
  if (r.answer) add(panel, "p", r.answer, "answer");
  if (r.status !== "completed")
    add(panel, "p", json(r.events.at(-1)), "failed");
  details(panel, "Experiment inputs", { ...spec, screen: r.screen });
  details(panel, "Response events · " + r.events.length, r.events);
}
function render() {
  $("traces").replaceChildren();
  if (!runs.length) return;
  draw($("inspect").value);
  if ($("compare").value !== "" && $("inspect").value !== $("compare").value)
    draw($("compare").value);
}
$("inspect").onchange = $("compare").onchange = render;
$("clear").onclick = () => {
  runs.length = 0;
  $("compare").length = 1;
  $("inspect").length = 0;
  $("inspect").disabled = $("compare").disabled = true;
  render();
};
async function execute(spec, baseline = "") {
  $("error").textContent = "";
  const start = performance.now();
  const busy = () =>
    ($("busy").textContent = "Running… " + time(performance.now() - start));
  busy();
  const timer = setInterval(busy, 100);
  document
    .querySelectorAll("button,select")
    .forEach((el) => (el.disabled = true));
  try {
    const response = await fetch("/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(spec),
    });
    const result = await response.json();
    if (!response.ok)
      throw Error(
        typeof result.detail === "string" ? result.detail : json(result.detail),
      );
    const index = runs.push({ spec, result }) - 1;
    const label =
      index +
      1 +
      " · " +
      (spec.demo
        ? "Scripted"
        : (result.rows.find((row) => row.kind === "model")?.name ??
          (result.rows.some((row) => row.kind === "router")
            ? "SubQ"
            : "Local"))) +
      " · " +
      spec.message.slice(0, 42);
    for (const id of ["inspect", "compare"])
      $(id).add(new Option(label, index));
    $("inspect").value = index;
    $("compare").value = baseline;
    render();
  } catch (e) {
    $("error").textContent = e.message;
  } finally {
    clearInterval(timer);
    $("busy").textContent = "";
    document
      .querySelectorAll("button,select")
      .forEach((el) => (el.disabled = false));
    $("inspect").disabled = !runs.length;
    $("compare").disabled = runs.length < 2;
  }
}
$("setup").onsubmit = (e) => {
  e.preventDefault();
  try {
    execute(read(), $("inspect").value);
  } catch (err) {
    $("error").textContent = err.message;
  }
};
$("demo").onclick = () => execute(demo);
const navigationDemo = {
  ...demo,
  message: "Take me to the Habits page",
  demo: "navigation",
};
$("navigation-demo").onclick = () => execute(navigationDemo);
await execute(navigationDemo);
