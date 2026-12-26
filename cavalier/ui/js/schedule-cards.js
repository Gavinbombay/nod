/* Cavalier MFD: Pure-DOM Projects -> Schedules & Tasks Human-Readable Cards (R41 Fork B)
 * Pure DOM textContent/createElement only, zero inline styles, zero new backend routes.
 */

const DOW_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const DOW_WORD_MAP = {
  SUN: 0,
  MON: 1,
  TUE: 2,
  WED: 3,
  THU: 4,
  FRI: 5,
  SAT: 6,
};

function fmt12Hour(hour, minute) {
  const h = Number(hour);
  const m = Number(minute);
  if (!Number.isInteger(h) || h < 0 || h > 23) return "";
  if (!Number.isInteger(m) || m < 0 || m > 59) return "";
  const suffix = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 === 0 ? 12 : h % 12;
  const mm = String(m).padStart(2, "0");
  return `${h12}:${mm} ${suffix}`;
}

function parseIntStrict(tok, min, max) {
  if (!/^\d{1,2}$/.test(tok)) return null;
  const n = Number(tok);
  if (!Number.isInteger(n) || n < min || n > max) return null;
  return n;
}

function parseDowToken(raw) {
  const up = String(raw || "").trim().toUpperCase();
  if (Object.prototype.hasOwnProperty.call(DOW_WORD_MAP, up)) return DOW_WORD_MAP[up];
  const n = parseIntStrict(up, 0, 7);
  return n === null ? null : (n === 7 ? 0 : n);
}

export function formatCronHuman(rawExpr, rawRunAt = "") {
  const expr = String(rawExpr || "").trim().replace(/\s+/g, " ");
  if (!expr) {
    return String(rawRunAt || "").trim() ? "One-time run" : "Custom schedule";
  }
  const parts = expr.split(" ");
  if (parts.length !== 5) return "Custom schedule";
  const [minF, hourF, domF, monF, dowF] = parts;

  if (domF === "*" && monF === "*" && dowF === "*") {
    if (minF === "*" && hourF === "*") return "Every minute";
    const stepMin = /^\*\/(\d{1,2})$/.exec(minF);
    if (stepMin && hourF === "*") {
      const n = parseIntStrict(stepMin[1], 1, 59);
      if (n === 1) return "Every minute";
      if (n !== null) return `Every ${n} min`;
      return "Custom schedule";
    }
    const minVal = parseIntStrict(minF, 0, 59);
    if (minVal !== null && hourF === "*") {
      return minVal === 0 ? "Every hour" : `Hourly at :${String(minVal).padStart(2, "0")}`;
    }
    const stepHr = /^\*\/(\d{1,2})$/.exec(hourF);
    if (minVal === 0 && stepHr) {
      const h = parseIntStrict(stepHr[1], 1, 23);
      if (h === 1) return "Every hour";
      if (h !== null) return `Every ${h} hours`;
      return "Custom schedule";
    }
    const hourVal = parseIntStrict(hourF, 0, 23);
    if (minVal !== null && hourVal !== null) {
      const clock = fmt12Hour(hourVal, minVal);
      return clock ? `Daily at ${clock}` : "Custom schedule";
    }
    return "Custom schedule";
  }

  const minVal = parseIntStrict(minF, 0, 59);
  const hourVal = parseIntStrict(hourF, 0, 23);
  if (minVal === null || hourVal === null) return "Custom schedule";
  const clock = fmt12Hour(hourVal, minVal);
  if (!clock) return "Custom schedule";

  if (domF === "*" && monF === "*" && dowF !== "*") {
    const dowUp = dowF.toUpperCase();
    if (dowUp === "1-5" || dowUp === "MON-FRI") return `Weekdays at ${clock}`;
    if (dowUp === "0,6" || dowUp === "6,0" || dowUp === "SAT,SUN" || dowUp === "SUN,SAT") {
      return `Weekends at ${clock}`;
    }
    const singleDow = parseDowToken(dowUp);
    if (singleDow !== null) return `Weekly on ${DOW_NAMES[singleDow]} at ${clock}`;
    return "Custom schedule";
  }

  if (monF === "*" && dowF === "*" && domF !== "*") {
    const domVal = parseIntStrict(domF, 1, 31);
    if (domVal !== null) return `Monthly on day ${domVal} at ${clock}`;
  }

  return "Custom schedule";
}

