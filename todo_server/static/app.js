/* Todo web app: vanilla JS, no build step, no external resources.
   Data: one full /sync snapshot at start, then /sync?since=... deltas (every 30 s and when the tab
   regains focus). Every write goes through the REST API with the task's `version`; a 409 Conflict
   reloads the current copy from the server. Views are hash routes, so back/forward work. */
"use strict";

// ------------------------------------------------------------------ tiny helpers
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pad = (n) => String(n).padStart(2, "0");
const isoDate = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const addDays = (d, n) => { const x = new Date(d.getFullYear(), d.getMonth(), d.getDate()); x.setDate(x.getDate() + n); return x; };
const parseISODate = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
const todayISO = () => isoDate(new Date());
const parseStamp = (s) => { const d = new Date(String(s).replace(/(\.\d{3})\d+/, "$1")); return isNaN(d) ? null : d; };
const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

const PALETTE = [
  ["#ff4fd8", "Neon pink"], ["#b26bff", "Violet"], ["#3ef0ff", "Cyan"], ["#1de9b6", "Teal"],
  ["#ffb38a", "Peach"], ["#c8b6ff", "Lavender"], ["#ffe680", "Butter"], ["#ff6b8b", "Coral"],
];
const ICONS = ["💼", "🏠", "🛒", "🎧", "📚", "✈️", "💡", "🌱", "🎮", "💪", "🎨", "⭐"];
const DEFAULT_COLOR = "#c8b6ff";
const safeColor = (c) => (/^#[0-9a-f]{6}$/i.test(c || "") ? c : DEFAULT_COLOR);

const I = {
  inbox: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 13l2.5-7.5A2 2 0 0 1 7.4 4h9.2a2 2 0 0 1 1.9 1.5L21 13v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M3 13h5l1.5 2.5h5L16 13h5"/></svg>',
  today: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="4.2"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.2 5.2l1.4 1.4M17.4 17.4l1.4 1.4M5.2 18.8l1.4-1.4M17.4 6.6l1.4-1.4"/></svg>',
  week: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/><path d="M7.5 14h2M11 14h2M14.5 14h2M7.5 17h2"/></svg>',
  done: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8.5"/><path d="M8.2 12.3l2.6 2.6 5-5.4"/></svg>',
  search: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/></svg>',
  plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>',
  menu: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M4 7h16M4 12h16M4 17h10"/></svg>',
  x: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  trash: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h16M9.5 7V4.8h5V7M6.5 7l1 12.2a1.8 1.8 0 0 0 1.8 1.6h5.4a1.8 1.8 0 0 0 1.8-1.6l1-12.2"/></svg>',
  dots: '<svg viewBox="0 0 24 24" fill="currentColor"><circle cx="5.5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="18.5" cy="12" r="1.8"/></svg>',
  edit: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/></svg>',
  cal: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="4" y="5.5" width="16" height="14.5" rx="2.5"/><path d="M4 10h16M8.5 3.5v4M15.5 3.5v4"/></svg>',
  list: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 6.5h11M9 12h11M9 17.5h11"/><path d="M3.8 6.5l1.2 1.2 2-2.2M3.8 12l1.2 1.2 2-2.2M3.8 17.5l1.2 1.2 2-2.2"/></svg>',
  note: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M5 6h14M5 11h14M5 16h9"/></svg>',
  tick: '<svg viewBox="0 0 16 16"><path d="M3.2 8.4l3 3 6.6-7"/></svg>',
};

// ------------------------------------------------------------------ state
const state = {
  token: localStorage.getItem("todoToken") || "",   // classic API token (todo_...), optional
  oauth: JSON.parse(localStorage.getItem("todoOAuth") || "null"),  // {access, refresh, exp} after Sign in
  user: "",
  lists: new Map(),   // id -> list
  tasks: new Map(),   // id -> task (not deleted)
  serverTime: null,
  route: { view: "today" },
  openTaskId: null,
  renderHold: 0,
};

// ------------------------------------------------------------------ API
class ApiError extends Error {
  constructor(status, message, body) { super(message); this.status = status; this.body = body; }
}

// ------------------------------------------------------------------ OAuth 2.1 (authorization code + PKCE)
const OAUTH_CLIENT = "todo-web";
const b64url = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const randomString = (n = 32) => b64url(crypto.getRandomValues(new Uint8Array(n)));
const redirectUri = () => location.origin + "/";

function saveOAuth(tok) {
  state.oauth = tok ? { access: tok.access_token, refresh: tok.refresh_token, exp: Date.now() + (tok.expires_in - 60) * 1000 } : null;
  if (state.oauth) localStorage.setItem("todoOAuth", JSON.stringify(state.oauth)); else localStorage.removeItem("todoOAuth");
}

async function startOAuth() {
  if (!crypto.subtle) { showLogin("Sign in needs HTTPS (or localhost). Use the API token option here."); return; }
  const verifier = randomString(48), st = randomString(16);
  const challenge = b64url(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier))));
  sessionStorage.setItem("todoPkce", JSON.stringify({ verifier, state: st }));
  const q = new URLSearchParams({ response_type: "code", client_id: OAUTH_CLIENT, redirect_uri: redirectUri(),
    code_challenge: challenge, code_challenge_method: "S256", scope: "todo:read todo:write", state: st });
  location.assign("/oauth/authorize?" + q);
}

async function tokenRequest(params) {
  const res = await fetch("/oauth/token", { method: "POST", body: new URLSearchParams({ client_id: OAUTH_CLIENT, ...params }) });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, body.error_description || body.error || "Sign-in failed");
  return body;
}

// Back from the sign-in page with ?code=...&state=... (or ?error=...)
async function finishOAuth() {
  const q = new URLSearchParams(location.search);
  if (!q.has("code") && !q.has("error")) return false;
  const saved = JSON.parse(sessionStorage.getItem("todoPkce") || "null");
  sessionStorage.removeItem("todoPkce");
  history.replaceState(null, "", "/" + (location.hash || "#/today"));
  if (q.has("error")) { showLogin(q.get("error") === "access_denied" ? "Sign-in cancelled." : (q.get("error_description") || "Sign-in failed.")); return true; }
  if (!saved || saved.state !== q.get("state")) { showLogin("Sign-in failed (state mismatch). Try again."); return true; }
  try {
    saveOAuth(await tokenRequest({ grant_type: "authorization_code", code: q.get("code"),
      redirect_uri: redirectUri(), code_verifier: saved.verifier }));
  } catch (err) { showLogin(err.message); }
  return true;
}

let refreshing = null;
function refreshOAuth() {   // one refresh at a time; parallel callers share it
  if (!refreshing) refreshing = tokenRequest({ grant_type: "refresh_token", refresh_token: state.oauth.refresh })
    .then((tok) => { saveOAuth(tok); return true; })
    .catch(() => { saveOAuth(null); return false; })
    .finally(() => { refreshing = null; });
  return refreshing;
}

