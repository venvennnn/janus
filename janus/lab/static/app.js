const RESULT_COPY = {
  notComputed: "not computed",
  needsModel: "Needs a callable model: upload it, connect the API, or use a reference model.",
  empty: "—",
  rows: "rows",
  columns: "columns",
  guess: "guess, please confirm",
  documented: "from the dataset documentation, please confirm",
  reference: "Janus reference model, not your production model",
  deleted: "Deleted.",
  saved: "Saved. This run is kept past the usual deletion window.",
  noShare: "No share link: this server has no authentication.",
};

const STEPS = ["Upload", "Profile", "Columns", "Target", "Hypotheses", "Run", "Report"];
const ROLES = ["target", "model_score", "model_decision", "actionable", "immutable", "protected", "possible_proxy", "id", "drop"];
const state = { step: 1, upload: null, draft: null, columns: null, meta: null, hypotheses: null, job: null, results: null, choice: "D" };

const stepsEl = document.getElementById("steps");
STEPS.forEach((label, index) => {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  button.disabled = true;
  button.addEventListener("click", () => show(index + 1));
  stepsEl.appendChild(button);
});

function show(step) {
  state.step = step;
  document.querySelectorAll(".panel").forEach((panel) => {
    panel.classList.toggle("on", Number(panel.dataset.step) === step);
  });
  stepsEl.querySelectorAll("button").forEach((button, index) => {
    button.classList.toggle("on", index + 1 === step);
    button.disabled = index + 1 > furthest();
  });
}

function furthest() {
  if (state.results) return 7;
  if (state.job) return 6;
  if (state.hypotheses) return 5;
  if (state.modelReady) return 5;
  if (state.columns) return 4;
  if (state.upload) return 3;
  return 1;
}

async function api(url, options) {
  const response = await fetch(url, options);
  const text = await response.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = { detail: text }; }
  if (!response.ok) {
    const detail = body && (body.detail || body.message);
    throw new Error(typeof detail === "string" ? detail : "Request failed");
  }
  return body;
}

document.getElementById("try-sample").addEventListener("click", () => uploadSample());
document.getElementById("file").addEventListener("change", (event) => {
  const file = event.target.files && event.target.files[0];
  if (file) uploadFile(file);
});
const drop = document.getElementById("drop");
drop.addEventListener("dragover", (event) => event.preventDefault());
drop.addEventListener("drop", (event) => {
  event.preventDefault();
  const file = event.dataTransfer.files && event.dataTransfer.files[0];
  if (file) uploadFile(file);
});

async function uploadSample() {
  const form = new FormData();
  form.set("sample", "german_credit");
  await sendUpload(form);
}

async function uploadFile(file) {
  const form = new FormData();
  form.set("file", file);
  await sendUpload(form);
}

async function sendUpload(form) {
  document.getElementById("upload-error").textContent = "";
  document.getElementById("upload-skeleton").hidden = false;
  try {
    state.upload = await api("/api/lab/uploads", { method: "POST", body: form });
    state.draft = null;
    state.columns = null;
    state.hypotheses = null;
    state.results = null;
    renderProfile();
    show(2);
  } catch (error) {
    document.getElementById("upload-error").textContent = error.message;
  } finally {
    document.getElementById("upload-skeleton").hidden = true;
  }
}

function renderProfile() {
  const upload = state.upload;
  document.getElementById("row-count").textContent = String(upload.n_rows);
  document.getElementById("col-count").textContent = String(upload.n_columns);
  document.getElementById("sample-note").textContent = upload.sample_note || upload.encoding || "";
  const dropped = upload.profile.dropped_pii || [];
  document.getElementById("dropped").textContent = dropped.length
    ? "Dropped by default: " + dropped.map((item) => item.column + " (" + item.reasons.join(", ") + ")").join("; ")
    : "No likely personal columns were flagged.";
  document.getElementById("profile-table").innerHTML = "";
  document.getElementById("profile-table").appendChild(profileTable(upload.profile.columns));
  document.getElementById("preview-caption").textContent = "Preview";
  document.getElementById("preview").innerHTML = "";
  document.getElementById("preview").appendChild(previewTable(upload.preview));
  const errors = upload.errors || [];
  document.getElementById("parse-errors").textContent = errors.length
    ? errors.map((item) => "Line " + item.line + ": " + item.message).join(" ")
    : "";
}

