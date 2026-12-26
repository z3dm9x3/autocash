"use strict";
// Support -> Failcheck (D-WEB-16): the failchecks of Cashcard - the list, a card, the numbers. A change made here shows
// under the card in Telegram within seconds, and the other way round.
window.Failcheck = (() => {
  const EVERY_MS = 15000;
  const STATES = {new: ["🕐", "Не выбрано"], chosen: ["🕊️", "Выбрано"], done: ["✅", "Финализировано"], refused: ["❌", "Отмена"]};
  const KINDS = {freebet: "Фрибет", freespin: "Фриспин"};
  const ACTION = {new: "new", chosen: "chosen", done: "done", refused: "refuse"};  // the state picked -> the action
  const SIZES = [["all", "Все"], ["small", "До 1000"], ["big", "Больше 1000"]];
  const SPANS = [["all", "Всё"], ["day", "День"], ["week", "Неделя"], ["month", "Месяц"]];
  const s = {view: "list", states: new Set(), size: "all", span: "all", custom: false,
    today: null, first: null, list: null, stats: null, card: null, id: null, seq: 0, timer: null, menu: null, busy: new Set()};

  const per = {from: null, to: null, pick: null, view: null};  // the period and its calendar

  const el = (tag, cls = "", text = null, more = {}) => {
    const node = Object.assign(document.createElement(tag), more);
    if (cls) node.className = cls;
    if (text !== null) node.textContent = text;
    return node;
  };
  const rub = (x) => (x === null || x === undefined ? "—" : x.toLocaleString("ru-RU", {minimumFractionDigits: x % 1 ? 2 : 0, maximumFractionDigits: 2}));
  const dayOf = (text) => new Date(`${text}T00:00`);
  const plural = (n, one, few, many) => {
    const d = n % 100, u = n % 10;
    return d > 10 && d < 15 ? many : u === 1 ? one : u > 1 && u < 5 ? few : many;
  };

  async function call(path, body) {
    let res;
    try {
      res = await fetch(path, {credentials: "same-origin", cache: "no-store", ...(body && {method: "POST",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)})});
    } catch { throw new Error("Нет связи с сервером"); }
    if (res.status === 401) { location.reload(); return new Promise(() => {}); }
    const data = await res.json().catch(() => ({error: "Сервер ответил ошибкой"}));
    if (!res.ok) throw Object.assign(new Error(data.error || "Ошибка"), {status: res.status});
    return data;
  }
  const fault = (text) => { $("fc-error").textContent = text; $("fc-error").hidden = !text; };

  // ---- a change -------------------------------------------------------------------------------------------------
  async function act(row, action, undo = true) {
    if (s.busy.has(row.id)) return;
    s.busy.add(row.id);
    try {
      const {row: now} = await call(`/api/failcheck/${row.id}`, {action, state: row.state, kind: row.kind});
      if (undo && (now.state === "done" || now.state === "refused") && now.state !== row.state) {
        toast(`${STATES[now.state][0]} ${now.mel_id || "Сбойчек"} · ${rub(now.amount)}`, {ms: 6000,
          action: {label: "Вернуть", run: () => act(now, "back", false)}});
      }
    } catch (e) { toast(e.message, {bad: true, ms: 5000}); }
    s.busy.delete(row.id);
    await load(true);  // the truth of the database, whatever the answer was
  }

  // ---- the menu of the status -----------------------------------------------------------------------------------
  function closeMenu(focus = false) {
    if (!s.menu) return;
    s.menu.box.remove();
    s.menu.button.setAttribute("aria-expanded", "false");
    if (focus) s.menu.button.focus();
    s.menu = null;
  }
  function openMenu(row, button) {
    closeMenu();
    const box = el("div", "fc-menu");
    box.setAttribute("role", "menu");
    for (const [state, [emoji, word]] of Object.entries(STATES)) {
      const lacks = (state === "chosen" || state === "done") && !row.kind;
      const b = el("button", state === row.state ? "on" : "", `${emoji} ${word}`, {type: "button", disabled: lacks || state === row.state,
        title: lacks ? "Сначала выберите фрибет или фриспин" : "", onclick: () => { closeMenu(true); act(row, ACTION[state]); }});
      b.setAttribute("role", "menuitem");
      box.append(b);
    }
    if (row.state === "refused") {
      const b = el("button", "", "↩ Вернуть как было", {type: "button", onclick: () => { closeMenu(true); act(row, "back"); }});
      b.setAttribute("role", "menuitem");
      box.append(b);
    }
    document.body.append(box);
    const at = button.getBoundingClientRect();
    box.style.left = `${Math.max(8, Math.min(at.right - box.offsetWidth, innerWidth - box.offsetWidth - 8))}px`;
    box.style.top = `${at.bottom + 4 + box.offsetHeight > innerHeight ? at.top - box.offsetHeight - 4 : at.bottom + 4}px`;
    button.setAttribute("aria-expanded", "true");
    s.menu = {box, button};
    box.querySelector("button:not(:disabled)")?.focus();
  }
  document.addEventListener("pointerdown", (e) => { if (s.menu && !s.menu.box.contains(e.target) && !s.menu.button.contains(e.target)) closeMenu(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { if (s.menu) closeMenu(true); else if (s.id && state.page === "support") shut(); return; }
    if (!s.menu || !["ArrowDown", "ArrowUp"].includes(e.key)) return;
    e.preventDefault();
    const items = [...s.menu.box.querySelectorAll("button:not(:disabled)")];
    items[(items.indexOf(document.activeElement) + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length]?.focus();
  });
  window.addEventListener("scroll", () => closeMenu(), true);

  // ---- the controls of a failcheck: the reward, TG, YT, the status -------------------------------------------------
  function controls(row, can) {
    const box = el("div", "fc-act");
    const refused = row.state === "refused";
    const pick = el("select", "fc-kind", null, {disabled: !can || refused || s.busy.has(row.id)});
    pick.setAttribute("aria-label", "Награда");
    pick.append(new Option(refused ? "Отказано" : "Не выбрано", "none"), ...Object.entries(KINDS).map(([k, w]) => new Option(w, k)));
    pick.value = row.kind || "none";
    if (row.state === "done") pick.options[0].disabled = true;
    pick.onchange = () => act(row, pick.value);
    const link = (cls, href, title) => {
      const a = el(href ? "a" : "span", `fc-link ${cls}${href ? "" : " none"}`, null, {title});
      if (href) Object.assign(a, {href, target: "_blank", rel: "noopener noreferrer"}); else a.setAttribute("aria-disabled", "true");
      return a;
    };
    const tg = link("tg", row.tg, row.tg ? "Карточка в Telegram" : "Ссылки на сообщение нет");
    tg.textContent = "TG";
    const yt = link("yt", row.yt, row.yt ? (row.test ? "Заглушка: тикет не создаётся" : `Тикет: ${KINDS[row.kind]}`) : row.yt_why);
    yt.append(el("span", "", "YT"));
    const [emoji, word] = STATES[row.state];
    const st = el("button", `fc-state ${row.state}`, emoji, {type: "button", disabled: !can || s.busy.has(row.id),
      title: row.state === "chosen" ? `${word}. Клик — финализировать, правый клик — выбрать статус` : `${word}. Клик — выбрать статус`});
    st.setAttribute("aria-label", `Статус: ${word}`);
    st.setAttribute("aria-haspopup", "menu");
    st.setAttribute("aria-expanded", "false");
    st.onclick = () => { if (s.menu?.button === st) closeMenu(); else if (row.state === "chosen") act(row, "done"); else openMenu(row, st); };
    st.oncontextmenu = (e) => { e.preventDefault(); if (!st.disabled) openMenu(row, st); };
    box.append(pick, tg, yt, st);
    return box;
  }

  function line(row, can) {
    const li = el("li", `fc-row ${row.state}`);
    const open = el("button", "fc-open", null, {type: "button", onclick: () => window.App.go({page: "support", sub: "failcheck", id: String(row.id)})});
    open.append(el("span", "fc-day", row.day), el("span", "fc-mel", row.mel_id || "—"), el("span", "fc-sum", rub(row.amount)),
      el("span", "fc-kassa", row.kassa || "—"), el("span", "fc-n", String(row.deposits_ok ?? "—"), {title: "Успешных депозитов"}),
      el("span", `fc-why${row.reason ? "" : " none"}`, (row.test ? "🧪 " : "") + (row.reason || "Причина не указана")));
    li.append(open, controls(row, can));
    return li;
  }

  function drawList() {
    const box = $("fc-list");
    if (!s.list) { box.replaceChildren(el("p", "muted pad", "Загрузка…")); return; }
    const {rows, can, on} = s.list;
    const fits = rows.filter((r) => (!s.states.size || s.states.has(r.state))
      && (s.size === "all" || (s.size === "big") === ((r.amount ?? 0) > 1000)));
    const note = !on ? "Изменения выключены: «Кнопки сбойчеков» во вкладке «Переключатели»"
      : !can ? "Менять сбойчеки могут support, admin и dev" : "";
    $("fc-note").textContent = note;
    $("fc-note").hidden = !note;
    $("fc-count").textContent = `${fits.length} ${plural(fits.length, "сбойчек", "сбойчека", "сбойчеков")} · ${rub(Math.round(fits.reduce((a, r) => a + (r.amount || 0), 0)))} ₽`;
    if (!fits.length) { box.replaceChildren(el("p", "muted pad", rows.length ? "Под фильтры ничего не подходит" : "За этот период сбойчеков нет")); return; }
    const ul = el("ul", "fc-rows");
    ul.append(...fits.map((r) => line(r, can && on)));
    box.replaceChildren(ul);
  }

  // ---- the card --------------------------------------------------------------------------------------------------
  const EVENTS = {created: "Создан", reason: "Указана причина", heart_on: "💔 поставлено", heart_off: "💔 снято", dove: "🕊️ (старая отметка)",
    dove_off: "🕊️ снята (старая отметка)", closed: "Закрыт «+»"};
  const ORDER = {success: "успешна", rejected: "отклонена", receipt: "прикреплён чек", new: "новая"};
  function step(h) {
    if (h.event !== "move") return EVENTS[h.event] || h.event;
    if (h.from === h.to) return `${KINDS[h.kind_from] || "Не выбрано"} → ${KINDS[h.kind_to] || "Не выбрано"}`;
    return `${STATES[h.from][0]} → ${STATES[h.to][0]} ${STATES[h.to][1]}${h.kind_to ? ` · ${KINDS[h.kind_to]}` : ""}`;
  }
  function shut() { window.App.go({page: "support", sub: "failcheck"}); }

  function drawCard() {
    $("fc-card").hidden = !s.id;
    if (!s.id) return;
    const box = $("fc-card-body");
    if (!s.card || String(s.card.card?.id) !== s.id) {
      box.replaceChildren(el("p", s.card?.error ? "error" : "muted", s.card?.error || "Загрузка…"));
      return;
    }
    const {card: c, can, on} = s.card;
    const facts = el("dl", "fc-facts");
    const fact = (name, value, href) => {
      if (value === null || value === undefined || value === "") return;
      const dd = el("dd");
      dd.append(href ? el("a", "", value, {href, target: "_blank", rel: "noopener noreferrer"}) : String(value));
      facts.append(el("dt", "", name), dd);
    };
    const by = (at, who) => (at ? at + (who ? ` · ${who}` : "") : null);
    fact("MelID", c.mel_id);
    fact("TGID", c.tg_id ? `${c.tg_id}${c.tg_name ? ` · ${c.tg_name}` : ""}` : c.tg_name);
    fact("Успешных депозитов", c.deposits_ok);
    fact("Касса", c.kassa);
    fact("Заявка", c.deposit_id ? String(c.deposit_id) : null, c.source);
    fact("Сумма", `${rub(c.amount)} ₽`);
    fact("К начислению", c.reward ? (c.kind === "freespin" ? `${rub(c.reward)} ₽ · 10 фриспинов` : `${rub(c.reward)} ₽`) : null);
    fact("Причина", c.reason || "Не указана: ответьте на карточку в Telegram");
    fact("Создан", by(c.created, c.author));
    fact("Награда выбрана", by(c.chosen, c.chosen_by));
    fact("Финализирован", by(c.final, c.final_by));
    fact("Отменён", by(c.refused, c.refused_by));
    fact("Статус заявки", c.order.status ? (ORDER[c.order.status] || c.order.status) + (c.order.reason ? ` · ${c.order.reason}` : "") : null);
    fact("Заявка создана", c.order.at);
    fact("Чек прикреплён", c.order.receipt);
    fact("Заявка закрыта", c.order.final);
    fact("Метод", c.order.method);
    const past = el("ol", "fc-steps");
    past.append(...c.history.map((h) => {
      const li = el("li");
      li.append(el("span", "muted", h.at), el("span", "", step(h)),
        el("span", "muted", [h.who, h.via === "site" ? "сайт" : h.via === "bot" ? "Telegram" : ""].filter(Boolean).join(" · ")));
      return li;
    }));
    const more = el("ul", "fc-others");
    more.append(...c.others.map((o) => {
      const li = el("li");
      li.append(el("button", "", `${STATES[o.state][0]} ${o.day} · ${rub(o.amount)} ₽ · ${o.kassa || "—"}${o.kind ? ` · ${KINDS[o.kind]}` : ""}`,
        {type: "button", onclick: () => window.App.go({page: "support", sub: "failcheck", id: String(o.id)})}));
      return li;
    }));
    const head = el("div", "fc-card-head");
    head.append(el("h3", "", `${c.day} · ${c.mel_id || "—"} · ${rub(c.amount)} ₽`), controls(c, can && on));
    box.replaceChildren(head, facts, el("h4", "", "История"), past,
      el("h4", "", c.others.length ? `Другие сбойчеки игрока (${c.others.length})` : "Других сбойчеков у игрока нет"), more);
  }

  async function loadCard() {
    if (!s.id) return;
    const id = s.id;
    let now;
    try { now = await call(`/api/failcheck/${id}`); } catch (e) { now = {error: e.message}; }
    if (id !== s.id) return;
    s.card = now;
    drawCard();
  }

  // ---- the numbers -----------------------------------------------------------------------------------------------
  function tile(name, now, before, good) {
    const box = el("div", "fc-tile");
    box.append(el("span", "muted", name), el("b", "", String(now.n)), el("span", "", `${rub(Math.round(now.sum))} ₽`));
    if (before) {
      const d = now.n - before.n;
      box.append(el("small", d === 0 || good === null ? "" : (d > 0) === good ? "up" : "down", d === 0 ? "как в прошлом периоде"
        : `${d > 0 ? "+" : "−"}${Math.abs(d)} к прошлому периоду`));
    }
    return box;
  }
  function table(title, heads, rows, empty) {
    const box = el("section", "fc-block");
    box.append(el("h3", "", title));
    if (!rows.length) { box.append(el("p", "muted", empty)); return box; }
    const t = el("table"), head = el("tr"), body = el("tbody"), top = el("thead");
    head.append(...heads.map((h, i) => el("th", i ? "num" : "", h)));
    top.append(head);
    body.append(...rows.map((cells) => {
      const tr = el("tr");
      tr.append(...cells.map((c, i) => { const td = el("td", i ? "num" : ""); td.append(c); return td; }));
      return tr;
    }));
    t.append(top, body);
    const wrap = el("div", "fc-scroll");
    wrap.append(t);
    box.append(wrap);
    return box;
  }
  const percent = (a, b) => (b ? `${(a / b * 100).toLocaleString("ru-RU", {maximumFractionDigits: 1})}%` : "—");

  function daysChart(days) {
    const box = el("section", "fc-block wide");
    box.append(el("h3", "", "Сбойчеки по дням"));
    const NS = "http://www.w3.org/2000/svg", H = 150, BASE = 124, STEP = Math.max(14, Math.min(48, Math.floor(1000 / days.length)));
    const svg = document.createElementNS(NS, "svg"), max = Math.max(1, ...days.map((d) => d.n));
    const add = (tag, attrs, parent = svg) => {
      const node = document.createElementNS(NS, tag);
      for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
      parent.append(node);
      return node;
    };
    svg.setAttribute("width", String(days.length * STEP));
    svg.setAttribute("height", String(H));
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Количество сбойчеков по дням");
    add("line", {x1: 0, x2: days.length * STEP, y1: BASE + .5, y2: BASE + .5, class: "fc-axis"});
    const tip = el("p", "fc-tip muted", "Наведите на день, чтобы увидеть цифры");
    const every = Math.ceil(44 / STEP);
    days.forEach((d, i) => {
      const h = d.n / max * 100, w = Math.min(24, STEP - 2), x = i * STEP + (STEP - w) / 2, r = Math.min(4, h, w / 2);
      const g = add("g", {class: "fc-bar"});
      add("rect", {x: i * STEP, y: 0, width: STEP, height: BASE, class: "fc-hit"}, g);
      if (d.n) add("path", {d: `M${x} ${BASE}V${BASE - h + r}q0 ${-r} ${r} ${-r}h${w - 2 * r}q${r} 0 ${r} ${r}V${BASE}z`}, g);
      if (d.n === max) add("text", {x: x + w / 2, y: BASE - h - 6, "text-anchor": "middle"}, g).textContent = d.n;
      const date = `${d.day.slice(8)}.${d.day.slice(5, 7)}`;
      if (i % every === 0) add("text", {x: i * STEP + STEP / 2, y: H - 8, "text-anchor": "middle"}).textContent = date;
      g.addEventListener("pointerenter", () => {
        tip.textContent = `${date}: ${d.n} на ${rub(Math.round(d.sum))} ₽ · зачислено ${d.done} · отказано ${d.refused} · не решено ${d.n - d.done - d.refused}`;
      });
    });
    const wrap = el("div", "fc-scroll");
    wrap.append(svg);
    box.append(wrap, tip);
    return box;
  }

  function drawStats() {
    const box = $("fc-stats"), d = s.stats;
    if (!d) { box.replaceChildren(el("p", "muted pad", "Загрузка…")); return; }
    if (!d.now.all.n) { box.replaceChildren(el("p", "muted pad", "За этот период сбойчеков нет")); return; }
    const b = d.before, tiles = el("div", "fc-tiles");
    tiles.append(tile("Всего", d.now.all, b?.all, null), tile("✅ Зачислено", d.now.done, b?.done, true),
      tile("Не решено", d.now.open, b?.open, false), tile("❌ Отказано", d.now.refused, b?.refused, null));
    const go = (r) => el("button", "fc-go", `${STATES[r.state][0]} ${r.mel_id || "—"}`, {type: "button",
      onclick: () => window.App.go({page: "support", sub: "failcheck", id: String(r.id)})});
    const sum = (x) => `${rub(Math.round(x.sum))} ₽`;
    const time = (m) => (m ? m.text : "—");
    const grid = el("div", "fc-blocks");
    grid.append(daysChart(d.days),
      Object.assign(table("По кассам", ["Касса", "Кол-во", "Сумма", "Зачислено", "Отказано", "Не решено", "Доля отказов", "От депозитов кассы"],
        d.kassas.map((k) => [k.kassa, String(k.n), sum(k), String(k.done), String(k.refused), String(k.open), percent(k.refused, k.n),
          percent(k.n, k.deposits)]), ""), {className: "fc-block wide"}),
      table("Время, медиана", ["", "Сейчас", ...(b ? ["Прошлый период"] : [])], [
        ["До выбора награды", time(d.now.to_choice), ...(b ? [time(b.to_choice)] : [])],
        ["До финализации", time(d.now.to_final), ...(b ? [time(b.to_final)] : [])]], ""),
      table("Не решено", ["", "Кол-во", "Сумма"], [["🕐 Не выбрано", String(d.now.new.n), sum(d.now.new)],
        ["🕊️ Выбрано, ждёт зачисления", String(d.now.chosen.n), sum(d.now.chosen)]], ""),
      table("Сумма сбойчека", ["", "Кол-во", "Сумма"], [["До 1000", String(d.small.n), sum(d.small)],
        ["Больше 1000", String(d.big.n), sum(d.big)]], ""),
      table("Зачислено", ["", "Кол-во", "Депозиты", "Начислено"], Object.entries(KINDS).map(([k, w]) => [w, String(d.kinds[k].n),
        sum(d.kinds[k]), `${rub(d.kinds[k].credited)} ₽`]), ""),
      table("Дольше всех ждут", ["Игрок", "Сумма", "Ждёт"], d.waiting.map((r) => [go(r), `${rub(r.amount)} ₽`, r.age]), "Все сбойчеки решены"),
      table("Игроки с несколькими", ["MelID", "Кол-во", "Сумма"], d.players.map((p) => [p.mel_id, String(p.n), sum(p)]), "Таких нет"),
      table("Частые причины", ["Причина", "Кол-во"], d.reasons.map((r) => [r.reason, String(r.n)]), ""),
      table("Кто решил", ["Оператор", "Кол-во"], d.people.map((p) => [p.name, String(p.n)]), "Появится после первых решений кнопками"));
    box.replaceChildren(tiles, grid);
  }

  // ---- the bar ---------------------------------------------------------------------------------------------------
  const active = () => state.page === "support" && state.sub === "failcheck";

  async function load(quiet = false) {
    clearTimeout(s.timer);
    if (!active()) return;
    const seq = ++s.seq, view = s.view;
    if (!quiet) { if (view === "list") s.list = null; else s.stats = null; draw(); }
    try {
      const q = s.span === "all" && !s.custom ? "" : `?${new URLSearchParams({from: iso(per.from), to: iso(per.to)})}`;
      const data = await call(`/api/failcheck${view === "list" ? "" : "/stats"}${q}`);
      if (seq !== s.seq) return;
      s.today = dayOf(data.today);
      per.from = dayOf(data.from); per.to = dayOf(data.to);
      showPeriod();
      if (view === "list") s.list = data; else s.stats = data;
      $("fc-at").textContent = `на ${data.at} МСК`;
      fault("");
      if (!busyHands()) draw();
    } catch (e) {
      if (seq !== s.seq) return;
      fault(e.message);
    }
    if (s.id) loadCard();
    s.timer = setTimeout(() => (document.hidden || busyHands() ? again() : load(true)), EVERY_MS);
  }
  const again = () => { s.timer = setTimeout(() => (document.hidden || busyHands() ? again() : load(true)), EVERY_MS); };
  const busyHands = () => Boolean(s.menu) || document.activeElement?.matches?.("select.fc-kind:focus-visible");  // do not redraw under the hand

  function seg(box, items, now, pick) {
    box.replaceChildren(...items.map(([key, word]) => {
      const b = el("button", key === now ? "on" : "", word, {type: "button", onclick: () => pick(key)});
      b.setAttribute("aria-pressed", String(key === now));
      return b;
    }));
  }
  function span(key) {
    s.span = key;
    s.custom = false;
    if (key !== "all") {
      const to = s.today || today();
      per.to = to;
      per.from = new Date(to.getFullYear(), to.getMonth(), to.getDate() - {day: 0, week: 6, month: 29}[key]);
      showPeriod();
    }
    load();
  }
  function flip(keys) {
    const all = keys.every((k) => s.states.has(k)) && s.states.size === keys.length;
    if (keys.length > 1) s.states = new Set(all ? [] : keys); else if (s.states.has(keys[0])) s.states.delete(keys[0]); else s.states.add(keys[0]);
    draw();
  }
  function draw() {
    const list = s.view === "list";
    seg($("fc-view"), [["list", "Список"], ["stats", "Статистика"]], s.view, (v) => { if (v !== s.view) { s.view = v; load(); } });
    seg($("fc-span"), SPANS, s.custom ? "" : s.span, span);
    seg($("fc-size"), SIZES, s.size, (v) => { s.size = v; draw(); });
    const open = ["new", "chosen"], both = s.states.size === 2 && open.every((k) => s.states.has(k));
    const chip = (word, on, keys, title) => {
      const b = el("button", on ? "on" : "", word, {type: "button", title, onclick: () => flip(keys)});
      b.setAttribute("aria-pressed", String(on));
      return b;
    };
    $("fc-states").replaceChildren(chip("Не в финале", both, open, "🕐 и 🕊️"),
      ...["chosen", "new", "done", "refused"].map((k) => chip(STATES[k][0], s.states.has(k) && !both, [k], STATES[k][1])));
    $("fc-filters").hidden = !list;
    $("fc-list").hidden = !list;
    $("fc-stats").hidden = list;
    if (list) drawList(); else { $("fc-note").hidden = true; drawStats(); }
    drawCard();
  }

  const showPeriod = periodPicker($("fc-period"), $("fc-calendar"), per, () => { s.custom = true; load(); }, () => s.today || today());
  $("fc-card").onclick = (e) => { if (e.target === $("fc-card")) shut(); };
  $("fc-card-close").onclick = shut;
  $("fc-refresh").onclick = () => load();

  function show(id) {
    const opened = id !== s.id;
    s.id = id;
    closeMenu();
    if (opened) s.card = null;
    draw();
    if (opened && id) $("fc-card-close").focus();
    if (!s.list && !s.stats) load(); else load(true);
  }
  return {show};
})();