async function bearer() {
  if (state.oauth) {
    if (Date.now() > state.oauth.exp) await refreshOAuth();
    if (state.oauth) return state.oauth.access;
  }
  return state.token;
}

async function api(path, opts = {}, retried = false) {
  let res;
  try {
    res = await fetch("/api/v1" + path, {
      ...opts,
      headers: { "Authorization": "Bearer " + await bearer(), "Content-Type": "application/json", ...(opts.headers || {}) },
    });
  } catch {
    throw new ApiError(0, "Can't reach the server. Check that it is running.");
  }
  if (res.status === 401 && state.oauth && !retried && await refreshOAuth()) return api(path, opts, true);
  if (res.status === 401) {
    showLogin(state.oauth || !state.token ? "Your sign-in has expired. Sign in again." : "That token was rejected. Paste a valid one.");
    throw new ApiError(401, "Unauthorized");
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    let msg = body.detail && (body.detail.message || body.detail);
    if (Array.isArray(msg)) msg = msg.map((d) => d.msg).join("; ");
    throw new ApiError(res.status, typeof msg === "string" ? msg : `${res.status} ${res.statusText}`, body);
  }
  return res.status === 204 ? null : res.json();
}

function applyTask(t) {
  if (t.deleted_at) state.tasks.delete(t.id); else state.tasks.set(t.id, t);
}
function applyList(l) {
  if (l.deleted_at) state.lists.delete(l.id); else state.lists.set(l.id, l);
}

async function sync(full = false) {
  const q = !full && state.serverTime ? "?since=" + encodeURIComponent(state.serverTime) : "";
  const data = await api("/sync" + q);
  if (!q) { state.lists.clear(); state.tasks.clear(); }
  data.lists.forEach(applyList);
  data.tasks.forEach(applyTask);
  state.serverTime = data.server_time;
  if (data.lists.length || data.tasks.length || !q) render();
}

// Writes to one task run one after another, each with the freshest version, so quick edits
// in the detail panel never conflict with each other.
const queues = new Map();
function enqueue(taskId, fn) {
  const prev = queues.get(taskId) || Promise.resolve();
  const next = prev.catch(() => {}).then(fn);
  queues.set(taskId, next);
  next.finally(() => { if (queues.get(taskId) === next) queues.delete(taskId); }).catch(() => {});
  return next;
}

function handleError(err, taskId) {
  if (err.status === 401) return;
  if (err.status === 409 && err.body?.detail?.current) {
    applyTask(err.body.detail.current);
    toast("Changed on another device. Showing the latest version.", { error: true });
  } else if (err.status === 404 && taskId) {
    state.tasks.delete(taskId);
    if (state.openTaskId === taskId) closeDetail();
    toast("That task no longer exists.", { error: true });
  } else {
    toast(err.message || "Something went wrong.", { error: true });
    if (taskId && err.status !== 0) sync(true).catch(() => {});   // drop optimistic changes
  }
  render();
}

function saveTask(id, changes, { quiet = false } = {}) {
  // Optimistic: show the change at once; the server's answer (with the new version) replaces it.
  const local = state.tasks.get(id);
  if (local) state.tasks.set(id, { ...local, ...changes });
  return enqueue(id, async () => {
    const cur = state.tasks.get(id);
    if (!cur) return null;
    try {
      const t = await api(`/tasks/${id}`, { method: "PATCH", body: JSON.stringify({ version: cur.version, ...changes }) });
      applyTask(t);
      if (!quiet) render();
      return t;
    } catch (err) {
      if (err.status === 0 && local) state.tasks.set(id, local);   // offline: undo the optimistic change
      handleError(err, id); throw err;
    }
  });
}

function subtaskCall(id, path, method, body) {
  return enqueue(id, async () => {
    try {
      const t = await api(`/tasks/${id}/subtasks${path}`, { method, body: body ? JSON.stringify(body) : undefined });
      applyTask(t); render(); return t;
    } catch (err) { handleError(err, id); throw err; }
  });
}

// ------------------------------------------------------------------ quick-add parsing
// Supported: today, tonight, tomorrow/tmr, weekday names (mon..sun, next friday), next week,
// in N days/weeks, an ISO date 2026-12-24, #tag and ~project (~"two words" or ~two-words).
const WEEKDAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"];
const WD_SHORT = { mon: 1, tue: 2, tues: 2, wed: 3, thu: 4, thur: 4, thurs: 4, fri: 5 };

function findProject(name) {
  const n = name.toLowerCase().replace(/[-_]+/g, " ").trim();
  if (!n) return null;
  const all = [...state.lists.values()];
  const norm = (l) => l.name.toLowerCase().replace(/[-_]+/g, " ");
  return all.find((l) => norm(l) === n) || (() => {
    const pre = all.filter((l) => norm(l).startsWith(n));
    return pre.length === 1 ? pre[0] : null;
  })();
}