function profileTable(columns) {
  const table = document.createElement("table");
  const head = document.createElement("tr");
  ["Column", "Type", "Missing", "Unique", "Range or top values", ""].forEach((label) => {
    const cell = document.createElement("th");
    cell.textContent = label;
    head.appendChild(cell);
  });
  table.appendChild(head);
  columns.forEach((column) => {
    const row = document.createElement("tr");
    const summary = column.stats && column.stats.min != null
      ? [column.stats.min, column.stats.max].join(" – ")
      : (column.top || []).map((item) => item.value).join(", ");
    [column.name, column.type, percentText(column.missing_rate), String(column.n_unique), summary].forEach((value) => {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.appendChild(cell);
    });
    const sparkCell = document.createElement("td");
    sparkCell.appendChild(spark(column.spark || []));
    row.appendChild(sparkCell);
    table.appendChild(row);
  });
  return table;
}

function percentText(value) {
  if (value == null) return RESULT_COPY.notComputed;
  return String(Math.round(value * 1000) / 10) + "%";
}

function spark(values) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "spark");
  svg.setAttribute("viewBox", "0 0 88 28");
  const max = Math.max(...values, 1);
  const width = values.length ? 88 / values.length : 88;
  values.forEach((value, index) => {
    const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    const height = Math.max(1, (value / max) * 28);
    rect.setAttribute("x", String(index * width));
    rect.setAttribute("y", String(28 - height));
    rect.setAttribute("width", String(Math.max(width - 1, 1)));
    rect.setAttribute("height", String(height));
    rect.setAttribute("fill", "#2DD4BF");
    svg.appendChild(rect);
  });
  return svg;
}

function previewTable(rows) {
  const table = document.createElement("table");
  if (!rows || !rows.length) return table;
  const head = document.createElement("tr");
  Object.keys(rows[0]).forEach((key) => {
    const cell = document.createElement("th");
    cell.textContent = key;
    head.appendChild(cell);
  });
  table.appendChild(head);
  rows.forEach((row) => {
    const line = document.createElement("tr");
    Object.values(row).forEach((value) => {
      const cell = document.createElement("td");
      cell.textContent = value;
      line.appendChild(cell);
    });
    table.appendChild(line);
  });
  return table;
}

document.getElementById("to-schema").addEventListener("click", loadSchema);

async function loadSchema() {
  document.getElementById("schema-skeleton").hidden = false;
  try {
    const body = await api("/api/lab/uploads/" + state.upload.upload_id + "/schema/draft", { method: "POST" });
    state.draft = body.columns.map((column) => ({ ...column }));
    state.schemaMeta = body.meta;
    state.columns = body.columns.map((column) => ({ ...column }));
    renderSchema();
    show(3);
  } catch (error) {
    document.getElementById("parse-errors").textContent = error.message;
  } finally {
    document.getElementById("schema-skeleton").hidden = true;
  }
}

