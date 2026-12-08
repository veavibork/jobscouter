"use strict";

const JOB_NAMES = { run: "Getting jobs", review: "Reviewing jobs" };
const AI_LABELS = ["good fit", "maybe", "probably skip"];
const QUICK_ACTIONS = [
  { action: "skipped", from: ["open", "review me", "skipped", "reviewed"] },
  { action: "review me", from: ["open", "review me", "skipped"] },
  { action: "will apply", from: ["open", "reviewed"] },
];
const SEARCH_DELAY_MS = 300;
const MAX_QUERY_LENGTH = 200;
const MAX_QUERY_WORDS = 20;
const IN_PROGRESS_FILTER = "(in progress)";

const state = {
  rows: [],
  actions: [],
  inProgress: new Set(),
  query: "",
  found: { query: "", uids: new Set() },
  searchTimer: null,
  searchNote: "",
  action: "",
  ai: "",
  hasGaps: false,
  status: "",
  sort: "posted",
  page: 1,
  pageSize: 50,
  version: "",
  selected: new Set(),
  jobRunning: false,
};

function el(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== ""));
  return node;
}

function link(text, url, className) {
  if (!url || !url.startsWith("https://")) return el("span", className, text);
  const a = el("a", className, text);
  a.href = url;
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  return a;
}

function option(value, text) {
  const o = document.createElement("option");
  o.value = value;
  o.textContent = text;
  return o;
}

function fillSelect(id, values, allText) {
  const select = document.getElementById(id);
  select.replaceChildren(option("", allText), ...values.map((v) => option(v, v)));
  select.append(option("(none)", id === "ai-filter" ? "(not labeled)" : "(not recognized)"));
}

function matches(row) {
  if (state.action === IN_PROGRESS_FILTER) {
    if (!state.inProgress.has(row.action)) return false;
  } else if (state.action) {
    if (state.action === "(none)" ? row.action !== "" : row.action !== state.action) return false;
  }
  if (state.ai) {
    if (state.ai === "(none)" ? row.ai_label !== "" : row.ai_label !== state.ai) return false;
  }
  if (state.hasGaps && row.ai_gaps.length === 0) return false;
  if (state.status === "listed" && row.gone_since) return false;
  if (state.status === "gone" && !row.gone_since) return false;
  if (!state.query) return true;
  if (state.found.query === state.query && state.found.uids.has(row.uid)) return true;
  const haystack = [row.title, row.company, row.location, row.ai_reason, row.ai_gaps.join(" "), row.notes]
    .join(" ")
    .toLowerCase();
  return state.query.split(/\s+/).every((word) => haystack.includes(word));
}

function searchSoon() {
  clearTimeout(state.searchTimer);
  state.searchNote = "";
  if (state.query) state.searchTimer = setTimeout(searchServer, SEARCH_DELAY_MS);
}

async function searchServer() {
  const query = state.query;
  if (query.length > MAX_QUERY_LENGTH || query.split(/\s+/).length > MAX_QUERY_WORDS) {
    state.searchNote = `descriptions not searched: keep it under ${MAX_QUERY_LENGTH} characters and ${MAX_QUERY_WORDS} words`;
    render();
    return;
  }
  try {
    const response = await fetch(`api/search?q=${encodeURIComponent(query)}`);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `${response.status} ${response.statusText}`);
    if (query !== state.query) return;
    state.found = { query, uids: new Set(data.uids) };
  } catch (error) {
    if (query !== state.query) return;
    state.searchNote = `descriptions not searched: ${error.message}`;
  }
  render();
}

function byPay(a, b) {
  return (b.best_annual ?? -1) - (a.best_annual ?? -1);
}

function byText(key, newestFirst) {
  return (a, b) => {
    const x = a[key] || "";
    const y = b[key] || "";
    return newestFirst ? y.localeCompare(x) : x.localeCompare(y);
  };
}

function sorted(rows) {
  const copy = [...rows];
  const sorts = {
    default: (a, b) => b.order - a.order,
    pay: byPay,
    posted: byText("posted", true),
    shown: byText("shown", true),
    company: (a, b) => byText("company", false)(a, b) || byPay(a, b),
  };
  return copy.sort(sorts[state.sort] || sorts.default);
}

function cell(...children) {
  return el("td", null, ...children);
}

function wide(...children) {
  const td = cell(...children);
  td.colSpan = 2;
  return td;
}

function small(text, title) {
  const span = el("span", "small", text);
  if (title) span.title = title;
  return span;
}

function datesText(row) {
  const parts = [];
  if (row.posted) parts.push(`posted ${row.posted}`);
  if (row.updated) parts.push(`updated ${row.updated}`);
  return parts.join(" · ");
}