function createAskButton(kind, key, label) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "ask-btn mono sched-touch-btn";
  btn.setAttribute("data-ask", String(kind || ""));
  btn.setAttribute("data-ask-key", String(key || ""));
  btn.title = `Ask Cavalier about ${String(label || "this")}`;
  const glyph = document.createElement("span");
  glyph.className = "ask-glyph";
  glyph.setAttribute("aria-hidden", "true");
  btn.appendChild(glyph);
  btn.appendChild(document.createTextNode("Ask"));
  return btn;
}

function createCalmEmptyCard(titleText, hintText, actionLabel, actionFn) {
  const card = document.createElement("div");
  card.className = "empty-state empty-state-card is-calm-empty";
  const title = document.createElement("div");
  title.className = "empty-state-title";
  title.textContent = titleText;
  card.appendChild(title);
  if (hintText) {
    const hint = document.createElement("div");
    hint.className = "empty-state-hint";
    hint.textContent = hintText;
    card.appendChild(hint);
  }
  if (actionLabel && typeof actionFn === "function") {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "hw-btn hw-btn-sm hw-btn-primary empty-state-action";
    btn.textContent = actionLabel;
    btn.addEventListener("click", actionFn);
    card.appendChild(btn);
  }
  return card;
}

export function renderNodScheduleCards({
  container,
  schedules,
  onRun,
  onToggle,
  onDelete,
  onNewFocus,
}) {
  if (!container) return;
  container.replaceChildren();
  const list = Array.isArray(schedules) ? schedules : [];
  if (!list.length) {
    container.appendChild(
      createCalmEmptyCard(
        "No Nod schedules yet.",
        "Recurring checks and drafts run on the NUC once created.",
        "New Schedule",
        onNewFocus,
      ),
    );
    return;
  }

  const frag = document.createDocumentFragment();
  list.forEach((s) => {
    const sid = String((s && s.id) || "");
    const titleStr = String((s && s.title) || sid || "Untitled Schedule");
    const enabled = Boolean(s && s.enabled);
    const rawCron = String((s && s.cron) || "").trim();
    const rawRunAt = String((s && s.runAt) || "").trim();
    const tzStr = String((s && s.timeZone) || "UTC").trim() || "UTC";
    const humanLabel = formatCronHuman(rawCron, rawRunAt);

    const card = document.createElement("article");
    card.className = "mem-tile sched-card";
    card.setAttribute("data-sched-id", sid);

    const head = document.createElement("div");
    head.className = "mem-tile-head";
    const titleEl = document.createElement("span");
    titleEl.className = "mem-tile-title";
    titleEl.textContent = titleStr;
    const statusEl = document.createElement("span");
    statusEl.className = `dot-indicator ${enabled ? "dot-pass" : "dot-warn"}`;
    statusEl.textContent = enabled ? "Active" : "Paused";
    head.appendChild(titleEl);
    head.appendChild(statusEl);
    card.appendChild(head);

    const humanRow = document.createElement("div");
    humanRow.className = "sched-human-row";
    const humanEl = document.createElement("span");
    humanEl.className = "sched-human-label";
    humanEl.textContent = humanLabel;
    const tzEl = document.createElement("span");
    tzEl.className = "sched-tz-pill mono";
    tzEl.textContent = tzStr;
    humanRow.appendChild(humanEl);
    humanRow.appendChild(tzEl);
    card.appendChild(humanRow);

    if (rawCron || rawRunAt) {
      const rawEl = document.createElement("div");
      rawEl.className = "sched-raw-cron mono muted";
      rawEl.textContent = rawCron ? `Cron: ${rawCron}` : `Run at: ${rawRunAt}`;
      card.appendChild(rawEl);
    }

    const promptStr = String((s && s.prompt) || "").trim();
    if (promptStr) {
      const promptEl = document.createElement("div");
      promptEl.className = "mem-fact-text sched-prompt-text";
      promptEl.textContent = promptStr;
      card.appendChild(promptEl);
    }

    const actions = document.createElement("div");
    actions.className = "tile-actions sched-card-actions";

    const runBtn = document.createElement("button");
    runBtn.type = "button";
    runBtn.className = "hw-btn hw-btn-sm hw-btn-champagne sched-touch-btn";
    runBtn.setAttribute("data-run-sched", sid);
    runBtn.textContent = "Run Now";
    runBtn.addEventListener("click", () => {
      if (typeof onRun === "function") onRun(sid);
    });

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "hw-btn hw-btn-sm sched-touch-btn";
    toggleBtn.setAttribute("data-toggle-sched", sid);
    toggleBtn.setAttribute("data-enabled", enabled ? "1" : "0");
    toggleBtn.textContent = enabled ? "Pause" : "Resume";
    toggleBtn.addEventListener("click", () => {
      if (typeof onToggle === "function") onToggle(sid, enabled);
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "hw-btn hw-btn-sm sched-touch-btn";
    delBtn.setAttribute("data-del-sched", sid);
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", () => {
      if (typeof onDelete === "function") onDelete(sid);
    });

    actions.appendChild(runBtn);
    actions.appendChild(toggleBtn);
    actions.appendChild(delBtn);
    actions.appendChild(createAskButton("sched", sid, titleStr));
    card.appendChild(actions);

    frag.appendChild(card);
  });
  container.appendChild(frag);
}