function renderSchema() {
  const wrap = document.getElementById("schema");
  wrap.innerHTML = "";
  const table = document.createElement("table");
  const head = document.createElement("tr");
  ["Column", "Description", "Codes", "Role", "Direction", "Range", "Cost", "Confidence"].forEach((label) => {
    const cell = document.createElement("th");
    cell.textContent = label;
    head.appendChild(cell);
  });
  table.appendChild(head);
  state.columns.forEach((column, index) => {
    const row = document.createElement("tr");
    const name = document.createElement("td");
    name.textContent = column.name;
    row.appendChild(name);
    row.appendChild(field(column, "description", "text", index));
    const codes = document.createElement("td");
    const decoded = Object.entries(column.decoded || {}).map(([key, value]) => key + " → " + value).join("\n");
    const area = document.createElement("textarea");
    area.value = decoded;
    area.addEventListener("change", () => {
      const next = {};
      area.value.split("\n").forEach((line) => {
        const parts = line.split("→");
        if (parts.length >= 2 && parts[0].trim()) next[parts[0].trim()] = parts.slice(1).join("→").trim();
      });
      state.columns[index].decoded = next;
      state.columns[index].source = "user";
    });
    codes.appendChild(area);
    if (column.decoded_note) {
      const pill = document.createElement("span");
      pill.className = "pill";
      pill.textContent = column.guess ? RESULT_COPY.guess : column.decoded_note;
      codes.appendChild(pill);
    }
    row.appendChild(codes);
    row.appendChild(selectField(column, "role", ROLES, index));
    row.appendChild(selectField(column, "direction", ["none", "up", "down", "either"], index));
    const range = document.createElement("td");
    range.appendChild(numField(column, "range_low", index));
    range.appendChild(numField(column, "range_high", index));
    row.appendChild(range);
    row.appendChild(selectField(column, "cost", ["none", "low", "medium", "high"], index));
    const confidence = document.createElement("td");
    const pill = document.createElement("span");
    pill.className = "pill";
    pill.textContent = column.confidence == null ? RESULT_COPY.notComputed : String(column.confidence);
    confidence.appendChild(pill);
    row.appendChild(confidence);
    table.appendChild(row);
  });
  wrap.appendChild(table);
}

function field(column, key, type, index) {
  const cell = document.createElement("td");
  const input = document.createElement("input");
  input.type = type;
  input.value = column[key] || "";
  if (key === "description") input.dataset.col = column.name;
  input.addEventListener("change", () => {
    state.columns[index][key] = input.value;
    state.columns[index].source = "user";
  });
  cell.appendChild(input);
  return cell;
}

function numField(column, key, index) {
  const input = document.createElement("input");
  input.type = "number";
  input.step = "any";
  input.value = column[key] == null ? "" : String(column[key]);
  input.addEventListener("change", () => {
    state.columns[index][key] = input.value === "" ? null : Number(input.value);
    state.columns[index].source = "user";
  });
  return input;
}

function selectField(column, key, options, index) {
  const cell = document.createElement("td");
  const select = document.createElement("select");
  options.forEach((option) => {
    const node = document.createElement("option");
    node.value = option;
    node.textContent = option;
    if (option === column[key]) node.selected = true;
    select.appendChild(node);
  });
  select.addEventListener("change", () => {
    state.columns[index][key] = select.value;
    state.columns[index].source = "user";
  });
  cell.appendChild(select);
  return cell;
}

document.getElementById("bulk-accept").addEventListener("click", () => {
  state.columns = state.columns.map((column) => ({ ...column, guess: false, source: "user" }));
  renderSchema();
});
document.getElementById("reset-draft").addEventListener("click", () => {
  state.columns = state.draft.map((column) => ({ ...column }));
  renderSchema();
});
document.getElementById("confirm-columns").addEventListener("click", async () => {
  try {
    await api("/api/lab/uploads/" + state.upload.upload_id + "/schema", {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ columns: state.columns }),
    });
    state.confirmed = true;
    await fillTarget();
    show(4);
  } catch (error) {
    document.getElementById("model-error").textContent = error.message;
    show(4);
  }
});

async function fillTarget() {
  const select = document.getElementById("target");
  select.innerHTML = "";
  state.columns.forEach((column) => {
    const option = document.createElement("option");
    option.value = column.name;
    option.textContent = column.name;
    if (state.schemaMeta && state.schemaMeta.positive_column === column.name) option.selected = true;
    if (!state.schemaMeta && column.role === "target") option.selected = true;
    select.appendChild(option);
  });
  select.addEventListener("change", loadValues);
  await loadValues();
  renderChoices();
}