function parseQuick(text) {
  let s = " " + text + " ";
  const out = { tags: [], list: null, due: null, dueLabel: "", unknownProject: null };
  const take = (re, fn) => { s = s.replace(re, (...m) => { const r = fn(...m); return r === false ? m[0] : " "; }); };

  take(/\s~"([^"]+)"(?=\s)/g, (_, name) => { const l = findProject(name); if (l) { out.list = l; return; } out.unknownProject = name; return false; });
  take(/\s~([^\s#~]+)(?=\s)/g, (_, name) => { const l = findProject(name); if (l) { out.list = l; return; } out.unknownProject = name; return false; });
  take(/\s#([^\s#~]+)(?=\s)/gu, (_, tag) => { out.tags.push(tag.toLowerCase()); });

  const now = new Date();
  const setDue = (d, label) => { if (!out.due) { out.due = isoDate(d); out.dueLabel = label; return; } return false; };
  take(/\s(\d{4}-\d{2}-\d{2})(?=\s)/g, (_, d) => (isNaN(parseISODate(d)) ? false : setDue(parseISODate(d), d)));
  take(/\s(today|tonight)(?=\s)/gi, () => setDue(now, "Today"));
  take(/\s(tomorrow|tmrw?|tmr)(?=\s)/gi, () => setDue(addDays(now, 1), "Tomorrow"));
  take(/\snext week(?=\s)/gi, () => setDue(addDays(now, 7), "Next week"));
  take(/\sin (\d{1,3}) (day|days|week|weeks)(?=\s)/gi, (_, n, unit) => setDue(addDays(now, Number(n) * (unit.startsWith("week") ? 7 : 1)), `In ${n} ${unit}`));
  take(/\s(next |on )?(sunday|monday|tuesday|wednesday|thursday|friday|saturday|mon|tues?|wed|thu(?:rs?)?|fri)(?=\s)/gi, (_, next, wd) => {
    const w = wd.toLowerCase();
    const target = WEEKDAYS.indexOf(w) >= 0 ? WEEKDAYS.indexOf(w) : WD_SHORT[w];
    let diff = (target - now.getDay() + 7) % 7;
    if (next && next.trim().toLowerCase() === "next" && diff === 0) diff = 7;
    return setDue(addDays(now, diff), WEEKDAYS[target][0].toUpperCase() + WEEKDAYS[target].slice(1));
  });
  out.title = s.replace(/\s+/g, " ").trim();
  out.tags = [...new Set(out.tags)];
  return out;
}

function renderQuickPreview() {
  const v = $("qaInput").value;
  const p = v.trim() ? parseQuick(v) : null;
  const parts = [];
  if (p) {
    if (p.due) parts.push(`<span class="tag">${I.cal.replace("<svg", '<svg width="11" height="11"')} ${esc(p.dueLabel)}</span>`);
    if (p.list) parts.push(`<span class="tag proj-chip"><span class="dot" style="--c:${safeColor(p.list.color)}"></span>${esc(p.list.name)}</span>`);
    p.tags.forEach((t) => parts.push(`<span class="tag">#${esc(t)}</span>`));
    if (p.unknownProject) parts.push(`<span class="tag">no project "${esc(p.unknownProject)}"</span>`);
  }
  $("qaPreview").innerHTML = parts.join("");
}

// ------------------------------------------------------------------ routing
function parseRoute() {
  let h = location.hash.replace(/^#\/?/, "");
  try { h = decodeURIComponent(h); } catch { /* keep the raw text */ }
  const [head, ...rest] = h.split("/");
  const arg = rest.join("/");
  switch (head) {
    case "inbox": case "today": case "week": case "completed": return { view: head };
    case "search": return { view: "search", q: arg };
    case "project": return { view: "project", id: Number(arg) };
    case "tag": return { view: "tag", tag: arg };
    default: return { view: "today" };
  }
}
function routeKey(r) { return r.view === "project" ? "project/" + r.id : r.view === "tag" ? "tag/" + r.tag : r.view; }

function onRoute() {
  const prev = state.route;
  state.route = parseRoute();
  if (state.route.view === "project" && !state.lists.has(state.route.id) && state.serverTime) {
    location.replace("#/inbox"); return;
  }
  closeDrawer();
  closeMenu();
  const changed = routeKey(prev) !== routeKey(state.route);
  render({ animate: changed });
  if (changed) {
    $("view").scrollTop = 0;
    if (state.route.view === "search") { $("searchInput").value = state.route.q || ""; $("searchInput").focus(); }
  }
}

// ------------------------------------------------------------------ view model
const open = () => [...state.tasks.values()].filter((t) => !t.done);
const byDue = (a, b) => (a.due_date || "9999") < (b.due_date || "9999") ? -1 : (a.due_date || "9999") > (b.due_date || "9999") ? 1 : a.id - b.id;
const byCompleted = (a, b) => (b.completed_at || b.updated_at).localeCompare(a.completed_at || a.updated_at);

function counts() {
  const t = todayISO(), wk = isoDate(addDays(new Date(), 6));
  const o = open();
  const perList = new Map();
  o.forEach((x) => { if (x.list_id) perList.set(x.list_id, (perList.get(x.list_id) || 0) + 1); });
  return {
    inbox: o.filter((x) => !x.list_id).length,
    today: o.filter((x) => x.due_date && x.due_date <= t).length,
    overdue: o.filter((x) => x.due_date && x.due_date < t).length,
    week: o.filter((x) => x.due_date && x.due_date <= wk).length,
    perList,
  };
}

function dayLabel(iso) {
  const t = todayISO();
  if (iso === t) return "Today";
  if (iso === isoDate(addDays(new Date(), 1))) return "Tomorrow";
  if (iso === isoDate(addDays(new Date(), -1))) return "Yesterday";
  const d = parseISODate(iso), now = new Date();
  const diff = Math.round((d - parseISODate(t)) / 864e5);
  if (diff > 1 && diff < 7) return d.toLocaleDateString(undefined, { weekday: "long" });
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", ...(d.getFullYear() !== now.getFullYear() ? { year: "numeric" } : {}) });
}
const longDate = (iso) => parseISODate(iso).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });

function buildView(r) {
  const t = todayISO();
  const o = open();
  const done = [...state.tasks.values()].filter((x) => x.done);
  const c = counts();
  switch (r.view) {
    case "inbox": {
      const items = o.filter((x) => !x.list_id).sort(byDue);
      return { title: "Inbox", icon: I.inbox, sub: plural(items.length, "open task"),
        groups: [{ tasks: items }], doneGroup: done.filter((x) => !x.list_id).sort(byCompleted),
        defaults: {}, empty: ["Inbox zero", "Everything has a home. Add something new above."] };
    }
    case "today": {
      const overdue = o.filter((x) => x.due_date && x.due_date < t).sort(byDue);
      const today = o.filter((x) => x.due_date === t).sort(byDue);
      const groups = [];
      if (overdue.length) groups.push({ title: "Overdue", cls: "overdue", tasks: overdue });
      groups.push({ title: "Today", cls: "today", when: longDate(t), tasks: today, emptyText: overdue.length ? "Nothing else due today." : "" });
      return { title: "Today", icon: I.today, sub: new Date().toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" }) +
          (c.overdue ? ` · ${c.overdue} overdue` : ""),
        groups, defaults: { due_date: t }, hideEmptyGroups: !overdue.length && !today.length,
        empty: ["A clear horizon", "Nothing due today. Enjoy the sunset."] };
    }
    case "week": {
      const groups = [];
      const overdue = o.filter((x) => x.due_date && x.due_date < t).sort(byDue);
      if (overdue.length) groups.push({ title: "Overdue", cls: "overdue", tasks: overdue });
      for (let i = 0; i < 7; i++) {
        const d = isoDate(addDays(new Date(), i));
        groups.push({ title: dayLabel(d), cls: i === 0 ? "today" : "", when: longDate(d),
          tasks: o.filter((x) => x.due_date === d).sort(byDue), emptyText: "Nothing planned.", due: d });
      }
      return { title: "Next 7 days", icon: I.week, sub: plural(c.week, "task") + " due", groups, defaults: { due_date: t } };
    }
    case "project": {
      const l = state.lists.get(r.id);
      if (!l) return { title: "Project", groups: [], defaults: {}, empty: ["Loading...", ""] };
      const items = o.filter((x) => x.list_id === l.id).sort(byDue);
      return { title: l.name, list: l, sub: plural(items.length, "open task"), groups: [{ tasks: items }],
        doneGroup: done.filter((x) => x.list_id === l.id).sort(byCompleted), defaults: { list_id: l.id }, hideProject: true,
        empty: ["Fresh project", "Add the first task above."] };
    }
    case "tag": {
      const items = o.filter((x) => x.tags.includes(r.tag)).sort(byDue);
      return { title: "#" + r.tag, icon: I.list, sub: plural(items.length, "open task"), groups: [{ tasks: items }],
        doneGroup: done.filter((x) => x.tags.includes(r.tag)).sort(byCompleted), defaults: { tags: [r.tag] },
        empty: ["No open tasks with this tag", ""] };
    }
    case "completed": {
      const items = done.sort(byCompleted);
      const groups = [];
      let cur = null;
      for (const x of items) {
        const d = parseStamp(x.completed_at || x.updated_at);
        const key = d ? isoDate(d) : "earlier";
        if (!cur || cur.key !== key) { cur = { key, title: d ? dayLabel(key) : "Earlier", when: d ? longDate(key) : "", tasks: [] }; groups.push(cur); }
        cur.tasks.push(x);
      }
      return { title: "Completed", icon: I.done, sub: plural(items.length, "completed task"), groups, defaults: {},
        addHint: "Inbox", empty: ["Nothing completed yet", "Tick a task and it lands here."] };
    }
    case "search": {
      const q = (r.q || "").trim().toLowerCase();
      if (!q) return { title: "Search", icon: I.search, sub: "Type to search all tasks", groups: [], defaults: {}, search: true,
        empty: ["Search everything", "Titles, notes, tags, checklist items and project names."] };
      const hit = (x) => [x.title, x.notes, x.tags.join(" "), (x.subtasks || []).map((s) => s.title).join(" "),
        state.lists.get(x.list_id)?.name || ""].join("\n").toLowerCase().includes(q);
      const os = o.filter(hit).sort(byDue), ds = done.filter(hit).sort(byCompleted);
      const groups = [];
      if (os.length) groups.push({ title: "Open", tasks: os });
      if (ds.length) groups.push({ title: "Completed", tasks: ds });
      return { title: "Search", icon: I.search, sub: plural(os.length + ds.length, "result") + ` for "${r.q.trim()}"`,
        groups, defaults: {}, search: true, highlight: q, empty: ["No matches", "Try another word."] };
    }
  }
  return { title: "", groups: [], defaults: {} };
}

// ------------------------------------------------------------------ rendering
function highlight(text, q) {
  if (!q) return esc(text);
  const lower = text.toLowerCase();
  let out = "", i = 0, j;
  while ((j = lower.indexOf(q, i)) >= 0) { out += esc(text.slice(i, j)) + "<mark>" + esc(text.slice(j, j + q.length)) + "</mark>"; i = j + q.length; }
  return out + esc(text.slice(i));
}

function taskHTML(x, vm) {
  const t = todayISO();
  const l = x.list_id ? state.lists.get(x.list_id) : null;
  const color = l ? safeColor(l.color) : DEFAULT_COLOR;
  const meta = [];
  if (x.due_date) {
    const cls = !x.done && x.due_date < t ? "overdue" : x.due_date === t ? "today" : "";
    meta.push(`<span class="meta-item due ${cls}">${I.cal}${esc(dayLabel(x.due_date))}</span>`);
  }
  const subs = x.subtasks || [];
  if (subs.length) meta.push(`<span class="meta-item">${I.list}${subs.filter((s) => s.done).length}/${subs.length}</span>`);
  if (x.notes && x.notes.trim()) meta.push(`<span class="meta-item" title="Has notes">${I.note}</span>`);
  if (l && !vm.hideProject) meta.push(`<span class="meta-item proj-chip"><span class="dot" style="--c:${color}"></span>${l.icon ? esc(l.icon) + " " : ""}${esc(l.name)}</span>`);
  x.tags.forEach((tag) => meta.push(`<span class="tag">#${esc(tag)}</span>`));
  return `<li class="task${x.done ? " done" : ""}${state.openTaskId === x.id ? " selected" : ""}" data-id="${x.id}" style="--c:${color}">
    <button class="check" type="button" role="checkbox" aria-checked="${x.done}" aria-label="${x.done ? "Mark as not done" : "Complete"}: ${esc(x.title)}">${I.tick}</button>
    <button class="task-open" type="button" aria-label="Open ${esc(x.title)}">
      <span class="task-title">${highlight(x.title, vm.highlight)}</span>
      <span class="task-meta">${meta.join("")}</span>
    </button>
  </li>`;
}

function groupHTML(g, vm) {
  const head = g.title ? `<h2 class="group-head">${esc(g.title)} <span class="n">${g.tasks.length || ""}</span>${g.when ? `<span class="when">${esc(g.when)}</span>` : ""}</h2>` : "";
  const body = g.tasks.length ? `<ul class="tasks">${g.tasks.map((x) => taskHTML(x, vm)).join("")}</ul>`
    : g.emptyText ? `<p class="empty-day">${esc(g.emptyText)}</p>` : "";
  if (!head && !body) return "";
  return `<section class="group ${g.cls || ""}">${head}${body}</section>`;
}

function renderView(animate) {
  const r = state.route;
  const vm = buildView(r);
  state.vm = vm;

  // header
  const icon = vm.list ? `<span class="dot" style="--c:${safeColor(vm.list.color)}"></span>${vm.list.icon ? `<span aria-hidden="true">${esc(vm.list.icon)}</span>` : ""}` : "";
  $("viewTitle").innerHTML = icon + `<span>${esc(vm.title)}</span>`;
  $("viewSub").textContent = vm.sub || "";
  $("viewActions").innerHTML = vm.list
    ? `<button class="icon-btn" id="projMenuBtn" type="button" aria-haspopup="menu" aria-expanded="false" aria-label="Project actions">${I.dots}</button>` : "";
  document.title = vm.title ? `${vm.title} · Todo` : "Todo";

  // quick add vs search
  $("quickAdd").classList.toggle("hidden", !!vm.search);
  $("searchBar").classList.toggle("hidden", !vm.search);
  const where = vm.list ? vm.list.name : vm.defaults.due_date ? "Today" : vm.addHint || (r.view === "tag" ? "Inbox, #" + r.tag : "Inbox");
  $("qaButton").title = "Adds to " + where;

  // body
  const groups = vm.groups.filter((g) => g.tasks.length || g.emptyText);
  const total = vm.groups.reduce((n, g) => n + g.tasks.length, 0);
  let html = "";
  if (!total && (vm.hideEmptyGroups || !groups.length || r.view === "inbox" || r.view === "project" || r.view === "tag")) {
    if (vm.empty) html = `<div class="empty"><div class="empty-art"></div><strong>${esc(vm.empty[0])}</strong>${esc(vm.empty[1] || "")}</div>`;
  } else {
    html = groups.map((g) => groupHTML(g, vm)).join("");
  }
  if (vm.doneGroup && vm.doneGroup.length) {
    const key = "showDone:" + routeKey(r);
    html += `<details class="group" data-key="${esc(key)}"${sessionStorage.getItem(key) ? " open" : ""}><summary><h2 class="group-head">Completed <span class="n">${vm.doneGroup.length}</span></h2></summary>
      <ul class="tasks">${vm.doneGroup.map((x) => taskHTML(x, vm)).join("")}</ul></details>`;
  }
  const view = $("view");
  view.innerHTML = html;
  if (animate) { view.classList.remove("enter"); void view.offsetWidth; view.classList.add("enter"); }
}

function navItem(href, icon, label, count, { hot = false, color = null, extraIcon = "" } = {}) {
  const current = "#" + routeKey(state.route) === href.replace("#/", "#") ? ' aria-current="page"' : "";
  const c = color ? ` style="--c:${color}"` : "";
  return `<a href="${href}"${current}${c}><span class="ico">${icon}</span>${extraIcon}<span class="label">${esc(label)}</span>` +
    `<span class="count${hot ? " hot" : ""}">${count || ""}</span></a>`;
}

function renderSidebar() {
  const c = counts();
  $("smartNav").innerHTML = [
    navItem("#/inbox", I.inbox, "Inbox", c.inbox),
    navItem("#/today", I.today, "Today", c.today, { hot: c.overdue > 0 }),
    navItem("#/week", I.week, "Next 7 days", c.week),
    navItem("#/completed", I.done, "Completed", 0),
    navItem("#/search", I.search, "Search", 0),
  ].join("");
  const lists = [...state.lists.values()].sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" }));
  $("projectNav").innerHTML = lists.length ? lists.map((l) => {
    const col = safeColor(l.color);
    return navItem("#/project/" + l.id, `<span class="dot" style="--c:${col}"></span>`, l.name, c.perList.get(l.id) || 0,
      { color: col, extraIcon: l.icon ? `<span class="p-icon" aria-hidden="true">${esc(l.icon)}</span>` : "" });
  }).join("") : `<p class="nav-empty">No projects yet. Use + to create one.</p>`;

  const bb = [["#/inbox", I.inbox, "Inbox"], ["#/today", I.today, "Today"], ["#/week", I.week, "7 days"], ["#/search", I.search, "Search"]];
  $("bottomBar").innerHTML = bb.map(([h, ic, lab]) =>
    `<a href="${h}"${"#/" + routeKey(state.route) === h ? ' aria-current="page"' : ""}>${ic}<span>${lab}</span></a>`).join("") +
    `<button type="button" id="bbMenu" aria-label="Projects and more">${I.menu}<span>Projects</span></button>`;
}

let renderQueued = false;
function render({ animate = false } = {}) {
  if (state.renderHold > 0 && !animate) { renderQueued = true; return; }
  renderQueued = false;
  renderSidebar();
  renderView(animate);
  renderDetail();
}

// ------------------------------------------------------------------ toasts
function toast(text, { action, onAction, error = false, ms = 5000 } = {}) {
  const el = document.createElement("div");
  el.className = "toast" + (error ? " error" : "");
  el.innerHTML = `<span>${esc(text)}</span>` + (action ? `<button type="button">${esc(action)}</button>` : "");
  const close = () => { if (!el.isConnected) return; el.classList.add("out"); setTimeout(() => el.remove(), reducedMotion() ? 0 : 250); };
  if (action) el.querySelector("button").addEventListener("click", () => { close(); onAction(); });
  $("toasts").appendChild(el);
  while ($("toasts").children.length > 3) $("toasts").firstElementChild.remove();
  setTimeout(close, ms);
}

// ------------------------------------------------------------------ task actions
async function addTask() {
  const raw = $("qaInput").value;
  if (!raw.trim()) return;
  const p = parseQuick(raw);
  if (!p.title) { toast("Add a title as well.", { error: true }); return; }
  const d = state.vm?.defaults || {};
  const body = { title: p.title, tags: [...new Set([...(d.tags || []), ...p.tags])] };
  const listId = p.list ? p.list.id : d.list_id ?? null;
  if (listId) body.list_id = listId;
  const due = p.due || d.due_date;
  if (due) body.due_date = due;
  $("qaInput").value = ""; renderQuickPreview();
  try {
    const t = await api("/tasks", { method: "POST", body: JSON.stringify(body) });
    applyTask(t);
    render();
    const li = $("view").querySelector(`.task[data-id="${t.id}"]`);
    if (li) { li.classList.add("appear"); li.scrollIntoView({ block: "nearest" }); }
    else {
      const where = t.list_id ? state.lists.get(t.list_id)?.name : "Inbox";
      toast(`Added to ${where}${t.due_date ? ", due " + dayLabel(t.due_date) : ""}.`, { action: "Open", onAction: () => openDetail(t.id) });
    }
  } catch (err) { $("qaInput").value = raw; renderQuickPreview(); handleError(err); }
}

function toggleDone(id, li) {
  const t = state.tasks.get(id);
  if (!t) return;
  const nowDone = !t.done;
  if (nowDone && li) {   // CSS plays the full animation, or only a fade with reduced motion
    li.classList.add("completing");
    li.querySelector(".check").setAttribute("aria-checked", "true");
    state.renderHold++;
    setTimeout(() => { state.renderHold--; render(); }, reducedMotion() ? 640 : 980);
  }
  saveTask(id, { done: nowDone }).then(() => {
    if (nowDone) toast(`Completed "${t.title}"`, { action: "Undo", onAction: () => saveTask(id, { done: false }) });
  }).catch(() => {});
}

async function deleteTask(id) {
  const t = state.tasks.get(id);
  if (!t) return;
  await (queues.get(id) || Promise.resolve()).catch(() => {});
  const cur = state.tasks.get(id) || t;
  try {
    await api(`/tasks/${id}?version=${cur.version}`, { method: "DELETE" });
    state.tasks.delete(id);
    if (state.openTaskId === id) closeDetail();
    render();
    toast(`Deleted "${cur.title}"`, { action: "Undo", ms: 7000, onAction: async () => {
      try { applyTask(await api(`/tasks/${id}/restore`, { method: "POST" })); render(); } catch (err) { handleError(err); }
    } });
  } catch (err) { handleError(err, id); }
}

// ------------------------------------------------------------------ detail panel
function openDetail(id) {
  state.openTaskId = id;
  const d = $("detail");
  d.classList.add("open");
  d.setAttribute("aria-hidden", "false");
  renderDetail(true);
  render();
  updateScrim();
  setTimeout(() => { if (!isMobile()) $("dTitle").focus({ preventScroll: true }); else $("dClose").focus(); }, 60);
}
function closeDetail() {
  const id = state.openTaskId;
  state.openTaskId = null;
  $("detail").classList.remove("open");
  $("detail").setAttribute("aria-hidden", "true");
  document.querySelectorAll(".task.selected").forEach((el) => el.classList.remove("selected"));
  updateScrim();
  const li = id && $("view").querySelector(`.task[data-id="${id}"] .task-open`);
  if (li && $("detail").contains(document.activeElement)) li.focus({ preventScroll: true });
}

const setVal = (el, v) => { if (document.activeElement !== el && el.value !== v) el.value = v; };
function autoGrow(el) { el.style.height = "auto"; el.style.height = el.scrollHeight + "px"; }

function renderDetail(force = false) {
  const id = state.openTaskId;
  if (!id) return;
  const t = state.tasks.get(id);
  if (!t) { closeDetail(); return; }
  const l = t.list_id ? state.lists.get(t.list_id) : null;
  const color = l ? safeColor(l.color) : DEFAULT_COLOR;
  $("detail").style.setProperty("--c", color);
  const done = $("dDone");
  done.setAttribute("aria-checked", String(t.done));
  done.innerHTML = I.tick;
  $("dProjectChip").innerHTML = `<span class="dot" style="--c:${color}"></span>${l ? (l.icon ? esc(l.icon) + " " : "") + esc(l.name) : "Inbox"}`;
  if (force) $("dTitle").value = t.title; else setVal($("dTitle"), t.title);
  autoGrow($("dTitle"));
  setVal($("dDue"), t.due_date || "");
  const sel = $("dProject");
  if (document.activeElement !== sel) {
  const lists = [...state.lists.values()].sort((a, b) => a.name.localeCompare(b.name));
  sel.innerHTML = `<option value="">Inbox</option>` + lists.map((x) => `<option value="${x.id}">${x.icon ? esc(x.icon) + " " : ""}${esc(x.name)}</option>`).join("");
  sel.value = t.list_id ? String(t.list_id) : "";
  }
  const box = $("dTagBox");
  box.querySelectorAll(".tag").forEach((n) => n.remove());
  $("dTagInput").insertAdjacentHTML("beforebegin", t.tags.map((tag) =>
    `<span class="tag">#${esc(tag)}<button type="button" data-tag="${esc(tag)}" aria-label="Remove tag ${esc(tag)}">×</button></span>`).join(""));
  if (force) $("dNotes").value = t.notes; else setVal($("dNotes"), t.notes);

  const subs = t.subtasks || [];
  const nDone = subs.filter((s) => s.done).length;
  $("dSubCount").textContent = subs.length ? `${nDone}/${subs.length}` : "";
  $("dSubBar").style.width = subs.length ? (100 * nDone / subs.length) + "%" : "0";
  const fa = document.activeElement;
  const focusedSub = fa?.closest?.("#dSubs .sub")?.dataset.sid;
  const keep = focusedSub && fa.tagName === "INPUT" ? { value: fa.value, a: fa.selectionStart, b: fa.selectionEnd } : null;
  $("dSubs").innerHTML = subs.map((s) => `<li class="sub${s.done ? " done" : ""}" data-sid="${s.id}">
      <button class="check" type="button" role="checkbox" aria-checked="${s.done}" aria-label="Done: ${esc(s.title)}">${I.tick}</button>
      <input value="${esc(s.title)}" maxlength="500" aria-label="Checklist item">
      <button class="icon-btn" type="button" data-act="del" aria-label="Remove item ${esc(s.title)}">${I.x}</button>
    </li>`).join("");
  if (focusedSub) {
    const row = $("dSubs").querySelector(`.sub[data-sid="${focusedSub}"]`);
    if (keep) { const inp = row?.querySelector("input"); if (inp) { inp.value = keep.value; inp.focus(); inp.setSelectionRange(keep.a, keep.b); } }
    else row?.querySelector(".check")?.focus();
  }
  const created = parseStamp(t.created_at), comp = t.completed_at && parseStamp(t.completed_at);
  $("dMeta").textContent = (created ? "Created " + created.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "") +
    (comp ? " · Completed " + comp.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "");
}

function saveField(changes) {
  const id = state.openTaskId;
  if (id) saveTask(id, changes).catch(() => {});
}

// ------------------------------------------------------------------ project dialog
let editingProject = null;
function openProjectDialog(list = null) {
  editingProject = list;
  $("pdTitle").textContent = list ? "Edit project" : "New project";
  $("pdSave").textContent = list ? "Save" : "Create project";
  $("pdName").value = list ? list.name : "";
  $("pdIcon").value = list?.icon || "";
  $("pdError").textContent = "";
  const color = list ? safeColor(list.color) : PALETTE[Math.floor(Math.random() * PALETTE.length)][0];
  $("pdSwatches").innerHTML = PALETTE.map(([c, name]) => `<label class="swatch" title="${name}" style="--c:${c}">
      <input type="radio" name="pdColor" value="${c}" aria-label="${name}"${c.toLowerCase() === color.toLowerCase() ? " checked" : ""}><i></i></label>`).join("");
  if (!$("pdSwatches").querySelector("input:checked")) $("pdSwatches").querySelector("input").checked = true;
  $("pdIconSuggest").innerHTML = `<button type="button" data-icon="" title="No icon" aria-label="No icon">∅</button>` +
    ICONS.map((i) => `<button type="button" data-icon="${i}" aria-label="Use ${i}">${i}</button>`).join("");
  updateProjectPreview();
  $("projectDialog").showModal();
  $("pdName").focus();
}
function updateProjectPreview() {
  const c = $("pdSwatches").querySelector("input:checked")?.value || DEFAULT_COLOR;
  const icon = $("pdIcon").value.trim();
  $("pdPreview").innerHTML = `<span class="dot" style="--c:${safeColor(c)}"></span>${icon ? `<span>${esc(icon)}</span>` : ""}<span>${esc($("pdName").value.trim() || "Project name")}</span>`;
}
async function submitProject() {
  const name = $("pdName").value.trim();
  if (!name) { $("pdError").textContent = "Give the project a name."; return; }
  const color = $("pdSwatches").querySelector("input:checked")?.value || null;
  const icon = $("pdIcon").value.trim() || null;
  try {
    let l;
    if (editingProject) {
      const cur = state.lists.get(editingProject.id) || editingProject;
      l = await api(`/lists/${cur.id}`, { method: "PATCH", body: JSON.stringify({ version: cur.version, name, color, icon }) });
    } else {
      l = await api("/lists", { method: "POST", body: JSON.stringify({ name, color, icon }) });
    }
    applyList(l);
    $("projectDialog").close();
    if (editingProject) { render(); toast(`Saved "${l.name}"`); }
    else { location.hash = "#/project/" + l.id; toast(`Created "${l.name}"`); }
  } catch (err) {
    if (err.status === 409 && err.body?.detail?.current) { applyList(err.body.detail.current); $("pdError").textContent = "This project changed on another device. Check and save again."; }
    else $("pdError").textContent = err.status === 409 ? "You already have a project with that name." : err.message;
  }
}

function confirmDialog(title, text, okLabel) {
  return new Promise((resolve) => {
    const dlg = $("confirmDialog");
    $("cdTitle").textContent = title; $("cdText").textContent = text; $("cdOk").textContent = okLabel;
    dlg.returnValue = "";
    dlg.addEventListener("close", () => resolve(dlg.returnValue === "ok"), { once: true });
    dlg.showModal();
    dlg.querySelector("button[value=cancel]").focus();
  });
}

async function deleteProject(l) {
  const n = [...state.tasks.values()].filter((t) => t.list_id === l.id).length;
  const ok = await confirmDialog(`Delete "${l.name}"?`,
    n === 1 ? "Its task will move to the Inbox. It is not deleted."
      : n ? `Its ${n} tasks (open and completed) will move to the Inbox. No tasks are deleted.`
      : "The project is empty, so no tasks are affected.", "Delete project");
  if (!ok) return;
  try {
    await api(`/lists/${l.id}`, { method: "DELETE" });
    state.lists.delete(l.id);
    location.hash = "#/inbox";
    await sync();   // pull the moved tasks (their list_id and version changed on the server)
    toast(n ? `Deleted "${l.name}". ${plural(n, "task")} moved to the Inbox.` : `Deleted "${l.name}".`);
  } catch (err) { handleError(err); }
}

// ------------------------------------------------------------------ menus / drawer
function closeMenu() { document.querySelector(".menu")?.remove(); $("projMenuBtn")?.setAttribute("aria-expanded", "false"); }
function toggleProjectMenu() {
  if (document.querySelector(".menu")) { closeMenu(); return; }
  const l = state.vm?.list; if (!l) return;
  const m = document.createElement("div");
  m.className = "menu"; m.setAttribute("role", "menu");
  m.innerHTML = `<button role="menuitem" type="button" data-act="edit">${I.edit} Rename, colour, icon</button>
    <button role="menuitem" type="button" data-act="delete" class="danger">${I.trash} Delete project</button>`;
  m.addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    closeMenu();
    if (b.dataset.act === "edit") openProjectDialog(l); else deleteProject(l);
  });
  $("viewActions").appendChild(m);
  $("projMenuBtn").setAttribute("aria-expanded", "true");
  m.querySelector("button").focus();
}
const isMobile = () => matchMedia("(max-width: 820px)").matches;
function updateScrim() { $("scrim").hidden = !($("shell").classList.contains("drawer-open") || (isMobile() && state.openTaskId)); }
function openDrawer() { $("shell").classList.add("drawer-open"); updateScrim(); $("sidebar").querySelector("a")?.focus(); }
function closeDrawer() { $("shell").classList.remove("drawer-open"); updateScrim(); }

