"use strict";
// The board of the kassas: the card of /stat of every kassa, live (autocash/web/kassa_site/README.md).

const LEVELS = [  // the record button: a click goes to the next one
  {name: "red", ms: 1000, label: "1 с"},
  {name: "orange", ms: 5 * 60000, label: "5 мин"},
  {name: "yellow", ms: 15 * 60000, label: "15 мин"},
  {name: "blue", ms: 30 * 60000, label: "30 мин"},
  {name: "white", ms: 60 * 60000, label: "1 ч"},
  {name: "off", ms: 0, label: "выкл"},
];
const DEFAULT_LEVEL = 1;  // orange: every 5 minutes
const MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь",
  "Ноябрь", "Декабрь"];

const state = {
  page: "rucash",  // the sidebar: rucash | content (content.js) | the tabs of Dmitry (L0_VIEWS) | accounts
  // (accounts.js) | support (support.js) | switches
  tab: "deposits",
  level: Number(localStorage.getItem("ks-level") ?? DEFAULT_LEVEL),
  from: null, to: null,  // Date (local midnight)
  timer: null, busy: false,
  pick: null, view: null,  // the calendar: the first date picked, the month shown
  sort: localStorage.getItem("ks-sort") || "activity",  // the order of the kassas (deposits)
  rows: [],
};
if (!(state.level >= 0 && state.level < LEVELS.length)) state.level = DEFAULT_LEVEL;

const $ = (id) => document.getElementById(id);
const pad = (n) => String(n).padStart(2, "0");
const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const short = (d) => `${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${String(d.getFullYear()).slice(2)}`;
const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
const today = () => midnight(new Date());
const money = (x) => Math.round(x).toLocaleString("ru-RU");

// ---- the period ------------------------------------------------------------------------------------------
// The button of a period and its calendar, for every page that has one: `s` - the state of the page {from, to: Date,
// pick: the first date picked, view: the month shown}, `changed` - called with a new period, `now` - the last day that
// can be picked. -> show(): the period on the button.
function periodPicker(button, cal, s, changed, now = today) {
  const show = () => { button.textContent = `${short(s.from)} - ${short(s.to)}`; };

  function set(from, to) {
    s.from = from; s.to = to; s.pick = null;
    cal.hidden = true;
    show();
    changed();
  }

  function pickDay(d) {
    if (!s.pick) { s.pick = d; draw(); return; }
    const a = s.pick;
    s.pick = null;
    set(a < d ? a : d, a < d ? d : a);
  }

  function draw() {
    cal.replaceChildren();
    const view = s.view;
    const head = document.createElement("div");
    head.className = "cal-head";
    const prev = Object.assign(document.createElement("button"), {type: "button", textContent: "‹"});
    const next = Object.assign(document.createElement("button"), {type: "button", textContent: "›"});
    const title = document.createElement("span");
    title.textContent = `${MONTHS[view.getMonth()]} ${view.getFullYear()}`;
    prev.onclick = () => { s.view = new Date(view.getFullYear(), view.getMonth() - 1, 1); draw(); };
    next.onclick = () => { s.view = new Date(view.getFullYear(), view.getMonth() + 1, 1); draw(); };
    head.append(prev, title, next);
    const grid = document.createElement("div");
    grid.className = "cal-grid";
    for (const wd of ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]) {
      const el = document.createElement("span");
      el.className = "wd";
      el.textContent = wd;
      grid.append(el);
    }
    const first = new Date(view.getFullYear(), view.getMonth(), 1);
    for (let i = 0; i < (first.getDay() + 6) % 7; i++) grid.append(document.createElement("span"));
    const days = new Date(view.getFullYear(), view.getMonth() + 1, 0).getDate();
    const lo = s.pick ?? s.from, hi = s.pick ?? s.to;
    for (let day = 1; day <= days; day++) {
      const d = new Date(view.getFullYear(), view.getMonth(), day);
      const b = Object.assign(document.createElement("button"), {type: "button", textContent: String(day)});
      if (d > now()) b.disabled = true;
      if (+d === +lo || +d === +hi) b.classList.add("edge");
      else if (d > lo && d < hi) b.classList.add("in");
      if (+d === +now()) b.classList.add("today");
      b.onclick = () => pickDay(d);
      grid.append(b);
    }
    const foot = document.createElement("div");
    foot.className = "cal-foot";
    const hint = document.createElement("span");
    hint.textContent = s.pick ? "Выберите вторую дату" : "Выберите первую дату";
    const last = Object.assign(document.createElement("button"), {type: "button", textContent: "Сегодня"});
    last.onclick = () => { set(now(), now()); };
    foot.append(hint, last);
    cal.append(head, grid, foot);
  }

  button.onclick = (e) => {
    e.stopPropagation();
    cal.hidden = !cal.hidden;
    if (!cal.hidden && s.to) { s.pick = null; s.view = new Date(s.to.getFullYear(), s.to.getMonth(), 1); draw(); }
  };
  cal.onclick = (e) => e.stopPropagation();
  document.addEventListener("click", () => { cal.hidden = true; s.pick = null; });
  return show;
}
const showPeriod = periodPicker($("period"), $("calendar"), state, () => refresh());