async function loadValues() {
  const column = document.getElementById("target").value;
  const body = await api("/api/lab/uploads/" + state.upload.upload_id + "/values/" + encodeURIComponent(column));
  const select = document.getElementById("positive");
  select.innerHTML = "";
  (body.values || []).forEach((value) => {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value;
    if (body.suggested_positive === value) option.selected = true;
    select.appendChild(option);
  });
  document.getElementById("binarise-wrap").hidden = !body.continuous;
  document.getElementById("target-note").textContent = body.suggested_label
    ? body.suggested_label
    : body.continuous
      ? "This column has many values. Set a threshold or pick one positive class."
      : "";
}

function renderChoices() {
  const host = document.getElementById("choices");
  host.innerHTML = "";
  const options = [
    ["A", "My CSV already has my model's scores or decisions."],
    ["B", "Upload an ONNX or skops model. Pickle and joblib are rejected."],
    ["C", "Call my model's HTTPS API. The auth header stays in memory for this run."],
    ["D", RESULT_COPY.reference],
  ];
  options.forEach(([id, text]) => {
    const label = document.createElement("label");
    label.className = "choice" + (state.choice === id ? " on" : "");
    const input = document.createElement("input");
    input.type = "radio";
    input.name = "model-option";
    input.value = id;
    input.checked = state.choice === id;
    input.dataset.testid = "option-" + id.toLowerCase();
    input.addEventListener("change", () => {
      state.choice = id;
      renderChoices();
    });
    const copy = document.createElement("span");
    copy.textContent = id + ". " + text;
    label.appendChild(input);
    label.appendChild(copy);
    host.appendChild(label);
  });
  const extra = document.getElementById("model-extra");
  extra.innerHTML = "";
  if (state.choice === "A") extra.appendChild(optionA());
  if (state.choice === "B") extra.appendChild(optionB());
  if (state.choice === "C") extra.appendChild(optionC());
  if (state.choice === "D") extra.appendChild(optionD());
}

function optionA() {
  const wrap = document.createElement("div");
  const select = document.createElement("select");
  select.id = "score-column";
  state.columns.forEach((column) => {
    const option = document.createElement("option");
    option.value = column.name;
    option.textContent = column.name;
    select.appendChild(option);
  });
  const kind = document.createElement("select");
  kind.id = "value-kind";
  ["score", "decision"].forEach((value) => {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value;
    kind.appendChild(option);
  });
  wrap.append(select, kind);
  return wrap;
}

function optionB() {
  const input = document.createElement("input");
  input.type = "file";
  input.id = "model-file";
  input.accept = ".onnx,.skops";
  return input;
}

function optionC() {
  const wrap = document.createElement("div");
  const url = document.createElement("input");
  url.id = "api-url";
  url.placeholder = "https://model.example/score";
  const path = document.createElement("input");
  path.id = "score-path";
  path.placeholder = "score";
  const header = document.createElement("input");
  header.id = "auth-header";
  header.placeholder = "Authorization: Bearer …";
  wrap.append(url, path, header);
  return wrap;
}

function optionD() {
  const wrap = document.createElement("div");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "ghost";
  button.id = "train";
  button.dataset.testid = "train";
  button.textContent = "Train reference models";
  button.addEventListener("click", train);
  wrap.appendChild(button);
  const list = document.createElement("div");
  list.id = "auc-list";
  wrap.appendChild(list);
  const threshold = document.createElement("input");
  threshold.type = "number";
  threshold.step = "any";
  threshold.id = "threshold";
  threshold.placeholder = "Decision threshold";
  wrap.appendChild(threshold);
  return wrap;
}

async function train() {
  document.getElementById("model-error").textContent = "";
  try {
    const body = await api("/api/lab/uploads/" + state.upload.upload_id + "/model/train", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(targetPayload()),
    });
    state.preview = body.models;
    const list = document.getElementById("auc-list");
    list.innerHTML = "";
    body.models.forEach((model) => {
      const label = document.createElement("label");
      label.className = "choice";
      const input = document.createElement("input");
      input.type = "radio";
      input.name = "reference-model";
      input.value = model.id;
      input.dataset.testid = "choose-" + model.id;
      input.addEventListener("change", () => {
        state.chosen = model.id;
        const threshold = document.getElementById("threshold");
        if (threshold) threshold.value = model.threshold == null ? "" : Number(model.threshold).toFixed(6);
      });
      const text = document.createElement("span");
      text.textContent = model.id + " · " + RESULT_COPY.reference + " · AUC " + model.auc_text;
      label.append(input, text);
      list.appendChild(label);
    });
  } catch (error) {
    document.getElementById("model-error").textContent = error.message;
  }
}