export function renderNodRunCards({ container, runs }) {
  if (!container) return;
  container.replaceChildren();
  const list = Array.isArray(runs) ? runs.slice(0, 8) : [];
  if (!list.length) {
    container.appendChild(createCalmEmptyCard("No schedule runs recorded yet.", "", "", null));
    return;
  }
  const frag = document.createDocumentFragment();
  list.forEach((r) => {
    const card = document.createElement("article");
    card.className = "mem-tile sched-run-card";
    const head = document.createElement("div");
    head.className = "mem-tile-head";
    const title = document.createElement("span");
    title.className = "sched-run-title mono";
    title.textContent = String((r && (r.title || r.scheduleTitle || r.id)) || "Run");
    const status = document.createElement("span");
    status.className = "pill pill-brass mono";
    status.textContent = String((r && r.status) || "done");
    head.appendChild(title);
    head.appendChild(status);
    card.appendChild(head);

    const stamp = String((r && (r.createdAt || r.startedAt)) || "").trim();
    if (stamp) {
      const meta = document.createElement("div");
      meta.className = "sched-raw-cron mono muted";
      meta.textContent = stamp;
      card.appendChild(meta);
    }
    frag.appendChild(card);
  });
  container.appendChild(frag);
}

export function renderNodTaskCards({ container, tasks, onStop }) {
  if (!container) return;
  container.replaceChildren();
  const list = Array.isArray(tasks) ? tasks : [];
  if (!list.length) {
    container.appendChild(
      createCalmEmptyCard(
        "No background tasks running.",
        "Live multi-step work tracked by Nod appears here automatically.",
        "",
        null,
      ),
    );
    return;
  }
  const frag = document.createDocumentFragment();
  list.forEach((t) => {
    const tid = String((t && t.id) || "");
    const titleStr = String((t && (t.title || t.id)) || "Background Task");
    const statusStr = String((t && t.status) || "active");
    const summaryStr = String((t && (t.summary || t.prompt)) || "").trim();

    const card = document.createElement("article");
    card.className = "mem-tile sched-task-card";
    card.setAttribute("data-task-id", tid);

    const head = document.createElement("div");
    head.className = "mem-tile-head";
    const title = document.createElement("span");
    title.className = "mem-tile-title";
    title.textContent = titleStr;
    const badge = document.createElement("span");
    badge.className = "pill pill-brass mono";
    badge.textContent = statusStr;
    head.appendChild(title);
    head.appendChild(badge);
    card.appendChild(head);

    if (summaryStr) {
      const body = document.createElement("div");
      body.className = "mem-fact-text sched-prompt-text";
      body.textContent = summaryStr;
      card.appendChild(body);
    }

    const actions = document.createElement("div");
    actions.className = "tile-actions sched-card-actions";
    if (statusStr === "running") {
      const stopBtn = document.createElement("button");
      stopBtn.type = "button";
      stopBtn.className = "hw-btn hw-btn-sm sched-touch-btn";
      stopBtn.setAttribute("data-stop-task", tid);
      stopBtn.textContent = "Stop";
      stopBtn.addEventListener("click", () => {
        if (typeof onStop === "function") onStop(tid);
      });
      actions.appendChild(stopBtn);
    }
    actions.appendChild(createAskButton("task", tid, titleStr));
    card.appendChild(actions);

    frag.appendChild(card);
  });
  container.appendChild(frag);
}

export function syncCronLivePreview(inputEl, previewEl) {
  if (!inputEl || !previewEl) return;
  const val = String(inputEl.value || "").trim();
  const label = formatCronHuman(val, "");
  previewEl.textContent = val ? `${label} (${val})` : "Enter a 5-part cron schedule";
}