function postingBody(row, number) {
  const body = el("tbody", "posting");
  const dates = small(datesText(row));
  const notes = notesBox(row);
  const picker = actionPicker(row);
  const toggle = el("button", "link", "show full description");
  toggle.type = "button";
  toggle.addEventListener("click", () => toggleDescription(body, row, toggle));
  const save = (wanted) => {
    picker.value = wanted;
    if (wanted === "skipped") closeDescription(body, toggle);
    saveAction(row, picker, dates, quick.refresh);
  };
  const quick = quickButtons(row, (action) => {
    closeDescription(body, toggle);
    save(action);
  });
  picker.addEventListener("change", () => save(picker.value));

  body.append(el("tr", "line-main",
    cell(checkbox(row)),
    cell(link(row.title, row.url, "title")),
    cell(link(row.company, row.company_url)),
    cell(picker)));

  body.append(el("tr", "line-meta",
    cell(small(`${number}.`)),
    cell(dates,
      row.gone_since ? el("span", "badge gone", `gone since ${row.gone_since}`) : null,
      row.in_store ? null : el("span", "badge problem", "not in the postings store")),
    cell(small(row.arrangement || "not stated", row.hybrid_evidence)),
    cell(small(row.pay_short || "pay not listed", row.pay))));

  if (row.ai_label || row.ai_gaps.length) {
    body.append(el("tr", "line-ai",
      cell(),
      cell(row.ai_label ? el("span", "badge", `AI: ${row.ai_label}`) : null),
      wide(gapsLine(row.ai_gaps), row.ai_reason)));
  }

  body.append(el("tr", "line-notes",
    cell(),
    cell(small(row.snippet || "")),
    wide(notes.box)));

  body.append(el("tr", "line-buttons",
    cell(),
    cell(row.in_store ? toggle : null),
    cell(notes.save),
    cell(quick.box)));
  return body;
}

function gapsLine(gaps) {
  if (!gaps.length) return null;
  return el("div", "gaps", small("Gaps:"), " ", ...gaps.map((gap) => el("span", "badge gap", gap)));
}

function quickButtons(row, pick) {
  const box = el("span", "quick-actions");
  const buttons = QUICK_ACTIONS.map(({ action }) => {
    const button = el("button", "quick-action", action);
    button.type = "button";
    button.setAttribute("aria-label", `Mark ${row.title} as "${action}"`);
    button.addEventListener("click", () => pick(action));
    box.append(button);
    return button;
  });
  const refresh = (busy = false) => {
    buttons.forEach((button, i) => {
      const { action, from } = QUICK_ACTIONS[i];
      button.disabled = busy || !from.includes(row.action);
      button.setAttribute("aria-pressed", String(row.action === action));
    });
  };
  refresh();
  return { box, refresh };
}

function checkbox(row) {
  const box = el("input", "pick");
  box.type = "checkbox";
  box.name = "selected";
  box.checked = state.selected.has(row.uid);
  box.setAttribute("aria-label", `Select ${row.title}`);
  box.addEventListener("change", () => {
    if (box.checked) state.selected.add(row.uid);
    else state.selected.delete(row.uid);
    renderBulk(state.rows.filter(matches).length);
  });
  return box;
}

function actionPicker(row) {
  const select = el("select", row.action ? "action" : "action problem");
  select.name = "action";
  select.setAttribute("aria-label", `Your action for ${row.title}`);
  if (!row.action) {
    const unknown = option("", `"${row.action_text}" not recognized`);
    unknown.disabled = true;
    select.append(unknown);
  }
  select.append(...state.actions.map((a) => option(a, a)));
  select.value = row.action;
  return select;
}

function notesBox(row) {
  const box = el("textarea", "notes");
  box.name = "notes";
  box.rows = 2;
  box.maxLength = 2000;
  box.placeholder = "Notes (sent with Review jobs)";
  box.setAttribute("aria-label", `Your notes for ${row.title}`);
  box.value = row.notes;
  const save = el("button", "save-note", "Save note");
  save.type = "button";
  save.disabled = true;
  box.addEventListener("input", () => { save.disabled = box.value === row.notes; });
  save.addEventListener("click", () => saveNote(row, box, save));
  return { box, save };
}

async function postJson(path, payload) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...payload, version: state.version }),
  });
  const text = await response.text();
  const data = text.startsWith("{") ? JSON.parse(text) : {};
  if (!response.ok) throw new Error(data.error || `${response.status} ${text}`);
  state.version = data.version;
  return data;
}

function postActions(uids, action) {
  return postJson("api/action", { uids, action });
}

async function saveNote(row, box, save) {
  save.disabled = true;
  box.disabled = true;
  try {
    const data = await postJson("api/notes", { uid: row.uid, notes: box.value });
    row.notes = data.notes;
    box.value = data.notes;
    notice(`Saved the note on "${row.title}".`);
  } catch (error) {
    save.disabled = false;
    notice(`Note not saved: ${error.message}`, true);
  } finally {
    box.disabled = false;
  }
}