function targetPayload() {
  const continuous = !document.getElementById("binarise-wrap").hidden;
  const payload = {
    target: document.getElementById("target").value,
    positive: document.getElementById("positive").value || null,
    seed: state.meta ? state.meta.default_seed : undefined,
  };
  if (continuous && document.getElementById("binarise").value !== "") {
    payload.binarise = { threshold: Number(document.getElementById("binarise").value), positive_above: true };
    payload.positive = null;
  }
  return payload;
}

document.getElementById("confirm-model").addEventListener("click", confirmModel);

async function confirmModel() {
  document.getElementById("model-error").textContent = "";
  try {
    if (state.choice === "B") {
      const file = document.getElementById("model-file").files[0];
      if (!file) throw new Error("Choose an ONNX or skops file.");
      const form = new FormData();
      form.set("file", file);
      await api("/api/lab/uploads/" + state.upload.upload_id + "/model/file", { method: "POST", body: form });
    }
    if (state.choice === "D" && !state.chosen) throw new Error("Pick a reference model.");
    const thresholdInput = document.getElementById("threshold");
    const thresholdRaw = thresholdInput ? thresholdInput.value : "";
    const payload = {
      ...targetPayload(),
      kind: { A: "column", B: state.modelKind || "onnx", C: "api", D: "reference" }[state.choice],
      chosen: state.chosen,
      threshold: thresholdRaw === "" ? null : Number(thresholdRaw),
    };
    if (state.choice === "A") {
      payload.column = document.getElementById("score-column").value;
      payload.value_kind = document.getElementById("value-kind").value;
      payload.positive_decision = document.getElementById("positive").value;
      payload.kind = "column";
    }
    if (state.choice === "B") {
      const name = (document.getElementById("model-file").files[0].name || "").toLowerCase();
      payload.kind = name.endsWith(".skops") ? "skops" : "onnx";
    }
    if (state.choice === "C") {
      payload.url = document.getElementById("api-url").value;
      payload.score_path = document.getElementById("score-path").value || "score";
      payload.auth_header = document.getElementById("auth-header").value || null;
    }
    await api("/api/lab/uploads/" + state.upload.upload_id + "/model", {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(payload),
    });
    state.modelReady = true;
    await loadHypotheses();
  } catch (error) {
    document.getElementById("model-error").textContent = error.message;
  }
}

async function loadHypotheses() {
  show(5);
  document.getElementById("hypothesis-skeleton").hidden = false;
  try {
    const body = await api("/api/lab/uploads/" + state.upload.upload_id + "/hypotheses", { method: "POST" });
    state.hypotheses = body.hypotheses;
    renderHypotheses();
  } catch (error) {
    document.getElementById("model-error").textContent = error.message;
  } finally {
    document.getElementById("hypothesis-skeleton").hidden = true;
  }
}

function renderHypotheses() {
  const host = document.getElementById("hypotheses");
  host.innerHTML = "";
  state.hypotheses.forEach((item, index) => {
    const card = document.createElement("article");
    card.className = "hypo";
    const toggle = document.createElement("input");
    toggle.type = "checkbox";
    toggle.checked = item.enabled !== false;
    toggle.disabled = String(item.id || "").startsWith("base_");
    toggle.addEventListener("change", () => { state.hypotheses[index].enabled = toggle.checked; });
    const title = document.createElement("input");
    title.type = "text";
    title.value = item.statement || "";
    title.addEventListener("change", () => { state.hypotheses[index].statement = title.value; });
    const why = document.createElement("p");
    why.className = "muted";
    why.textContent = (item.family || "") + " · " + (item.why || "");
    card.append(toggle, title, why);
    host.appendChild(card);
  });
}