// ---- the record button -----------------------------------------------------------------------------------
function showLevel() {
  const lv = LEVELS[state.level];
  const rec = $("rec");
  rec.className = `rec ${lv.name}` + (lv.ms ? " on" : "");
  $("rec-label").textContent = lv.ms ? `REC · ${lv.label}` : "REC · выкл";
  rec.title = lv.ms ? `Отчёты обновляются каждые ${lv.label}. Нажмите — следующий режим` : "Обновление выключено";
}

function schedule() {
  clearInterval(state.timer);
  state.timer = null;
  const lv = LEVELS[state.level];
  if (lv.ms) state.timer = setInterval(refresh, lv.ms);
}

$("rec").onclick = () => {
  state.level = (state.level + 1) % LEVELS.length;
  localStorage.setItem("ks-level", String(state.level));
  showLevel();
  schedule();
  if (LEVELS[state.level].ms) refresh();
};

// ---- the order of the kassas (customer, 2026-12-21) ------------------------------------------------------
// activity: on above, off below (as before); the rest - one grid, on and off mixed: by the turnover, by the successful
// deposits, by «мелкочек» (the index of small deposits: 1000 / the sum of every successful one - the smaller the
// check the higher, the more of them the higher still). Withdrawals have no numbers yet: only activity.
const SORTS = [["turnover", "Оборот"], ["activity", "Активность"], ["ok", "Успешные"], ["small", "Мелкочек"]];
if (!SORTS.some(([k]) => k === state.sort)) state.sort = "activity";

function drawSort() {
  const box = $("sort");
  box.hidden = state.tab !== "deposits";
  box.replaceChildren(...SORTS.map(([key, label]) => {
    const b = Object.assign(document.createElement("button"), {type: "button", textContent: label,
      className: key === state.sort ? "on" : ""});
    b.onclick = () => {
      if (key === state.sort) return;
      state.sort = key;
      localStorage.setItem("ks-sort", key);
      drawSort();
      render(state.rows);
    };
    return b;
  }));
}

function sorted(rows) {
  const name = (r) => String(r.kassa).toLowerCase();
  const by = {
    turnover: (a, b) => b.turnover - a.turnover,
    ok: (a, b) => b.ok - a.ok || b.turnover - a.turnover,
    small: (a, b) => b.small - a.small || b.ok - a.ok,
    activity: (a, b) => (b.on - a.on) || b.turnover - a.turnover,
  }[state.tab === "deposits" ? state.sort : "activity"];
  return [...rows].sort((a, b) => by(a, b) || name(a).localeCompare(name(b)));
}

// ---- the address: real paths /autocash/web/<page>/<…> (customer, 2026-12-21) -------------------------------
// /autocash/web/rucash/deposits | /autocash/web/rucash/withdrawals | /autocash/web/accounts[/<TGID>]
// | /autocash/web/support[/failcheck[/<id>]] | /autocash/web/switches | /autocash/web/content
// | /autocash/web/tickets, templates, kassas, database, afterburner: the tabs of Dmitry
const BASE = ["autocash", "web"];
const SHOWN = {autocash: "Autocash"};  // the word in the head bar
const TABS = ["deposits", "withdrawals"];
const L0_VIEWS = {tickets: "converter", templates: "templates", kassas: "kassa", database: "knowledge",
  afterburner: "afterburner"};  // the page -> the view of his program (l0/l0.js)