async function saveAction(row, select, dates, refresh) {
  const previous = row.action;
  const wanted = select.value;
  select.disabled = true;
  refresh(true);
  try {
    const data = await postActions([row.uid], wanted);
    if (data.action !== previous) {
      row.updated = data.updated;
      dates.textContent = datesText(row);
    }
    row.action = data.action;
    select.className = "action";
    select.querySelector("option[value='']")?.remove();
    notice(`Saved: "${row.title}" is now "${data.action}".`);
    renderJobButtons();
  } catch (error) {
    select.value = previous;
    notice(`Not saved: ${error.message}`, true);
  } finally {
    select.disabled = false;
    refresh();
  }
}

function countByAction(rows) {
  const counts = new Map();
  for (const row of rows) {
    const key = row.action || `"${row.action_text}" (not recognized)`;
    counts.set(key, (counts.get(key) || 0) + 1);
  }
  return [...counts].map(([action, n]) => `  ${action}: ${n}`).join("\n");
}

async function applyBulk() {
  const select = document.getElementById("bulk-action");
  const wanted = select.value;
  if (!wanted) {
    notice("Pick an action to apply first.", true);
    return;
  }
  const changing = state.rows.filter((r) => state.selected.has(r.uid) && r.action !== wanted);
  if (changing.length === 0) {
    notice(`Nothing to change: every selected posting is already "${wanted}".`);
    return;
  }
  const question = `Set ${changing.length} postings to "${wanted}"?\n\nTheir actions now:\n${countByAction(changing)}`;
  if (!window.confirm(question)) return;
  const button = document.getElementById("apply-bulk");
  button.disabled = true;
  try {
    const data = await postActions(changing.map((r) => r.uid), wanted);
    changing.forEach((r) => {
      r.action = data.action;
      r.updated = data.updated;
    });
    state.selected.clear();
    select.value = "";
    notice(`Saved: ${changing.length} postings are now "${data.action}".`);
  } catch (error) {
    notice(`Not saved: ${error.message}`, true);
  } finally {
    render();
  }
}

function renderJobButtons() {
  const marked = state.rows.filter((r) => r.action === "review me").length;
  const review = document.getElementById("review-jobs");
  review.textContent = `Review jobs (${marked} marked)`;
  review.disabled = state.jobRunning || marked === 0;
  document.getElementById("get-jobs").disabled = state.jobRunning;
}

function clock(seconds) {
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}

function showJob(job) {
  const status = document.getElementById("job-status");
  const name = JOB_NAMES[job.kind];
  if (job.running) {
    const step = job.progress ? `${job.progress} · ` : "";
    status.textContent = `${name}… ${step}${clock(job.seconds)}. Saving actions waits until it's done.`;
  } else if (job.kind) {
    status.textContent = job.code === 0
      ? `${name}: done in ${clock(job.seconds)}.`
      : `${name}: finished with problems (exit code ${job.code}). See the summary.`;
    document.getElementById("job-output").textContent = job.output;
    document.getElementById("job-summary").hidden = false;
  }
}

async function readJob() {
  const response = await fetch("api/job");
  if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
  return response.json();
}

async function followJob() {
  state.jobRunning = true;
  renderJobButtons();
  try {
    let job = await readJob();
    showJob(job);
    while (job.running) {
      await new Promise((resolve) => setTimeout(resolve, 1000));
      job = await readJob();
      showJob(job);
    }
  } catch (error) {
    document.getElementById("job-status").textContent = `Lost track of the job: ${error.message}. Reload the page.`;
  } finally {
    state.jobRunning = false;
    await load();
  }
}

async function startJob(kind) {
  try {
    const response = await fetch("api/job", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind }),
    });
    const text = await response.text();
    const data = text.startsWith("{") ? JSON.parse(text) : {};
    if (!response.ok) throw new Error(data.error || `${response.status} ${text}`);
  } catch (error) {
    notice(`Couldn't start: ${error.message}`, true);
  }
  await followJob();
}

function renderBulk(matching) {
  const count = state.selected.size;
  document.getElementById("selected-count").textContent = `${count} selected`;
  const all = document.getElementById("select-all");
  all.textContent = `Select all ${matching} matching`;
  all.disabled = matching === 0;
  document.getElementById("clear-selection").disabled = count === 0;
  document.getElementById("apply-bulk").disabled = count === 0;
}

function notice(text, isProblem = false) {
  const box = document.getElementById("notice");
  box.textContent = text;
  box.className = isProblem ? "problem" : "";
  box.hidden = false;
}

function closeDescription(body, toggle) {
  const open = body.querySelector("tr.description-row");
  if (!open) return false;
  open.remove();
  toggle.textContent = "show full description";
  toggle.disabled = false;
  return true;
}

