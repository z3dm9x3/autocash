"use strict";
// The tab Support, «Итоги дня»: the numbers of /endwork for a period - the card and the charts (support.py, D-WEB-13).
// The server gives the cells (a day x a half-hour); the chips of the days and of the time only choose among them here.

window.Support = (() => {
  const EVERY_MS = 30000;  // today is read again
  const BAND = 44;  // the least width of a division; the rest is scrolled
  const MOST = 6;  // more parts than this: the small ones go to «Прочее»
  const FOOT = 40, HEAD = 14;  // the room under the plot (two lines of words) and over it
  const WEEK = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"];
  const WD = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"];
  const TOPICS = {DOP: "Депозиты", WW: "Выводы", PROMO: "Промо", BLOCK: "Блокировки", OTHER: "Остальные", "N/A": "Не определена"};
  const DATA = {  // the first view is the default one
    appeals: {label: "Обращения", views: ["lines", "bars", "pie"]},
    answers: {label: "Ответы", views: ["bars", "pie"]},
    night: {label: "День и ночь", views: ["bars", "pie"]},
    topics: {label: "Темы", views: ["bars", "pie", "lines"]},
  };
  const VIEWS = {lines: "Линии", bars: "Столбцы", pie: "Круг"};
  const AXES = {dates: "Даты", week: "Дни недели", time: "Время"};

  const s = {
    from: null, to: null, pick: null, view: null,  // the period (periodPicker)
    auto: true,  // the period is today: it goes on to the next day by itself
    data: null, today: null,
    days: new Set(), halves: new Set(),  // the chips; empty - all
    pins: new Set(), hover: null,  // the series lit
    seq: 0, abort: null, timer: null, busy: false, wait: false,
    place: {key: null, left: 0},  // where the chart is scrolled to
  };
  const look = {data: "appeals", views: {}, axis: "dates"};  // what the browser remembers
  try {
    const kept = JSON.parse(localStorage.getItem("ks-support")) || {};
    if (Object.hasOwn(DATA, kept.data)) look.data = kept.data;
    if (Object.hasOwn(AXES, kept.axis)) look.axis = kept.axis;
    for (const k of Object.keys(DATA)) if (DATA[k].views.includes(kept.views?.[k])) look.views[k] = kept.views[k];
  } catch { /* nothing kept */ }
  const keep = () => localStorage.setItem("ks-support", JSON.stringify(look));

  const make = (tag, cls, text) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
  };
  const svg = (tag, attrs = {}, text) => {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    if (text !== undefined) el.textContent = text;
    return el;
  };
  const num = (x) => (Math.round(x * 10) / 10).toLocaleString("ru-RU");
  const clock = (half) => `${pad(Math.floor(half / 2))}:${half % 2 ? "30" : "00"}`;
  const until = (half) => `${pad(Math.floor(half / 2))}:${half % 2 ? "59" : "29"}`;
  const dayOf = (text) => new Date(`${text}T00:00`);
  const weekdays = new Map();
  const weekday = (text) => {
    if (!weekdays.has(text)) weekdays.set(text, (new Date(`${text}T12:00`).getDay() + 6) % 7);
    return weekdays.get(text);
  };
  const chosen = (day, half) => (!s.days.size || s.days.has(weekday(day))) && (!s.halves.size || s.halves.has(half));

  // ---- the numbers -----------------------------------------------------------------------------------------
  function sums(src) {  // the card: the chips applied
    const out = {total: 0, night: 0, unresolved: 0, by: new Map(), orders: 0, found: 0};
    for (const [day, half, account, answered, night, unresolved] of src.cells) {
      if (!chosen(day, half)) continue;
      out.total += answered; out.night += night; out.unresolved += unresolved;
      out.by.set(account, (out.by.get(account) || 0) + answered);
    }
    for (const [day, half, category, how, n, found] of src.topics) {
      if (how || (category !== "DOP" && category !== "WW") || !chosen(day, half)) continue;
      out.orders += n; out.found += found;
    }
    return out;
  }

  // The accounts of the period, by name as in /endwork; chips do not hide one. The colour goes by the TGID.
  function accounts() {
    const {data} = s, seen = new Set();
    for (const src of [data, data.previous]) for (const c of src?.cells ?? []) if (c[3]) seen.add(c[2]);
    const ids = Object.keys(data.accounts).sort((a, b) => a - b);
    const name = (id) => data.accounts[id] ?? id;
    return [...seen].sort((a, b) => (name(a) < name(b) ? -1 : 1))
      .map((id) => ({key: `a${id}`, label: name(id), color: Math.max(ids.indexOf(id), 0) % MOST + 1}));
  }

  function topics() {
    const known = Object.keys(TOPICS), seen = new Set(s.data.topics.map((t) => t[2]));
    return [...known.filter((c) => seen.has(c)), ...[...seen].filter((c) => !known.includes(c)).sort()]
      .map((c) => ({key: `t${c}`, label: TOPICS[c] ?? c, color: known.includes(c) ? known.indexOf(c) + 1 : "night"}));
  }

  const UNRESOLVED = {key: "unresolved", label: "Не решено", color: "unresolved"};
  const NIGHT = {key: "night", label: "Ночные", color: "night"};
  function seriesOf(data, view) {
    if (data === "answers") return [{key: "total", label: "Отвечено", color: 1}, UNRESOLVED];
    if (data === "night") return [{key: "day", label: "В рабочие часы", color: 1}, NIGHT];
    if (data === "topics") return topics();
    return view === "lines" ? [{key: "total", label: "Всего", color: "total"}, ...accounts(), NIGHT, UNRESOLVED] : accounts();
  }

  // The divisions of the axis: {key, label, sub, title, days: of how many days it is the average}.
  function divisions(axis) {
    const {data} = s, days = [];
    for (const d = dayOf(data.from), last = dayOf(data.to); d <= last; d.setDate(d.getDate() + 1)) days.push(iso(d));
    const open = days.filter((d) => !s.days.size || s.days.has(weekday(d)));
    if (axis === "dates") {
      return open.map((d) => ({key: d, label: `${d.slice(8)}.${d.slice(5, 7)}`, sub: WD[weekday(d)], days: 1,
        title: `${short(dayOf(d))}, ${WD[weekday(d)]}`}));
    }
    if (axis === "week") {
      return WEEK.map((name, i) => ({key: i, label: WD[i], sub: "", title: name, days: open.filter((d) => weekday(d) === i).length}))
        .filter((b) => b.days).map((b) => ({...b, title: `${b.title}, в среднем (дней: ${b.days})`}));
    }
    if (!open.length) return [];
    const [hh, mm] = data.at.slice(-5).split(":").map(Number);
    const end = data.from === data.today ? hh * 2 + Math.floor(mm / 30) : 47;  // only today: its future is not drawn
    return Array.from({length: end + 1}, (_, h) => h).filter((h) => !s.halves.size || s.halves.has(h))
      .map((h) => ({key: h, label: clock(h), sub: "", title: `${clock(h)}–${until(h)}`, days: 1}));
  }

  // -> the series with `values` (by the divisions) and `sum` (of the period)
  function fill(series, divs, axis) {
    const at = new Map(divs.map((b, i) => [b.key, i]));
    const rows = new Map(series.map((r) => [r.key, {...r, values: divs.map(() => 0), sum: 0}]));
    const add = (key, i, n) => { const r = rows.get(key); if (r && n) { r.values[i] += n / divs[i].days; r.sum += n; } };
    const place = (day, half) => (chosen(day, half) ? at.get(axis === "dates" ? day : axis === "week" ? weekday(day) : half) : undefined);
    if (look.data === "topics") {
      for (const [day, half, category, , n] of s.data.topics) {
        const i = place(day, half);
        if (i !== undefined) add(`t${category}`, i, n);
      }
    } else {
      for (const [day, half, account, answered, night, unresolved] of s.data.cells) {
        const i = place(day, half);
        if (i === undefined) continue;
        add("total", i, answered); add(`a${account}`, i, answered); add("night", i, night);
        add("day", i, answered - night); add("unresolved", i, unresolved);
      }
    }
    return [...rows.values()];
  }

  function fold(rows) {
    if (rows.length <= MOST) return rows;
    const big = new Set([...rows].sort((a, b) => b.sum - a.sum).slice(0, MOST - 1));
    const rest = {key: "rest", label: "Прочее", color: "rest", sum: 0, values: rows[0].values.map(() => 0)};
    for (const r of rows) if (!big.has(r)) { rest.sum += r.sum; r.values.forEach((v, i) => { rest.values[i] += v; }); }
    return [...rows.filter((r) => big.has(r)), rest];
  }

  // ---- the card --------------------------------------------------------------------------------------------
  function hoursInWords() {
    if (!s.halves.size) return "всё время";
    const out = [];
    for (const h of [...s.halves].sort((a, b) => a - b)) {
      if (out.length && out[out.length - 1][1] === h - 1) out[out.length - 1][1] = h; else out.push([h, h]);
    }
    return out.map(([a, b]) => `${clock(a)}–${until(b)}`).join(", ");
  }
  const percent = (n, of) => {  // like round() of Python in /endwork: a half goes to the even
    const x = 100 * n / of, low = Math.floor(x);
    return x - low === 0.5 ? low + low % 2 : Math.round(x);
  };

  function drawCard() {
    const {data} = s, now = sums(data);
    const length = Math.round((dayOf(data.to) - dayOf(data.from)) / 86400000) + 1;
    const before = data.previous && !(s.days.size && length % 7) ? sums(data.previous) : null;
    const head = make("div", "sp-when");
    head.append(make("b", "", data.from === data.to ? short(dayOf(data.from)) : `${short(dayOf(data.from))} – ${short(dayOf(data.to))}`),
      make("span", "", [...s.days].sort().map((d) => WEEK[d].toLowerCase()).join(", ") || "все дни недели"), make("span", "", hoursInWords()));
    const list = make("div", "ct-sum sp-sum");
    const row = (label, n, was, title) => {
      const el = make("div");
      const value = make("span", "", n.toLocaleString("ru-RU"));
      if (was !== undefined) value.append(make("small", "", ` (${n >= was ? "+" : "-"}${Math.abs(n - was).toLocaleString("ru-RU")})`));
      if (title) el.title = title;
      el.append(make("span", "", label), value);
      list.append(el);
    };
    const daily = "За каждый день чат считается один раз: писал в два дня — два обращения";
    row("Обращений всего", now.total, before?.total, length > 1 ? daily : "");
    for (const a of accounts()) {
      const id = a.key.slice(1);
      row(`На ${a.label}`, now.by.get(id) || 0, before ? before.by.get(id) || 0 : undefined);
    }
    row("Ночных", now.night, before?.night);
    row("Не решено", now.unresolved, before?.unresolved);
    if (now.orders) {
      const el = make("div");
      el.append(make("span", "", "Заявка найдена"), make("span", "", `${now.found} из ${now.orders} (${percent(now.found, now.orders)}%)`));
      list.append(el);
    }
    const notes = [];
    if (length > 1) notes.push(`${daily}.`);
    if (before) {
      const last = dayOf(data.from), first = dayOf(data.from);
      last.setDate(last.getDate() - 1); first.setDate(first.getDate() - length);
      notes.push(`В скобках — разница с ${length > 1 ? `${short(first)} – ` : ""}${short(last)}`
        + `${data.to === data.today ? ` до ${data.at.slice(-5)}` : ""}.`);
    }
    $("sp-card").replaceChildren(head, list, ...notes.map((n) => make("p", "hint", n)));
  }

  // ---- the controls ----------------------------------------------------------------------------------------
  function choice(box, items, current, pick) {
    const focus = box.contains(document.activeElement) ? document.activeElement.dataset.k : null;
    box.replaceChildren(...items.map(([key, label]) => {
      const b = make("button", key === current ? "on" : "", label);
      b.type = "button";
      b.dataset.k = key;
      b.setAttribute("aria-pressed", String(key === current));
      b.onclick = () => { pick(key); keep(); draw(); };
      return b;
    }));
    box.hidden = !items.length;
    if (focus) box.querySelector(`[data-k="${focus}"]`)?.focus();
  }

  function chips(box, labels, set) {
    box.replaceChildren(...labels.map((label, i) => {
      const b = make("button", "ct-chip", label);
      b.type = "button";
      b.onclick = () => { if (!set.delete(i)) set.add(i); draw(); };
      return b;
    }));
  }
  function drawChips() {
    for (const [id, set] of [["sp-days", s.days], ["sp-times", s.halves]]) {
      [...$(id).children].forEach((b, i) => { b.classList.toggle("on", set.has(i)); b.setAttribute("aria-pressed", String(set.has(i))); });
    }
    $("sp-reset").disabled = !s.days.size && !s.halves.size;
  }

  function drawLegend(rows, view) {
    const box = $("sp-legend"), all = rows.reduce((n, r) => n + r.sum, 0);
    const focus = box.contains(document.activeElement) ? document.activeElement.dataset.s : null;
    box.replaceChildren(...rows.map((r) => {
      const b = make("button", "sp-key");
      b.type = "button";
      b.dataset.s = r.key;
      b.title = "Выделить на графике";
      b.append(swatch(r, view), make("span", "", r.label),
        make("b", "", view === "pie" && all ? `${num(r.sum)} · ${Math.round(100 * r.sum / all)}%` : num(r.sum)));
      b.onclick = () => { if (!s.pins.delete(r.key)) s.pins.add(r.key); light(); };
      return b;
    }));
    if (focus) [...box.children].find((b) => b.dataset.s === focus)?.focus();
  }
  function swatch(r, view) {
    const el = svg("svg", {width: view === "lines" ? 26 : 12, height: 12, class: `sp-c-${r.color}`, "aria-hidden": "true"});
    el.append(view === "lines" ? svg("path", {d: "M0 6H26", class: "sp-line"}) : svg("rect", {width: 12, height: 12, rx: 3, class: "sp-fill"}));
    return el;
  }

  function light() {  // the lit series: the pinned ones and the one under the mouse
    const marks = [...$("sp-main").querySelectorAll("[data-s]")], here = new Set(marks.map((m) => m.dataset.s));
    const lit = new Set([...s.pins, s.hover].filter((k) => here.has(k)));
    for (const m of marks) {
      m.classList.toggle("off", lit.size > 0 && !lit.has(m.dataset.s));
      if (m.classList.contains("sp-key")) m.setAttribute("aria-pressed", String(s.pins.has(m.dataset.s)));
    }
  }

  // ---- the charts ------------------------------------------------------------------------------------------
  function draw() {
    drawChips();
    const {data} = s, box = $("sp-chart"), old = box.querySelector(".sp-scroll");
    if (old) s.place.left = old.scrollLeft;
    $("page-support").classList.toggle("wait", s.wait);
    const many = data && data.from !== data.to;
    const view = look.views[look.data] || DATA[look.data].views[0];
    // «Дни недели» are an average, columns only; one day has only its time
    const axes = !many || view === "pie" ? [] : view === "bars" ? ["dates", "week", "time"] : ["dates", "time"];
    const axis = !many ? "time" : view === "pie" || axes.includes(look.axis) ? look.axis : "dates";
    choice($("sp-data"), Object.entries(DATA).map(([k, d]) => [k, d.label]), look.data, (k) => { look.data = k; });
    choice($("sp-view"), DATA[look.data].views.map((v) => [v, VIEWS[v]]), view, (v) => { look.views[look.data] = v; });
    choice($("sp-axis"), axes.map((a) => [a, AXES[a]]), axis, (a) => { look.axis = a; });
    const notes = [look.data === "topics" ? "Только обращения Autosup, с 08.12.2026" : "",
      axes.length && axis === "week" ? "Среднее на один такой день периода" : ""].filter(Boolean);
    $("sp-note").textContent = notes.join(". ");
    $("sp-note").hidden = !notes.length;
    if (!data) {
      box.replaceChildren(make("p", "sp-msg", s.wait ? "Считаю…" : ""));
      return;
    }
    drawCard();
    const divs = divisions(axis);
    let rows = fill(seriesOf(look.data, view), divs, axis);
    if (look.data === "topics" || view !== "lines") rows = fold(rows);
    const empty = !rows.some((r) => r.sum);
    drawLegend(empty ? [] : rows, view);
    if (empty) box.replaceChildren(make("p", "sp-msg", "Нет обращений за выбранное время"));
    else if (view === "pie") drawPie(box, rows.filter((r) => r.sum));
    else drawPlot(box, rows, divs, view, axis);
    if (s.wait) box.append(make("p", "sp-msg over", "Считаю…"));
    light();
  }

  function tipRow(r, value, view) {
    const el = make("div", "sp-tip-row");
    el.append(swatch(r, view), make("span", "", r.label), make("b", "", value));
    return el;
  }

  function scale(top, whole) {  // round steps, about five of them
    const raw = Math.max(top / 5, whole ? 1 : 0.1), power = 10 ** Math.floor(Math.log10(raw) + 1e-9);
    const step = [1, 2, 5, 10].map((k) => k * power).find((x) => x >= raw - 1e-9);
    return {step, count: Math.max(1, Math.ceil(top / step - 1e-9))};
  }

  function drawPlot(box, rows, divs, view, axis) {
    const words = `${DATA[look.data].label}: ${VIEWS[view].toLowerCase()}, ${AXES[axis].toLowerCase()}`;
    const left = make("div", "sp-y"), scroll = make("div", "sp-scroll"), tip = make("div", "sp-tip");
    const plot = svg("svg", {role: "img", "aria-label": words});
    tip.hidden = true;
    scroll.tabIndex = 0;  // the arrows of the keyboard scroll it
    scroll.setAttribute("role", "region");
    scroll.setAttribute("aria-label", words);
    scroll.append(plot);
    box.replaceChildren(left, scroll, tip);

    const tops = divs.map((_, i) => (view === "bars" ? rows.reduce((n, r) => n + r.values[i], 0) : Math.max(...rows.map((r) => r.values[i]))));
    const {step, count} = scale(Math.max(...tops), axis !== "week");
    const ruler = svg("svg", {width: 48, "aria-hidden": "true"});
    left.append(ruler);
    const width = Math.max(scroll.clientWidth, divs.length * BAND), band = width / divs.length;
    plot.setAttribute("width", width);
    plot.setAttribute("height", 1);
    const height = Math.max(scroll.clientHeight, 160), floor = height - FOOT;  // without the scrollbar, if there is one
    plot.setAttribute("height", height);
    ruler.setAttribute("height", height);
    const y = (v) => floor - (floor - HEAD) * v / (step * count), x = (i) => band * (i + 0.5);
    for (let k = 0; k <= count; k++) {
      const at = Math.round(y(k * step)) + 0.5;
      plot.append(svg("path", {d: `M0 ${at}H${width}`, class: k ? "sp-grid" : "sp-grid zero"}));
      ruler.append(svg("text", {x: 42, y: at + 4, "text-anchor": "end"}, num(k * step)));
    }
    divs.forEach((b, i) => {
      plot.append(svg("text", {x: x(i), y: floor + 17, "text-anchor": "middle"}, b.label));
      if (b.sub) plot.append(svg("text", {x: x(i), y: floor + 33, "text-anchor": "middle", class: "sub"}, b.sub));
    });
    const cross = svg("g", {class: "sp-cross"});
    if (view === "bars") {
      plot.append(cross);
      const w = Math.min(24, band * 0.6);
      divs.forEach((_, i) => {
        const parts = rows.filter((r) => r.values[i] > 0);
        let sum = 0;
        parts.forEach((r, n) => {
          const low = y(sum) - (n ? 2 : 0);  // 2 px of the ground between the parts
          sum += r.values[i];
          const high = Math.min(y(sum), low - 1), a = x(i) - w / 2, c = n === parts.length - 1 ? Math.min(4, low - high) : 0;
          plot.append(svg("path", {class: `sp-fill sp-c-${r.color}`, "data-s": r.key,
            d: `M${a} ${low}V${high + c}q0 ${-c} ${c} ${-c}h${w - 2 * c}q${c} 0 ${c} ${c}V${low}Z`}));
        });
      });
    } else {
      for (const r of rows) {
        const d = r.values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join("");
        const g = svg("g", {class: `sp-c-${r.color}`, "data-s": r.key});
        g.append(svg("path", {d, class: "sp-line"}), svg("path", {d, class: "sp-hit"}));
        if (divs.length === 1) g.append(svg("circle", {cx: x(0), cy: y(r.values[0]), r: 4, class: "sp-dot"}));
        plot.append(g);
      }
      plot.append(cross);
    }

    let shown = -1;
    const hide = () => { shown = -1; tip.hidden = true; cross.replaceChildren(); };
    const point = (e) => {
      const i = Math.floor((e.clientX - plot.getBoundingClientRect().left) / band);
      if (!divs[i]) { hide(); return; }
      if (i !== shown) {
        shown = i;
        cross.replaceChildren(view === "bars" ? svg("rect", {x: band * i, y: HEAD, width: band, height: floor - HEAD, class: "sp-band"})
          : svg("path", {d: `M${x(i)} ${HEAD}V${floor}`, class: "sp-grid"}));
        if (view === "lines") for (const r of rows) cross.append(svg("circle", {cx: x(i), cy: y(r.values[i]), r: 4, class: `sp-dot sp-c-${r.color}`}));
        tip.replaceChildren(make("p", "", divs[i].title), ...rows.map((r) => tipRow(r, num(r.values[i]), view)));
        if (view === "bars" && rows.length > 1) {
          const all = make("div", "sp-tip-row all");
          all.append(make("span", "", "Вместе"), make("b", "", num(tops[i])));
          tip.append(all);
        }
        tip.hidden = false;
      }
      const at = left.offsetWidth + x(i) - scroll.scrollLeft, room = tip.offsetWidth + 14 + band / 2;
      const side = at + room < box.clientWidth ? at + 14 + (view === "bars" ? w2(band) : 0) : at - room;
      tip.style.left = `${Math.max(0, Math.min(side, box.clientWidth - tip.offsetWidth))}px`;
      tip.style.top = `${HEAD}px`;
    };
    plot.addEventListener("pointermove", point);
    plot.addEventListener("pointerdown", point);
    plot.addEventListener("pointerleave", hide);

    // The place of the scroll outlives a refresh; a new period by dates opens at its last days.
    const key = `${axis}|${s.data.from}|${s.data.to}`;
    if (s.place.key !== key) s.place = {key, left: axis === "dates" ? width : 0};
    scroll.scrollLeft = s.place.left;
    scroll.addEventListener("scroll", () => { s.place.left = scroll.scrollLeft; hide(); });
  }
  const w2 = (band) => Math.min(24, band * 0.6) / 2;

  function drawPie(box, rows) {
    const w = box.clientWidth, h = Math.max(box.clientHeight, 160), all = rows.reduce((n, r) => n + r.sum, 0);
    const R = Math.max(50, Math.min(w / 2 - 90, h / 2 - 34, 210)), inner = R * 0.62, cx = w / 2, cy = h / 2;
    const plot = svg("svg", {width: w, height: h, role: "img",
      "aria-label": `${DATA[look.data].label}: ${rows.map((r) => `${r.label} ${num(r.sum)}`).join(", ")}`});
    const tip = make("div", "sp-tip");
    tip.hidden = true;
    const p = (a, r) => `${(cx + r * Math.sin(a)).toFixed(2)} ${(cy - r * Math.cos(a)).toFixed(2)}`;
    let from = 0;
    for (const r of rows) {
      const turn = 2 * Math.PI * r.sum / all, to = from + turn, middle = from + turn / 2;
      const share = `${Math.round(100 * r.sum / all)}%`;
      let d;
      if (rows.length === 1) {
        const ring = (q) => `M${p(0, q)}A${q} ${q} 0 1 1 ${p(Math.PI, q)}A${q} ${q} 0 1 1 ${p(0, q)}Z`;
        d = ring(R) + ring(inner);
      } else {  // 2 px of the ground between the parts
        const a = Math.min(1 / R, turn / 4), b = Math.min(1 / inner, turn / 4), big = turn - 2 * b > Math.PI ? 1 : 0;
        d = `M${p(from + a, R)}A${R} ${R} 0 ${turn - 2 * a > Math.PI ? 1 : 0} 1 ${p(to - a, R)}`
          + `L${p(to - b, inner)}A${inner} ${inner} 0 ${big} 0 ${p(from + b, inner)}Z`;
      }
      const part = svg("path", {d, "fill-rule": "evenodd", class: `sp-fill sp-c-${r.color}`, "data-s": r.key});
      const point = (e) => {
        tip.replaceChildren(tipRow(r, `${num(r.sum)} · ${share}`, "pie"));
        tip.hidden = false;
        const at = box.getBoundingClientRect();
        tip.style.left = `${Math.max(0, Math.min(e.clientX - at.left + 14, w - tip.offsetWidth))}px`;
        tip.style.top = `${Math.max(0, Math.min(e.clientY - at.top + 14, h - tip.offsetHeight))}px`;
      };
      part.addEventListener("pointermove", point);
      part.addEventListener("pointerdown", point);
      part.addEventListener("pointerleave", () => { tip.hidden = true; });
      plot.append(part);
      if (turn > 0.3) {  // a smaller part has its numbers in the legend
        const side = Math.sin(middle), tx = cx + (R + 12) * side, ty = cy - (R + 12) * Math.cos(middle) + 5;
        plot.append(svg("text", {x: tx, y: ty, class: "sp-part", "data-s": r.key,
          "text-anchor": Math.abs(side) < 0.2 ? "middle" : side > 0 ? "start" : "end"}, `${num(r.sum)} · ${share}`));
      }
      from = to;
    }
    plot.append(svg("text", {x: cx, y: cy + 8, "text-anchor": "middle", class: "sp-all"}, num(all)),
      svg("text", {x: cx, y: cy + 30, "text-anchor": "middle"}, "всего"));
    box.replaceChildren(plot, tip);
  }

  // ---- the data --------------------------------------------------------------------------------------------
  const live = () => s.auto || (s.today && iso(s.to) >= s.today);

  async function load(quiet = false) {
    clearTimeout(s.timer);
    if (state.page !== "support" || state.sub || (quiet && document.hidden)) return;
    const seq = ++s.seq;  // the answer to an older question is thrown away
    s.abort?.abort();
    s.abort = new AbortController();
    s.busy = true;
    if (!quiet) { s.wait = true; draw(); }
    let failed = "";
    try {
      const q = s.auto ? "" : `?${new URLSearchParams({from: iso(s.from), to: iso(s.to)})}`;
      const res = await fetch(`/api/support${q}`, {credentials: "same-origin", cache: "no-store", signal: s.abort.signal});
      if (seq !== s.seq) return;
      if (res.status === 401) { location.reload(); return; }
      const data = await res.json();
      if (seq !== s.seq) return;
      if (!res.ok) throw new Error(data.error || "Ошибка");
      s.data = data;
      s.today = data.today;
      if (s.auto) { s.from = dayOf(data.from); s.to = dayOf(data.to); showPeriod(); }
      $("support-at").textContent = `на ${data.at} МСК`;
    } catch (e) {
      if (seq !== s.seq) return;
      failed = e instanceof TypeError ? "Нет связи с сервером" : e instanceof SyntaxError ? "Сервер ответил ошибкой" : e.message;
    }
    s.busy = s.wait = false;
    $("support-error").textContent = failed;
    $("support-error").hidden = !failed;
    if (state.page !== "support" || state.sub) return;
    draw();
    if (live()) s.timer = setTimeout(() => load(true), EVERY_MS);
  }

  // A row is turned by dragging, the wheel or a finger; a drag is not a click (as in Content).
  function slide(row) {
    let from = null, dragged = false;
    row.addEventListener("pointerdown", (e) => {
      dragged = false;
      if (e.pointerType === "mouse" && e.button === 0) from = {x: e.clientX, at: row.scrollLeft};
    });
    window.addEventListener("pointermove", (e) => {
      if (!from) return;
      if (!dragged && Math.abs(e.clientX - from.x) > 5) { dragged = true; row.classList.add("drag"); }
      if (dragged) row.scrollLeft = from.at - (e.clientX - from.x);
    });
    for (const type of ["pointerup", "pointercancel"]) window.addEventListener(type, () => { from = null; row.classList.remove("drag"); });
    row.addEventListener("click", (e) => { if (dragged) { dragged = false; e.preventDefault(); e.stopPropagation(); } }, true);
    row.addEventListener("wheel", (e) => {
      if (row.scrollWidth <= row.clientWidth || e.ctrlKey) return;
      e.preventDefault();
      row.scrollLeft += (Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY) * (e.deltaMode ? 30 : 1);
    }, {passive: false});
  }

  const showPeriod = periodPicker($("sp-period"), $("sp-calendar"), s, () => {
    s.auto = iso(s.from) === s.today && iso(s.to) === s.today;
    load();
  }, () => (s.today ? dayOf(s.today) : today()));
  chips($("sp-days"), WEEK, s.days);
  chips($("sp-times"), Array.from({length: 48}, (_, h) => clock(h)), s.halves);
  slide($("sp-days"));
  slide($("sp-times"));
  $("sp-reset").onclick = () => { s.days.clear(); s.halves.clear(); draw(); };
  $("support-refresh").onclick = () => load();
  const lit = (e) => {
    const key = e.target.closest?.("[data-s]")?.dataset.s ?? null;
    if (key !== s.hover) { s.hover = key; light(); }
  };
  $("sp-main").addEventListener("pointerover", lit);
  $("sp-main").addEventListener("pointerleave", () => { s.hover = null; light(); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden && !s.busy && s.data && live()) load(true); });
  let size = "";
  new ResizeObserver(() => {
    const now = `${$("sp-chart").clientWidth}x${$("sp-chart").clientHeight}`;
    if (now === size || !$("sp-chart").clientWidth) return;
    size = now;
    if (s.data) draw();
  }).observe($("sp-chart"));

  let opened = false;
  function show() {
    const chart = document.querySelector("#sp-chart .sp-scroll");
    if (chart) chart.scrollLeft = s.place.left;  // a hidden page forgets it
    load(Boolean(s.data));
    if (s.data) draw();
    if (opened) return;
    opened = true;  // the row of the time starts at the current hour (Moscow)
    const row = $("sp-times"), chip = row.children[new Date(Date.now() + 3 * 3600000).getUTCHours() * 2];
    row.scrollLeft = chip.offsetLeft - row.offsetLeft;
  }
  return {show};
})();