document.getElementById("add-hyp").addEventListener("click", () => {
  state.hypotheses.push({
    id: "user_" + String(state.hypotheses.length + 1),
    statement: "A column the user names changes the decision.",
    family: "data_checks",
    columns: [],
    why: "Added by the user.",
    test: "data_checks",
    parameters: { claim: "data" },
    enabled: true,
    source: "user",
  });
  renderHypotheses();
});

document.getElementById("run").addEventListener("click", startRun);

async function startRun() {
  await api("/api/lab/uploads/" + state.upload.upload_id + "/hypotheses", {
    method: "PUT",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ hypotheses: state.hypotheses }),
  });
  const body = await api("/api/lab/runs", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ upload_id: state.upload.upload_id, seed: state.meta.default_seed }),
  });
  state.job = body.job_id;
  show(6);
  poll();
}

async function poll() {
  const body = await api("/api/lab/runs/" + state.job);
  const host = document.getElementById("progress");
  host.innerHTML = "";
  Object.entries(body.families || {}).forEach(([name, status]) => {
    const row = document.createElement("p");
    row.textContent = name + " · " + status;
    host.appendChild(row);
  });
  document.getElementById("eta").textContent = body.eta_seconds == null ? "" : "About " + body.eta_seconds + " seconds left";
  if (body.status === "done") {
    state.results = body.results;
    renderReport();
    show(7);
    return;
  }
  if (body.status === "error" || body.status === "cancelled") {
    document.getElementById("eta").textContent = body.error || body.status;
    return;
  }
  setTimeout(poll, 800);
}

document.getElementById("cancel").addEventListener("click", () => {
  if (state.job) api("/api/lab/runs/" + state.job + "/cancel", { method: "POST" });
});

function renderReport() {
  const results = state.results;
  const cards = document.getElementById("verdicts");
  cards.innerHTML = "";
  (results.verdicts || []).forEach((card) => {
    const node = document.createElement("article");
    node.className = "card";
    const badge = document.createElement("span");
    badge.className = "badge " + (card.badge || "not_computed");
    badge.textContent = card.badge || RESULT_COPY.notComputed;
    const value = document.createElement("b");
    value.textContent = card.display || RESULT_COPY.notComputed;
    const meaning = document.createElement("p");
    meaning.textContent = card.meaning || "";
    const ci = document.createElement("p");
    ci.className = "muted";
    ci.dataset.testid = "ci";
    ci.textContent = (card.ci_text || RESULT_COPY.notComputed) + " · " + (card.threshold_text || "");
    if (card.reason && card.badge === "not_computed") {
      const reason = document.createElement("p");
      reason.textContent = card.reason;
      node.append(badge, value, meaning, ci, reason);
    } else {
      node.append(badge, value, meaning, ci);
    }
    cards.appendChild(node);
  });
  const sections = document.getElementById("sections");
  sections.innerHTML = "";
  Object.entries(results.sections || {}).forEach(([name, text]) => {
    const block = document.createElement("section");
    const title = document.createElement("h2");
    title.textContent = name;
    const copy = document.createElement("p");
    copy.textContent = text;
    block.append(title, copy);
    const family = (results.families || {})[name];
    if (family) {
      const chart = familyChart(name, family);
      if (chart) block.appendChild(chart);
      if (family.examples) block.appendChild(exampleList(family.examples));
      if (family.columns) {
        family.columns.forEach((column) => {
          if (column.examples) block.appendChild(exampleList(column.examples));
        });
      }
    }
    sections.appendChild(block);
  });
  const table = document.createElement("table");
  (results.hypotheses || []).forEach((item) => {
    const row = document.createElement("tr");
    [item.id, item.verdict, item.statistic_text, item.ci_text, item.statement_result].forEach((value) => {
      const cell = document.createElement("td");
      cell.textContent = value == null ? RESULT_COPY.notComputed : String(value);
      row.appendChild(cell);
    });
    table.appendChild(row);
  });
  const hyp = document.getElementById("hyp-table");
  hyp.innerHTML = "";
  hyp.appendChild(table);
  const limits = document.getElementById("limits");
  limits.innerHTML = "";
  (results.limitations || []).forEach((item) => {
    const line = document.createElement("li");
    line.textContent = item.message;
    limits.appendChild(line);
  });
  const id = results.run_id;
  document.getElementById("dl-html").href = "/api/lab/runs/" + id + "/report.html";
  document.getElementById("dl-pdf").href = "/api/lab/runs/" + id + "/report.pdf";
  document.getElementById("dl-json").href = "/api/lab/runs/" + id + "/results.json";
  document.getElementById("dl-repro").href = "/api/lab/runs/" + id + "/repro.zip";
}