const PLAIN = ["support", "switches", "content", "changelog", ...Object.keys(L0_VIEWS)];  // the address is the name of the page

// The sections open for the one signed in (D-WEB-11); the server checks every request by itself.
const OPEN = (document.body.dataset.open ?? "rucash accounts commands").split(" ").filter(Boolean);
if (document.body.dataset.open === undefined) OPEN.push(...PLAIN);  // a page of the server of before
const BOSS = (document.body.dataset.boss ?? "1") === "1";

function parsePath() {
  const route = askedPath();
  if (OPEN.includes(route.page)) return route;
  const page = OPEN.find((p) => p !== "commands");  // the first section he has
  return page === "rucash" || !page ? {page: "rucash", tab: "deposits"} : page === "accounts" ? {page, account: null} : {page};
}

function askedPath() {
  const old = location.hash.match(/^#accounts(?:\/(\d+))?/);  // the links of before (#accounts/<TGID>)
  if (old) return {page: "accounts", account: old[1] || null};
  const parts = location.pathname.split("/").filter(Boolean);
  if (parts[0] === BASE[0] && parts[1] === BASE[1]) {
    if (parts[2] === "accounts") return {page: "accounts", account: /^(\d+|access)$/.test(parts[3] || "") ? parts[3] : null};
    if (parts[2] === "rucash") return {page: "rucash", tab: TABS.includes(parts[3]) ? parts[3] : "deposits"};
    if (parts[2] === "support" && parts[3] === "failcheck") {
      return {page: "support", sub: "failcheck", id: /^\d{1,12}$/.test(parts[4] || "") ? parts[4] : null};
    }
    if (PLAIN.includes(parts[2])) return {page: parts[2]};
  }
  return {page: "rucash", tab: "deposits"};
}

function pathOf(route) {
  if (route.page === "accounts") return `/${BASE.join("/")}/accounts` + (route.account ? `/${route.account}` : "");
  if (route.sub) return `/${BASE.join("/")}/${route.page}/${route.sub}` + (route.id ? `/${route.id}` : "");
  if (PLAIN.includes(route.page)) return `/${BASE.join("/")}/${route.page}`;
  return `/${BASE.join("/")}/rucash/${route.tab || state.tab}`;
}

// The address in the common head bar: every word a link to its page; autocash and web lead nowhere yet.
function crumbs(route) {
  const box = $("crumbs");
  const words = [...BASE, route.page];
  if (route.page === "rucash") words.push(route.tab || state.tab);
  if (route.page === "accounts" && route.account) words.push(route.account);
  if (route.sub) words.push(route.sub);
  if (route.id) words.push(route.id);
  const targets = [null, null, route.page === "rucash" ? {page: "rucash", tab: "deposits"} : {page: route.page},
    route.sub ? {page: route.page, sub: route.sub} : route, route];
  box.replaceChildren();
  words.forEach((word, i) => {
    box.append(Object.assign(document.createElement("span"), {className: "crumb-sep", textContent: "/"}));
    const b = Object.assign(document.createElement("button"), {type: "button", className: "crumb",
      textContent: i === 0 ? SHOWN[word] || word : word});
    if (i === words.length - 1) b.classList.add("here");
    const to = targets[i];
    b.onclick = () => { if (to) go(to); };
    box.append(b);
  });
}

function go(route, replace = false) {
  const path = pathOf(route);
  if (path !== location.pathname || location.hash) history[replace ? "replaceState" : "pushState"](null, "", path);
  show(route);
}

function show(route) {
  state.page = route.page;
  state.sub = route.sub || null;  // support: null («Итоги дня») | failcheck (failcheck.js)
  for (const b of document.querySelectorAll(".nav1-item")) b.classList.toggle("active", b.dataset.page === route.page);
  $("page-rucash").hidden = route.page !== "rucash";
  $("page-accounts").hidden = route.page !== "accounts";
  $("page-support").hidden = route.page !== "support" || Boolean(route.sub);
  $("page-failcheck").hidden = route.sub !== "failcheck";
  for (const b of document.querySelectorAll("#nav2-support .nav2-item")) b.classList.toggle("active", b.dataset.sub === (route.sub || ""));
  $("page-switches").hidden = route.page !== "switches";
  $("page-content").hidden = route.page !== "content";
  $("page-changelog").hidden = route.page !== "changelog";
  $("page-l0").hidden = !(route.page in L0_VIEWS);
  const wide = route.page === "content" || route.page === "changelog" || route.page in L0_VIEWS;  // one column of the menu, the rest is the page
  document.body.classList.toggle("wide", wide);
  $("nav2").hidden = wide;
  $("nav2-switches").hidden = route.page !== "switches";
  $("nav2-support").hidden = route.page !== "support";
  $("nav2-rucash").hidden = route.page !== "rucash";  // the second level of the sidebar: the tabs of the page
  $("acc-list").hidden = route.page !== "accounts";
  crumbs(route);
  if (route.page === "rucash") {
    const changed = route.tab !== state.tab;
    state.tab = route.tab;
    for (const t of document.querySelectorAll(".tab")) t.classList.toggle("active", t.dataset.tab === state.tab);
    if (changed) { document.querySelectorAll("#page-rucash .card").forEach((c) => c.remove()); state.rows = []; }
    drawSort();
    refresh();
  } else if (route.page in L0_VIEWS) {
    l0Show(L0_VIEWS[route.page]);
  } else if (route.page === "content") {
    window.Content?.show();
  } else if (route.page === "changelog") {
    window.Changelog?.show();
  } else if (route.page === "support") {
    if (route.sub) window.Failcheck?.show(route.id || null); else window.Support?.show();
  } else if (route.page === "switches") {
    loadSwitches();
  } else if (window.Accounts) {
    window.Accounts.show(route.account);
  }
}

for (const tab of document.querySelectorAll(".tab")) tab.onclick = () => go({page: "rucash", tab: tab.dataset.tab});
for (const b of document.querySelectorAll("#nav2-support .nav2-item")) {
  b.onclick = () => go(b.dataset.sub ? {page: "support", sub: b.dataset.sub} : {page: "support"});
}
for (const b of document.querySelectorAll(".nav1-item")) {
  b.onclick = () => go(b.dataset.page === "accounts" ? {page: "accounts", account: window.Accounts?.current() || null}
    : b.dataset.page === "rucash" ? {page: "rucash", tab: state.tab} : {page: b.dataset.page});
}
window.addEventListener("popstate", () => show(parsePath()));
window.App = {go, crumbs, boss: BOSS};

// ---- the tabs of Dmitry (l0.py, D-WEB-5): one frame for all of them, made at the first visit and kept -------------
const l0 = {api: null, view: null};

function l0Show(view) {
  l0.view = view;
  if (l0.api) { l0.api.show(view); return; }
  if ($("page-l0").firstChild) return;  // it is loading: l0Ready shows the view
  $("page-l0").append(Object.assign(document.createElement("iframe"), {src: "/l0/", title: "Web L0"}));
}
window.App.l0Ready = (api) => {
  l0.api = api;
  api.theme(document.documentElement.dataset.theme);
  api.show(l0.view);
};
window.App.l0View = (view) => {  // his program opened another view by itself
  const page = Object.keys(L0_VIEWS).find((p) => L0_VIEWS[p] === view);
  if (!(state.page in L0_VIEWS) || !page || page === state.page) return;
  if (OPEN.includes(page)) { l0.view = view; go({page}); } else l0.api?.show(L0_VIEWS[state.page]);  // closed for him
};

// ---- the themes ------------------------------------------------------------------------------------------
// Those of Dmitry (WEB 3.2) and the last - the look of the site before 2026-12-24; the colours: style.css.
const THEMES = [
  ["main", "Main"], ["blue", "Standart"], ["amoled", "Standart Dark"], ["reddy", "Reddy Style"], ["green", "Emerald"],
  ["blackred", "Ruby"], ["red", "Rage mode"], ["white", "Imperial"], ["lightneutral", "Imperial Blue"], ["pink", "Sakura"],
  ["nord", "Nordic"], ["cyan", "Sea Dark"], ["teal", "Sea Light"], ["lightblue", "Lightsky"], ["lightgreen", "Hazy Fresh"],
  ["black", "Sunless Hole"], ["amber", "Amber"], ["yellow", "Creepy"], ["purple", "Indigo"],
  ["classic", "Classic"]];

function setTheme(name) {
  if (!THEMES.some(([t]) => t === name)) name = "main";  // the themes of before are gone
  document.documentElement.dataset.theme = name;
  localStorage.setItem("ks-theme", name);
  for (const b of document.querySelectorAll("#themes-menu button")) b.classList.toggle("on", b.dataset.theme === name);
  l0.api?.theme(name);
}
window.App.theme = setTheme;

(() => {
  const menu = $("themes-menu");
  for (const [name, label] of THEMES) {
    const b = Object.assign(document.createElement("button"), {type: "button", textContent: label});
    b.dataset.theme = name;
    b.onclick = () => { setTheme(name); menu.hidden = true; };
    menu.append(b);
  }
  $("themes").onclick = (e) => { e.stopPropagation(); menu.hidden = !menu.hidden; };
  menu.onclick = (e) => e.stopPropagation();
  document.addEventListener("click", () => { menu.hidden = true; });
  setTheme(localStorage.getItem("ks-theme"));
})();

// ---- the tab of the switches: the registry of Autocash (D-WEB-4, D-CORE-1) ---------------------------------
const SWITCHES_EVERY_MS = 10000;  // a command in Telegram shows here without a reload
let switchesTimer = null;

function switchedBy(by) {
  if (!by) return "—";
  return by.startsWith("site:") ? `сайт (${by.slice(5)})` : by;
}

function switchesError(text) {
  $("switches-error").textContent = text;
  $("switches-error").hidden = !text;
}

function drawSwitches(rows) {  // the server sends them sorted by title
  $("switches-rows").replaceChildren(...rows.map((r) => {
    const tr = document.createElement("tr");
    const cell = (text, cls) => Object.assign(document.createElement("td"), {textContent: text, className: cls || ""});
    const toggle = document.createElement("label");
    toggle.className = r.site ? "switch" : "switch disabled";
    toggle.title = r.site ? (r.on ? "Выключить" : "Включить") : "С сайта не меняется";
    const input = Object.assign(document.createElement("input"), {type: "checkbox", checked: r.on, disabled: !r.site});
    input.setAttribute("aria-label", r.title);
    input.onchange = () => flipSwitch(r, input);
    toggle.append(input, Object.assign(document.createElement("span"), {className: "slider"}));
    const act = document.createElement("td");
    act.append(toggle);
    tr.append(cell(r.title), cell(r.command ? `${r.command} on|off` : "—", "mono"),
      cell(r.on ? "включено" : "выключено", r.on ? "on" : "off"), cell(r.since, "mono"), cell(switchedBy(r.by)), act);
    return tr;
  }));
}

async function loadSwitches() {
  clearTimeout(switchesTimer);
  if (state.page !== "switches") return;
  try {
    const res = await fetch("/api/switches", {credentials: "same-origin", cache: "no-store"});
    if (res.status === 401) { location.reload(); return; }
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Ошибка");
    switchesError("");
    drawSwitches(data.rows);
    $("switches-at").textContent = `на ${data.updated} МСК`;
  } catch (e) {
    switchesError(e.message === "Failed to fetch" ? "Нет связи с сервером" : e.message);
  }
  switchesTimer = setTimeout(loadSwitches, SWITCHES_EVERY_MS);
}

async function flipSwitch(row, input) {
  input.disabled = true;
  let failed = "";
  try {
    const res = await fetch("/api/switch", {method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify({name: row.name, on: !row.on})});
    if (res.status === 401) { location.reload(); return; }
    const data = await res.json();
    if (!res.ok) failed = data.error || "Ошибка";
  } catch (e) {
    failed = "Нет связи с сервером";
  }
  await loadSwitches();  // the truth of the database, whatever the answer was
  if (failed) switchesError(failed);
}
$("switches-refresh").onclick = loadSwitches;

// ---- the counter of the day (D-WEB-4) ----------------------------------------------------------------------
function showCounter(c) {
  const el = $("counter");
  el.hidden = !c;
  if (!c) return;
  const n = (x) => Number(x).toLocaleString("ru-RU");
  const b = (x) => Object.assign(document.createElement("b"), {textContent: n(x)});
  el.replaceChildren("Сегодня: депозитов ", b(c.deposits), ` (успешных ${n(c.success)} · отклонённых ${n(c.rejected)}` +
    ` · в работе ${n(c.in_work)})  ·  выводов `, b(c.withdrawals));
}

// ---- the cards -------------------------------------------------------------------------------------------
const cards = new Map();  // kassa -> element

function card(row) {
  let el = cards.get(row.kassa);
  if (!el || !el.isConnected) {
    el = document.createElement("article");
    el.className = "card";
    cards.set(row.kassa, el);
  }
  el.classList.toggle("on", row.on);
  const h = document.createElement("h3");
  const name = document.createElement("span");
  name.textContent = row.kassa;
  h.append(name);
  el.classList.toggle("off", !row.on);
  if (state.tab === "deposits") {
    const turn = document.createElement("span");
    turn.className = "turn";
    turn.textContent = state.sort === "ok" ? `${row.ok} усп.` : state.sort === "small"
      ? `индекс ${row.small.toLocaleString("ru-RU")}` : money(row.turnover);
    turn.title = {ok: "Успешных депозитов", small: "Мелкочек: сумма 1000 / чек по успешным депозитам"}[state.sort]
      || "Оборот, ₽";
    h.append(turn);
  }
  const body = [h];
  if (!row.lines.length) {
    const none = document.createElement("div");
    none.className = "none";
    none.textContent = state.tab === "withdrawals" ? (row.on ? "Есть заявки за 30 минут" : "Заявок за 30 минут нет")
      : "Заявок за период нет.";
    body.push(none);
  }
  for (const line of row.lines) {
    const i = line.indexOf(":");
    const r = document.createElement("div");
    r.className = "row";
    if (i < 0) { r.textContent = line; body.push(r); continue; }
    const k = Object.assign(document.createElement("span"), {className: "k", textContent: line.slice(0, i)});
    const v = Object.assign(document.createElement("span"), {className: "v", textContent: line.slice(i + 1).trim()});
    r.append(k, v);
    body.push(r);
  }
  el.replaceChildren(...body);
  return el;
}

// The big number is a drum counter. It spins up when the real balance (deposits - withdrawals) passes the highest
// number shown for this period; a withdrawal does not spin it: it holds until the deposits make up for it
// (customer, 2026-12-15: it was 10k, a withdrawal of 5k and a deposit of 2k came - the number stays until the deposits
// have given the 5k back and go on). A new period (or the first answer) sets the real number.
const odo = Odometer.create($("balance-num"));
const hold = {key: null, shown: null};

function showBalance(b) {
  if (!b) return;
  const net = Math.round(b.net);
  const todo = Odometer.holdNext(hold, `${iso(state.from)}|${iso(state.to)}`, net);
  if (todo.set) odo.set(Math.abs(net), {spin: todo.spin, minus: net < 0});
  const held = net < hold.shown;
  $("balance-num").classList.toggle("minus", hold.shown < 0);
  const note = $("balance-hold");
  note.hidden = !held;
  if (held) note.textContent = `Удерживается: выводы ещё не отыграны · фактически ${money(net)} ₽ (до пика ${money(hold.shown - net)} ₽)`;
  $("balance-label").textContent = `Депозиты − Выводы · ${$("period").textContent}`;
  const parts = $("balance-parts");
  const dep = Object.assign(document.createElement("b"), {textContent: `${money(b.deposits)} ₽`});
  const out = Object.assign(document.createElement("b"), {textContent: `${money(b.withdrawals)} ₽`});
  parts.replaceChildren("Депозиты ", dep, "  −  Выводы ", out, ` (${b.withdrawals_count.toLocaleString("ru-RU")} выплат)`);
}

function render(rows) {
  state.rows = rows;
  rows = sorted(rows);
  // FLIP: remember where every card was, put the cards in their new places, then glide them there.
  const before = new Map();
  for (const [kassa, el] of cards) if (el.isConnected) before.set(kassa, el.getBoundingClientRect());
  const grouped = state.tab !== "deposits" || state.sort === "activity";
  const on = grouped ? rows.filter((r) => r.on) : rows, off = grouped ? rows.filter((r) => !r.on) : [];
  $("on").replaceChildren(...on.map(card));
  $("off").replaceChildren(...off.map(card));
  $("on-title").hidden = !grouped || !on.length;
  $("off-title").hidden = !off.length;
  for (const row of rows) {
    const el = cards.get(row.kassa), was = before.get(row.kassa);
    if (!was) continue;
    const now = el.getBoundingClientRect();
    const dx = was.left - now.left, dy = was.top - now.top;
    if (!dx && !dy) continue;
    el.style.transition = "none";
    el.style.transform = `translate(${dx}px, ${dy}px)`;
    requestAnimationFrame(() => {
      el.style.transition = "transform 600ms cubic-bezier(.2, .8, .2, 1)";
      el.style.transform = "";
    });
  }
}

async function refresh() {
  if (state.busy || state.page !== "rucash" || !OPEN.includes("rucash")) return;
  state.busy = true;
  try {
    const q = new URLSearchParams({tab: state.tab});
    if (state.from) { q.set("from", iso(state.from)); q.set("to", iso(state.to)); }
    const res = await fetch(`/api/board?${q}`, {credentials: "same-origin", cache: "no-store"});
    if (res.status === 401) { location.reload(); return; }
    const data = await res.json();
    if (!res.ok) { $("error").textContent = data.error || "Ошибка"; $("error").hidden = false; return; }
    $("error").hidden = true;
    showCounter(data.counter);
    if (!state.from) {  // the first answer: the day of the server (MSK)
      state.from = state.to = new Date(`${data.today}T00:00`);
      showPeriod();
    }
    render(data.rows);
    showBalance(data.balance);
    $("updated").textContent = data.updated;
  } catch (e) {
    $("error").textContent = "Нет связи с сервером";
    $("error").hidden = false;
  } finally {
    state.busy = false;
  }
}

// ---- the mark of the sync: the changes of Accounts that wait for a restart of Autocash -----------------------
// Green «Синхронизировано»: a double click asks «Перезагрузить Autocash?»; red «Не синхронизировано» (a role waits):
// a click restarts at once, like /rac. The restart is a request the module web_site takes within seconds.
const SYNC_EVERY_MS = 5000;
const RESTART_WAIT_MS = 180000;  // «Перезапуск…» at most this long
const sync = {data: null, restarting: 0, timer: null};

function drawSync() {
  const b = $("sync");
  const d = sync.data;
  const restarting = sync.restarting && Date.now() - sync.restarting < RESTART_WAIT_MS;
  let cls = "sync", text = "…", title = "Нет связи с сервером";
  if (restarting || (d && d.restarting)) {
    cls += " wait"; text = "Перезапуск…"; title = "Autocash перезапускается";
  } else if (d && d.synced) {
    cls += " good"; text = "Синхронизировано"; title = "Изменения применены. Двойной клик — перезагрузить Autocash";
  } else if (d) {
    cls += " bad"; text = "Не синхронизировано";
    title = `Ждут перезапуска Autocash: ${d.pending}. Клик — перезапустить`;
  }
  if (!BOSS) title = "Состояние Autocash";  // only admin and dev restart it
  b.className = cls;
  b.textContent = text;
  b.title = title;
}

async function loadSync() {
  clearTimeout(sync.timer);
  try {
    const res = await fetch("/api/sync", {credentials: "same-origin", cache: "no-store"});
    if (res.status === 401) { location.reload(); return; }
    if (res.ok) sync.data = await res.json();
    if (sync.restarting && sync.data && sync.data.synced && !sync.data.restarting
      && Date.now() - sync.restarting > 15000) sync.restarting = 0;  // taken and applied
  } catch (e) {
    sync.data = null;
  }
  drawSync();
  sync.timer = setTimeout(loadSync, SYNC_EVERY_MS);
}

async function restartAutocash() {
  try {
    const res = await fetch("/api/restart", {method: "POST", credentials: "same-origin", cache: "no-store",
      headers: {"Content-Type": "application/json"}, body: "{}"});
    if (res.status === 401) { location.reload(); return; }
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Ошибка");
    sync.data = data;
    sync.restarting = Date.now();
  } catch (e) {
    alert(`Не перезапустился: ${e.message}`);
  }
  drawSync();
}

// A notice in the corner: {bad, ms (0 - until it is closed), action: {label, run}}; -> {close, set(text)}
function toast(text, {bad = false, ms = 2200, action = null} = {}) {
  const box = document.createElement("div"), body = document.createElement("span");
  box.className = `toast${bad ? " bad" : ""}`;
  box.setAttribute("role", bad ? "alert" : "status");
  body.className = "toast-text";
  body.textContent = text;
  box.append(body);
  const close = () => box.remove();
  const button = (label, name, run) => {
    const b = Object.assign(document.createElement("button"), {type: "button", textContent: label, onclick: () => { close(); run?.(); }});
    if (name) b.setAttribute("aria-label", name);
    box.append(b);
  };
  if (action) button(action.label, "", action.run);
  if (!ms) button("×", "Закрыть", null);
  $("toasts").append(box);
  while ($("toasts").childElementCount > 3) $("toasts").firstElementChild.remove();
  if (ms) setTimeout(close, ms);
  return {close, set: (t) => { body.textContent = t; }};
}

function ask(text, yes) {
  const back = $("dialog");
  $("dialog-text").textContent = text;
  back.hidden = false;
  $("dialog-yes").focus();
  const close = () => { back.hidden = true; document.removeEventListener("keydown", key); };
  const key = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", key);
  $("dialog-yes").onclick = () => { close(); yes(); };
  $("dialog-no").onclick = close;
  back.onclick = (e) => { if (e.target === back) close(); };
}

$("sync").onclick = () => {
  if (BOSS && sync.data && !sync.data.synced && !sync.restarting && !sync.data.restarting) restartAutocash();
};
$("sync").ondblclick = () => {
  if (BOSS && sync.data && sync.data.synced && !sync.restarting && !sync.data.restarting) {
    ask("Перезагрузить Autocash?", restartAutocash);
  }
};
window.App.sync = loadSync;

// ---- ⚙ -> «Перезапустить сайт» (D-WEB-15): only admin and dev have the button --------------------------------
const SITE_WAIT_MS = 120000;  // web_site starts the site at most once a minute

async function siteRun(method) {
  const res = await fetch("/api/site/restart", {method, credentials: "same-origin", cache: "no-store",
    ...(method === "POST" ? {headers: {"Content-Type": "application/json"}, body: "{}"} : {})});
  if (res.status === 401) { location.reload(); return null; }
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Ошибка");
  return data.run;
}

async function restartSite() {
  const b = $("site-restart"), error = $("site-restart-error");
  const show = (text) => { error.textContent = text; error.hidden = !text; };
  const free = () => { b.disabled = false; b.textContent = "Перезапустить сайт"; };
  show("");
  b.disabled = true;
  b.textContent = "Перезапускаю…";
  let old;
  try {
    old = await siteRun("POST");
  } catch (e) {
    show(`Не перезапустился: ${e.message}`);
    free();
    return;
  }
  if (!old) return;
  for (const end = Date.now() + SITE_WAIT_MS; Date.now() < end;) {
    await new Promise((done) => setTimeout(done, 1500));
    try {
      const now = await siteRun("GET");
      if (!now) return;
      if (now !== old) { location.reload(); return; }
    } catch (e) { /* the site is down for now */ }
  }
  show("Сайт не ответил за 2 минуты. Обновите страницу позже");
  free();
}

if ($("site-restart")) {
  $("site-restart").onclick = () => ask("Перезапустить сайт? Страница обновится, несохранённое пропадёт", restartSite);
}
loadSync();

$("period").textContent = "…";
showLevel();
schedule();
window.addEventListener("load", () => go(parsePath(), true));