// ------------------------------------------------------------------ login / start
function showLogin(message) {
  $("shell").classList.add("hidden");
  $("login").classList.remove("hidden");
  $("loginMsg").textContent = message || "";
  $("oauthSignIn").focus();
}

async function start() {
  if (await finishOAuth() && !state.oauth) return;
  if (!state.oauth && !state.token) return showLogin();
  try {
    const me = await api("/me");
    state.user = me.user;
    $("who").textContent = "Signed in as " + me.user;
    $("login").classList.add("hidden");
    $("shell").classList.remove("hidden");
    await sync(true);
    onRoute();
  } catch (err) {
    if (err.status !== 401) showLogin(err.message);
  }
}

// parallax: the background layers follow the pointer a little (off with reduced motion)
function setupParallax() {
  if (reducedMotion()) return;
  let raf = 0, px = 0, py = 0;
  window.addEventListener("pointermove", (e) => {
    px = (e.clientX / innerWidth) * 2 - 1; py = (e.clientY / innerHeight) * 2 - 1;
    if (!raf) raf = requestAnimationFrame(() => {
      raf = 0;
      const s = $("scene").style;
      s.setProperty("--px", px.toFixed(3)); s.setProperty("--py", py.toFixed(3));
    });
  }, { passive: true });
}

// ------------------------------------------------------------------ events
function wire() {
  $("openDrawer").innerHTML = I.menu;
  $("closeDrawer").innerHTML = I.x;
  $("newProject").innerHTML = I.plus;
  $("dClose").innerHTML = I.x;
  $("dDelete").innerHTML = I.trash;
  $("detail").hidden = false;
  if (isMobile()) $("qaInput").placeholder = "Add task: tomorrow #tag ~project";
  $("detail").setAttribute("aria-hidden", "true");

  $("loginForm").addEventListener("submit", (e) => {
    e.preventDefault();
    state.token = $("tokenInput").value.trim();
    localStorage.setItem("todoToken", state.token);
    saveOAuth(null);   // the token option replaces an OAuth sign-in on this browser
    $("tokenInput").value = "";
    start();
  });
  $("oauthSignIn").addEventListener("click", startOAuth);
  $("logout").addEventListener("click", () => {
    if (state.oauth) {   // end this sign-in on the server too (revoking the refresh token ends the whole login)
      fetch("/oauth/revoke", { method: "POST", body: new URLSearchParams({ token: state.oauth.refresh, client_id: OAUTH_CLIENT }) }).catch(() => {});
      saveOAuth(null);
    }
    localStorage.removeItem("todoToken"); state.token = ""; state.serverTime = null; closeDetail(); showLogin();
  });

  window.addEventListener("hashchange", onRoute);

  $("quickAdd").addEventListener("submit", (e) => { e.preventDefault(); addTask(); });
  $("qaInput").addEventListener("input", renderQuickPreview);
  $("qaInput").addEventListener("blur", () => setTimeout(() => { if (document.activeElement !== $("qaInput")) $("qaPreview").innerHTML = ""; }, 100));
  $("qaInput").addEventListener("focus", renderQuickPreview);

  let st;
  $("searchInput").addEventListener("input", () => {
    clearTimeout(st);
    st = setTimeout(() => {
      history.replaceState(null, "", "#/search/" + encodeURIComponent($("searchInput").value));
      state.route = parseRoute(); render();
    }, 120);
  });

  $("view").addEventListener("click", (e) => {
    const li = e.target.closest(".task"); if (!li) return;
    const id = Number(li.dataset.id);
    if (e.target.closest(".check")) toggleDone(id, li);
    else if (e.target.closest(".task-open")) { if (state.openTaskId === id) closeDetail(); else openDetail(id); }
  });
  $("view").addEventListener("toggle", (e) => {
    const d = e.target; if (!d.matches?.("details[data-key]")) return;
    if (d.open) sessionStorage.setItem(d.dataset.key, "1"); else sessionStorage.removeItem(d.dataset.key);
  }, true);

  $("viewActions").addEventListener("click", (e) => { if (e.target.closest("#projMenuBtn")) toggleProjectMenu(); });
  document.addEventListener("click", (e) => { if (!e.target.closest(".menu, #projMenuBtn")) closeMenu(); });

  $("newProject").addEventListener("click", () => openProjectDialog());
  $("projectForm").addEventListener("submit", (e) => { e.preventDefault(); submitProject(); });
  $("pdCancel").addEventListener("click", () => $("projectDialog").close());
  $("pdSwatches").addEventListener("change", updateProjectPreview);
  $("pdName").addEventListener("input", updateProjectPreview);
  $("pdIcon").addEventListener("input", updateProjectPreview);
  $("pdIconSuggest").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-icon]"); if (!b) return;
    $("pdIcon").value = b.dataset.icon; updateProjectPreview();
  });

  // mobile drawer
  $("openDrawer").addEventListener("click", openDrawer);
  $("closeDrawer").addEventListener("click", closeDrawer);
  $("bottomBar").addEventListener("click", (e) => { if (e.target.closest("#bbMenu")) openDrawer(); });
  $("scrim").addEventListener("click", () => { if ($("shell").classList.contains("drawer-open")) closeDrawer(); else closeDetail(); });

  // detail panel
  $("dClose").addEventListener("click", closeDetail);
  $("dDone").addEventListener("click", () => {
    const t = state.tasks.get(state.openTaskId); if (!t) return;
    const id = t.id;
    saveTask(id, { done: !t.done }).then(() => {
      if (!t.done) toast(`Completed "${t.title}"`, { action: "Undo", onAction: () => saveTask(id, { done: false }) });
    }).catch(() => {});
  });
  $("dDelete").addEventListener("click", () => state.openTaskId && deleteTask(state.openTaskId));
  $("dTitle").addEventListener("input", () => autoGrow($("dTitle")));
  $("dTitle").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("dTitle").blur(); } });
  $("dTitle").addEventListener("change", () => {
    const v = $("dTitle").value.replace(/\s+/g, " ").trim();
    const t = state.tasks.get(state.openTaskId);
    if (!t) return;
    if (!v) { $("dTitle").value = t.title; return; }
    if (v !== t.title) saveField({ title: v });
  });
  $("dDue").addEventListener("change", () => saveField({ due_date: $("dDue").value || null }));
  document.querySelector(".d-quick-dates").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-due]"); if (!b) return;
    const v = b.dataset.due === "" ? null : isoDate(addDays(new Date(), Number(b.dataset.due)));
    $("dDue").value = v || ""; saveField({ due_date: v });
  });
  $("dProject").addEventListener("change", () => saveField({ list_id: $("dProject").value ? Number($("dProject").value) : null }));
  let nt;
  const saveNotes = () => {
    clearTimeout(nt);
    const t = state.tasks.get(state.openTaskId);
    if (t && $("dNotes").value !== t.notes) saveTask(t.id, { notes: $("dNotes").value }, { quiet: true }).then(() => renderSidebar()).catch(() => {});
  };
  $("dNotes").addEventListener("input", () => { clearTimeout(nt); nt = setTimeout(saveNotes, 900); });
  $("dNotes").addEventListener("blur", () => { saveNotes(); render(); });

  const addTag = () => {
    const t = state.tasks.get(state.openTaskId); if (!t) return;
    const v = $("dTagInput").value.replace(/^#/, "").trim().toLowerCase();
    $("dTagInput").value = "";
    if (v && !t.tags.includes(v)) saveField({ tags: [...t.tags, v] });
  };
  $("dTagInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === "," || (e.key === " " && $("dTagInput").value.trim())) { e.preventDefault(); addTag(); }
    else if (e.key === "Backspace" && !$("dTagInput").value) {
      const t = state.tasks.get(state.openTaskId);
      if (t && t.tags.length) saveField({ tags: t.tags.slice(0, -1) });
    }
  });
  $("dTagInput").addEventListener("blur", addTag);
  $("dTagBox").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-tag]");
    if (b) { const t = state.tasks.get(state.openTaskId); if (t) saveField({ tags: t.tags.filter((x) => x !== b.dataset.tag) }); }
    else if (e.target === $("dTagBox")) $("dTagInput").focus();
  });

  $("dSubForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const v = $("dSubInput").value.trim(); if (!v || !state.openTaskId) return;
    $("dSubInput").value = "";
    subtaskCall(state.openTaskId, "", "POST", { title: v }).catch(() => {});
  });
  $("dSubs").addEventListener("click", (e) => {
    const row = e.target.closest(".sub"); if (!row) return;
    const sid = row.dataset.sid, id = state.openTaskId;
    if (e.target.closest(".check")) {
      const s = state.tasks.get(id)?.subtasks.find((x) => String(x.id) === sid);
      if (s) subtaskCall(id, "/" + sid, "PATCH", { done: !s.done }).catch(() => {});
    } else if (e.target.closest('[data-act="del"]')) subtaskCall(id, "/" + sid, "DELETE").catch(() => {});
  });
  $("dSubs").addEventListener("change", (e) => {
    const row = e.target.closest(".sub"); if (!row || e.target.tagName !== "INPUT") return;
    const v = e.target.value.trim(), id = state.openTaskId;
    const s = state.tasks.get(id)?.subtasks.find((x) => String(x.id) === row.dataset.sid);
    if (!s) return;
    if (!v) { e.target.value = s.title; return; }
    if (v !== s.title) subtaskCall(id, "/" + row.dataset.sid, "PATCH", { title: v }).catch(() => {});
  });
  $("dSubs").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.tagName === "INPUT") { e.preventDefault(); e.target.blur(); } });

  // keyboard shortcuts: n = new task, / = search, Esc = close panel/drawer/menu
  document.addEventListener("keydown", (e) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName) || document.querySelector("dialog[open]");
    if (e.key === "Escape") {
      if (document.querySelector(".menu")) { closeMenu(); $("projMenuBtn")?.focus(); return; }
      if (document.querySelector("dialog[open]")) return;
      if ($("shell").classList.contains("drawer-open")) { closeDrawer(); return; }
      if (state.openTaskId) { if (typing) document.activeElement.blur(); closeDetail(); }
      return;
    }
    if (typing || e.ctrlKey || e.metaKey || e.altKey || $("shell").classList.contains("hidden")) return;
    if (e.key === "n" || e.key === "q") { e.preventDefault(); if (state.vm?.search) location.hash = "#/inbox"; setTimeout(() => $("qaInput").focus(), 0); }
    else if (e.key === "/") { e.preventDefault(); location.hash = "#/search"; setTimeout(() => $("searchInput").focus(), 0); }
  });

  // stay in sync with other devices
  setInterval(() => { if (state.token && !document.hidden && !$("shell").classList.contains("hidden")) sync().catch(() => {}); }, 30000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden && state.serverTime) sync().catch(() => {}); });
  // at midnight "today" moves; re-render every minute so groups stay right
  let lastDay = todayISO();
  setInterval(() => { if (todayISO() !== lastDay) { lastDay = todayISO(); render(); } }, 60000);
}

wire();
setupParallax();
start();

// PWA: register the service worker (needs HTTPS, or localhost for testing).
if ("serviceWorker" in navigator && (location.protocol === "https:" || ["localhost", "127.0.0.1"].includes(location.hostname))) {
  navigator.serviceWorker.register("/sw.js").catch((e) => console.warn("service worker not registered", e));
}