function familyChart(name, family) {
  const rows = [];
  if (name === "gameability" && typeof family.flip_rate === "number") {
    rows.push(["flip rate", family.flip_rate, family.flip_rate_text]);
  }
  (family.columns || []).forEach((column) => {
    if (typeof column.change_rate === "number") {
      rows.push([column.column, column.change_rate, column.change_rate_text]);
    }
    (column.groups || []).forEach((group) => {
      if (group.ranked === false || typeof group.approval_rate !== "number") return;
      rows.push([column.column + " · " + group.group, group.approval_rate, group.approval_rate_text]);
    });
    if (typeof column.auc === "number") {
      rows.push([column.column, column.auc, column.auc_text]);
    }
  });
  if (!rows.length) return null;
  const wrap = document.createElement("div");
  wrap.className = "chart";
  rows.slice(0, 12).forEach(([label, rate, text]) => {
    const row = document.createElement("div");
    row.className = "bar-row";
    const name = document.createElement("span");
    name.textContent = label;
    const track = document.createElement("span");
    track.className = "bar";
    const fill = document.createElement("i");
    const clamped = Math.max(0, Math.min(1, rate));
    fill.style.transform = "scaleX(" + clamped + ")";
    track.appendChild(fill);
    const value = document.createElement("span");
    value.textContent = text || "";
    row.append(name, track, value);
    wrap.appendChild(row);
  });
  return wrap;
}

function exampleList(examples) {
  const wrap = document.createElement("div");
  wrap.className = "examples";
  examples.slice(0, 3).forEach((example) => {
    const row = document.createElement("div");
    row.className = "example";
    row.textContent = exampleLine(example);
    wrap.appendChild(row);
  });
  return wrap;
}

function exampleLine(example) {
  const before = example.before;
  const after = example.after;
  if (before && typeof before === "object" && !Array.isArray(before)) {
    const keys = Object.keys(before);
    if (!keys.length) return RESULT_COPY.notComputed;
    return keys.map((key) => key + " " + before[key] + " → " + (after && after[key] != null ? after[key] : "")).join(" · ");
  }
  if (before == null) return RESULT_COPY.notComputed;
  return String(before) + " → " + (after == null ? "" : String(after));
}

document.getElementById("save-run").addEventListener("click", async () => {
  await api("/api/lab/uploads/" + state.upload.upload_id + "/save", { method: "POST" });
  document.getElementById("eta").textContent = RESULT_COPY.saved;
});

document.querySelectorAll("[data-delete]").forEach((button) => {
  button.addEventListener("click", async () => {
    if (!state.upload) return;
    await api("/api/lab/uploads/" + state.upload.upload_id, { method: "DELETE" });
    state.upload = null;
    state.results = null;
    show(1);
    document.getElementById("upload-error").textContent = RESULT_COPY.deleted;
  });
});

api("/api/lab/meta").then((meta) => {
  state.meta = meta;
  document.getElementById("meta-line").textContent = meta.engine_version + " · " + meta.llm;
}).catch(() => {
  document.getElementById("meta-line").textContent = RESULT_COPY.notComputed;
});

show(1);
