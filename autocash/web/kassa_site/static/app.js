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
  tab: "deposits",
  level: Number(localStorage.getItem("ks-level") ?? DEFAULT_LEVEL),
  from: null, to: null,  // Date (local midnight)
  timer: null, busy: false,
  pick: null, view: null,  // the calendar: the first date picked, the month shown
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
function showPeriod() {
  $("period").textContent = `${short(state.from)} - ${short(state.to)}`;
}

function drawCalendar() {
  const cal = $("calendar");
  cal.replaceChildren();
  const view = state.view;
  const head = document.createElement("div");
  head.className = "cal-head";
  const prev = Object.assign(document.createElement("button"), {type: "button", textContent: "‹"});
  const next = Object.assign(document.createElement("button"), {type: "button", textContent: "›"});
  const title = document.createElement("span");
  title.textContent = `${MONTHS[view.getMonth()]} ${view.getFullYear()}`;
  prev.onclick = () => { state.view = new Date(view.getFullYear(), view.getMonth() - 1, 1); drawCalendar(); };
  next.onclick = () => { state.view = new Date(view.getFullYear(), view.getMonth() + 1, 1); drawCalendar(); };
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
  const lo = state.pick ?? state.from, hi = state.pick ?? state.to;
  for (let day = 1; day <= days; day++) {
    const d = new Date(view.getFullYear(), view.getMonth(), day);
    const b = Object.assign(document.createElement("button"), {type: "button", textContent: String(day)});
    if (d > today()) b.disabled = true;
    if (+d === +lo || +d === +hi) b.classList.add("edge");
    else if (d > lo && d < hi) b.classList.add("in");
    if (+d === +today()) b.classList.add("today");
    b.onclick = () => pickDay(d);
    grid.append(b);
  }
  const foot = document.createElement("div");
  foot.className = "cal-foot";
  const hint = document.createElement("span");
  hint.textContent = state.pick ? "Выберите вторую дату" : "Выберите первую дату";
  const now = Object.assign(document.createElement("button"), {type: "button", textContent: "Сегодня"});
  now.onclick = () => { setPeriod(today(), today()); };
  foot.append(hint, now);
  cal.append(head, grid, foot);
}

function pickDay(d) {
  if (!state.pick) { state.pick = d; drawCalendar(); return; }
  const a = state.pick;
  state.pick = null;
  setPeriod(a < d ? a : d, a < d ? d : a);
}

function setPeriod(from, to) {
  state.from = from; state.to = to; state.pick = null;
  $("calendar").hidden = true;
  showPeriod();
  refresh();
}

$("period").onclick = (e) => {
  e.stopPropagation();
  const cal = $("calendar");
  cal.hidden = !cal.hidden;
  if (!cal.hidden && state.to) { state.pick = null; state.view = new Date(state.to.getFullYear(), state.to.getMonth(), 1); drawCalendar(); }
};
$("calendar").onclick = (e) => e.stopPropagation();
document.addEventListener("click", () => { $("calendar").hidden = true; state.pick = null; });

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

// ---- the tabs --------------------------------------------------------------------------------------------
function showTab() {
  const sw = state.tab === "switches";
  $("board").hidden = sw;
  document.querySelector(".balance").hidden = sw;
  $("switches").hidden = !sw;
  document.querySelector(".period").hidden = sw;
}

for (const tab of document.querySelectorAll(".tab")) {
  tab.onclick = () => {
    state.tab = tab.dataset.tab;
    for (const t of document.querySelectorAll(".tab")) t.classList.toggle("active", t === tab);
    document.querySelectorAll(".card").forEach((c) => c.remove());
    showTab();
    refresh();
  };
}

// ---- the switches (the registry of Autocash, D-WEB-3) -----------------------------------------------------
function who(by) {
  if (!by) return "—";
  return by.startsWith("site:") ? `сайт (${by.slice(5)})` : by;
}

function drawSwitches(rows) {
  const body = $("switches-rows");
  body.replaceChildren(...rows.map((r) => {
    const tr = document.createElement("tr");
    const cell = (text, cls) => Object.assign(document.createElement("td"), {textContent: text, className: cls || ""});
    const state_ = cell(r.on ? "включено" : "выключено", r.on ? "on" : "off");
    const act = document.createElement("td");
    const b = Object.assign(document.createElement("button"), {type: "button", className: "toggle",
      textContent: r.on ? "Выключить" : "Включить"});
    if (!r.site) { b.disabled = true; b.title = "С сайта не меняется"; }
    b.onclick = () => toggle(r, b);
    act.append(b);
    tr.append(cell(r.title), cell(`${r.command} on|off`, "mono"), state_, cell(r.since, "mono"), cell(who(r.by)), act);
    return tr;
  }));
}

async function toggle(row, button) {
  button.disabled = true;
  try {
    const res = await fetch("/api/switch", {method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify({name: row.name, on: !row.on})});
    if (res.status === 401) { location.reload(); return; }
    const data = await res.json();
    if (!res.ok) { $("error").textContent = data.error || "Ошибка"; $("error").hidden = false; }
  } catch (e) {
    $("error").textContent = "Нет связи с сервером";
    $("error").hidden = false;
  }
  state.busy = false;
  refresh();
}

// ---- the counter of the day (D-WEB-3) ----------------------------------------------------------------------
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
  if (state.tab === "deposits") {
    const turn = document.createElement("span");
    turn.className = "turn";
    turn.textContent = money(row.turnover);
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
  // FLIP: remember where every card was, put the cards in their new places, then glide them there.
  const before = new Map();
  for (const [kassa, el] of cards) if (el.isConnected) before.set(kassa, el.getBoundingClientRect());
  const on = rows.filter((r) => r.on), off = rows.filter((r) => !r.on);
  $("on").replaceChildren(...on.map(card));
  $("off").replaceChildren(...off.map(card));
  $("on-title").hidden = !on.length;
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
  if (state.busy) return;
  state.busy = true;
  try {
    if (state.tab === "switches") {
      const res = await fetch("/api/switches", {credentials: "same-origin", cache: "no-store"});
      if (res.status === 401) { location.reload(); return; }
      const data = await res.json();
      if (!res.ok) { $("error").textContent = data.error || "Ошибка"; $("error").hidden = false; return; }
      $("error").hidden = true;
      drawSwitches(data.rows);
      $("updated").textContent = data.updated;
      return;
    }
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

$("period").textContent = "…";
showLevel();
schedule();
refresh();