async function toggleDescription(body, row, toggle) {
  if (closeDescription(body, toggle)) return;
  toggle.disabled = true;
  const full = el("td", null, "Loading…");
  full.colSpan = 4;
  body.append(el("tr", "description-row", full));
  try {
    const response = await fetch(`api/description?uid=${encodeURIComponent(row.uid)}`);
    if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
    const data = await response.json();
    if (!full.isConnected) return;
    full.replaceChildren(el("div", "description", data.description || "(no description)"));
    toggle.textContent = "hide full description";
  } catch (error) {
    full.textContent = `Couldn't load the description: ${error.message}`;
  } finally {
    toggle.disabled = false;
  }
}

function pageButton(text, page, disabled) {
  const b = el("button", null, text);
  b.type = "button";
  b.disabled = disabled;
  b.addEventListener("click", () => {
    state.page = page;
    render();
    window.scrollTo(0, 0);
  });
  return b;
}

function render() {
  const rows = sorted(state.rows.filter(matches));
  const pages = Math.max(1, Math.ceil(rows.length / state.pageSize));
  state.page = Math.min(state.page, pages);
  const start = (state.page - 1) * state.pageSize;
  const shown = rows.slice(start, start + state.pageSize);

  const table = document.getElementById("postings");
  table.querySelectorAll("tbody").forEach((b) => b.remove());
  shown.forEach((row, i) => table.append(postingBody(row, start + i + 1)));

  renderBulk(rows.length);
  renderJobButtons();
  const total = state.rows.length;
  const count = rows.length === total
    ? `${total} postings`
    : `${rows.length} of ${total} postings match`;
  document.getElementById("status").textContent = state.searchNote
    ? `${count} (${state.searchNote})`
    : count;

  document.getElementById("pager").replaceChildren(
    pageButton("← previous", state.page - 1, state.page <= 1),
    el("span", null, `page ${state.page} of ${pages}`),
    pageButton("next →", state.page + 1, state.page >= pages));
}

function showProblems(problems) {
  const list = document.getElementById("problems");
  list.replaceChildren(...problems.map((p) => el("li", null, p)));
  list.hidden = problems.length === 0;
}

function bindControls() {
  const on = (id, event, apply, clearsSelection) => {
    document.getElementById(id).addEventListener(event, (e) => {
      apply(e.target.value);
      if (clearsSelection) state.selected.clear();
      state.page = 1;
      render();
    });
  };
  on("search", "input", (v) => { state.query = v.trim().toLowerCase(); searchSoon(); }, true);
  on("action-filter", "change", (v) => { state.action = v; }, true);
  on("ai-filter", "change", (v) => { state.ai = v; }, true);
  on("gaps-filter", "change", () => { state.hasGaps = document.getElementById("gaps-filter").checked; }, true);
  on("status-filter", "change", (v) => { state.status = v; }, true);
  on("sort", "change", (v) => { state.sort = v; }, false);
  on("page-size", "change", (v) => { state.pageSize = Number(v); }, false);
  document.getElementById("controls").addEventListener("submit", (e) => e.preventDefault());
  document.getElementById("select-all").addEventListener("click", () => {
    state.rows.filter(matches).forEach((r) => state.selected.add(r.uid));
    render();
  });
  document.getElementById("clear-selection").addEventListener("click", () => {
    state.selected.clear();
    render();
  });
  document.getElementById("apply-bulk").addEventListener("click", applyBulk);
  document.getElementById("get-jobs").addEventListener("click", () => startJob("run"));
  document.getElementById("review-jobs").addEventListener("click", () => startJob("review"));
}

async function load() {
  const status = document.getElementById("status");
  try {
    const response = await fetch("api/postings");
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `${response.status} ${response.statusText}`);
    state.rows = data.postings;
    state.rows.forEach((row, i) => { row.order = i; });
    state.version = data.version;
    state.actions = data.actions;
    state.inProgress = new Set(data.in_progress);
    fillSelect("action-filter", state.actions, "all");
    const filter = document.getElementById("action-filter");
    filter.insertBefore(option(IN_PROGRESS_FILTER, "in progress"), filter.options[1]);
    filter.value = state.action;
    state.selected.clear();
    document.getElementById("bulk-action").replaceChildren(
      option("", "set action to…"), ...state.actions.map((a) => option(a, a)));
    showProblems(data.problems);
    render();
    searchSoon();
  } catch (error) {
    status.textContent = `Couldn't load postings: ${error.message}`;
  }
}

async function start() {
  await load();
  try {
    const job = await readJob();
    if (job.running) await followJob();
    else showJob(job);
  } catch (error) {
    document.getElementById("job-status").textContent = `Couldn't read the job status: ${error.message}`;
  }
}

fillSelect("ai-filter", AI_LABELS, "all");
bindControls();
start();
