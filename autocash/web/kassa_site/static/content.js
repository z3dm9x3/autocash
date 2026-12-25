"use strict";
// The tab Content: a mailing of CBC put together on one page (content.py, D-WEB-6; the layout: customer, 2026-12-24).
// The page keeps the choice; what it means (the runs, their dates, the limits) is decided by the server and CBC.
window.Content = (() => {
  const W = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];  // the calendar
  const DAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"];
  const ACC = ["понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье"];
  const GENDER = [0, 0, 1, 0, 1, 1, 2];  // of the days: который / которую / которое
  const TEXT_URL = "MessageEntityTextUrl", CUSTOM = "MessageEntityCustomEmoji", NULLINK = "nullink";
  const CARD = /^(?:https?:\/\/)?t\.me\/c\/\d+\/(?:\d+\/)?\d+(?:\?\S*)?$/i;  // a text of the bank by the link to its card
  const STYLES = {MessageEntityBold: "b", MessageEntityItalic: "i", MessageEntityUnderline: "u",
    MessageEntityStrike: "s", MessageEntityCode: "code", MessageEntityPre: "code", MessageEntitySpoiler: "spoiler",
    MessageEntityUrl: "a", MessageEntityMention: "a", MessageEntityHashtag: "a"};

  const COLORS = [["success", "Зелёная"], ["primary", "Синяя"], ["danger", "Красная"], ["default", "Обычная"]];  // of the button
  const LABEL = "Участвовать";

  const s = {mode: "once", days: [], dates: [], times: [], text: "", ents: [], pic: null, target: null, button: false, label: LABEL, color: "success", saving: false,
    sel: null, linked: false, down: true, view: null, busy: false, made: null, token: null, data: null, clock: 0, edit: null};
  // `edit` - the mailing of the list that is edited: {id, name, target, words, at, form, first (the schedule as it was), paused}
  const el = (tag, props = {}, ...kids) => {
    const e = Object.assign(document.createElement(tag), props);
    e.append(...kids);
    return e;
  };
  const btn = (text, onclick, cls = "") => el("button", {type: "button", textContent: text, onclick, className: cls});
  const uniq = (list) => [...new Set(list)].sort();
  const toggle = (list, v) => (list.includes(v) ? list.filter((x) => x !== v) : uniq([...list, v]));
  const join = (a) => (a.length < 2 ? a.join("") : `${a.slice(0, -1).join(", ")} и ${a[a.length - 1]}`);
  const day = (key) => new Date(`${key}T00:00`);
  const full = (d) => `${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${d.getFullYear()}`;
  const now = () => new Date(Date.parse(s.data.now) + performance.now() - s.clock);  // the clock of the server, MSK
  const target = () => s.data.targets.find((t) => t.code === s.target);
  const isBot = () => target()?.kind === "bot";
  const hasButton = () => !isBot() && s.button;
  const addressOf = (raw) => {  // the address of a link, null - it is not one (the server checks it again)
    const url = raw.includes("://") ? raw : `https://${raw}`;
    return /^(?:https?|tg):\/\/[^\s<>"]+$/i.test(url) && (!/^http/i.test(url) || url.includes(".")) ? url : null;
  };
  const whenKey = () => JSON.stringify([s.mode, s.days, uniq(s.dates), uniq(s.times)]);
  const keptWhen = () => Boolean(s.edit) && s.edit.first === whenKey();  // its schedule is not touched
  const linkAt = (sel) => sel && s.ents.find((e) => e._ === TEXT_URL && e.url !== NULLINK
    && e.offset <= sel.from && e.offset + e.length >= sel.to);

  async function call(path, body) {
    const res = await fetch(path, body === undefined ? {credentials: "same-origin", cache: "no-store"} : {method: "POST",
      credentials: "same-origin", headers: {"Content-Type": body instanceof Blob ? "image/jpeg" : "application/json"},
      body: body instanceof Blob ? body : JSON.stringify(body)});
    if (res.status === 401) { location.reload(); throw new Error("Войдите заново"); }
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Ошибка");
    return data;
  }
  const OFF = "Отправка с сайта выключена";
  function fail(e) {
    const text = !e ? "" : e.message === "Failed to fetch" ? "Нет связи с сервером" : e.message;
    $("ct-error").textContent = text;
    $("ct-error").hidden = !text;
  }
  function set(change) {  // any change is a new mailing: a new token, the answer of the last one goes
    Object.assign(s, {made: null, token: null}, change);
    fail(null);
    draw();
  }

  // ---- the text and its formatting: the field is editor.js
  let editor = null;
  function typed(text, ents) {
    s.sel = null;
    s.linked = false;
    $("ct-url").value = "";
    set({text, ents});
    byLink(text);
  }
  async function byLink(text) {  // the whole field is a link to a card of cbcdb: the text of the card comes in its place
    const link = text.trim();
    $("ct-note").hidden = true;
    if (!CARD.test(link)) return;
    let found = null, note = "";
    try { found = await call("/api/content/text", {link}); } catch (e) { note = e.message; }
    if (s.text !== text) return;  // typed on meanwhile
    if (found) set({text: found.plain, ents: found.entities, down: true});
    $("ct-note").textContent = note;
    $("ct-note").hidden = !note;
  }

  // ---- when
  function next() {
    const from = now(), times = s.times.length ? s.times : ["23:59"], all = [];
    const add = (d) => times.forEach((t) => all.push(new Date(`${iso(d)}T${t}`)));
    for (let i = 0; i < 8 && s.days.length; i++) {
      const d = new Date(from.getFullYear(), from.getMonth(), from.getDate() + i);
      if (s.days.includes((d.getDay() + 6) % 7)) add(d);
    }
    s.dates.forEach((k) => add(day(k)));
    return all.filter((d) => d > from).sort((x, y) => x - y)[0];
  }
  const short = (key) => key.slice(5).split("-").reverse().join(".");  // 2026-12-25 -> 25.12
  function picNow() {  // the picture as it is seen; of «Актуал матч» - the one of the day of the nearest send
    if (!s.pic?.series) return s.pic;
    const days = (s.data.matches || []).find((x) => x.series === s.pic.series.toUpperCase())?.days || [];
    // a regularity of the bot («every day») has no days in the form: its nearest send is known from the list
    const at = keptWhen() && !s.edit.form ? (s.edit.at || "").slice(0, 10).split(".").reverse().join("-") : "", near = next(), key = near ? iso(near) : at;
    const own = key ? days.find((d) => d.date === key) : days[0];
    const note = !key ? "пикча дня отправки" : own ? `пикча на ${short(key)}` : `на ${short(key)} пикчи пока нет`;
    return {...s.pic, url: own?.url || null, note};
  }
  const numbers = () => [...new Set(s.dates.map((k) => day(k).getDate()))].sort((a, b) => a - b);
  const EVERY = "каждый день";
  function when() {
    if (keptWhen() && !s.edit.form) return s.edit.words;  // a regularity of the bot, the page has no such one
    const regular = s.mode === "regular";
    if (s.days.length === 7) return regular ? EVERY : `${EVERY}, одну неделю`;
    if (s.days.length) {
      return regular ? join(s.days.map((d) => `${["каждый", "каждую", "каждое"][GENDER[d]]} ${ACC[d]}`))
        : `в ${join(s.days.map((d) => `${["следующий", "следующую", "следующее"][GENDER[d]]} ${ACC[d]}`))}`;
    }
    if (!s.dates.length) return "";
    return regular ? `каждое ${join(numbers().map((n) => `${n}-е`))} число` : join(s.dates.map((k) => full(day(k))));
  }
  function why() {
    const limit = s.pic ? 1024 : 4096;
    if (!s.text.trim() && !s.pic) return "Добавьте текст или 🖼️ пикчу";
    if (s.pic?.gone) return "Этой 🖼️ пикчи уже нет в банке, выберите другую";
    if (s.saving) return "🖼️ Пикча сохраняется в банк";
    if (s.pic?.own) return "Сначала добавьте 🖼️ пикчу в банк";
    if (CARD.test(s.text.trim())) return "Текст по ссылке не найден";
    if (s.text.length > limit) return `Текст длиннее ${limit} символов`;
    if (!keptWhen()) {
      if (s.edit?.paused) return "На паузе можно менять только пикчу, текст и ссылки";
      if (!when()) return "Выберите день или дату";
      if (!s.times.length) return "Выберите время";
      if (s.mode === "regular" && numbers().filter((n) => n > 28).length > 1) return "29, 30 и 31 вместе нельзя";
      if (!next()) return "Это время уже прошло";
    }
    if (!target()) return "Выберите, куда отправить";
    if (hasButton() && !addressOf($("ct-link").value.trim())) return "Укажите ссылку кнопки";
    if (hasButton() && !s.label.trim()) return "Введите название кнопки";
    if (!isBot() && !s.button && $("ct-link").value.trim()) return "Нажмите ✔ у ссылки кнопки или сотрите её";
    if (!s.data.sending) return OFF;
    return "";
  }

  // ---- drawing
  const chip = (text, on, onclick, sub) => {
    const b = btn("", onclick, `ct-chip${on ? " on" : ""}${sub ? " two" : ""}`);
    b.setAttribute("aria-pressed", String(on));
    b.append(sub ? el("b", {textContent: text}) : text);
    if (sub) b.append(el("span", {textContent: sub}));
    return b;
  };
  function fill(box, kids) {  // the row keeps its scroll
    const at = box.scrollLeft;
    box.replaceChildren(...kids);
    box.scrollLeft = at;
  }
  const field = (input, value) => { if (document.activeElement !== input) input.value = value; };

  function drawWhen() {
    const regular = s.mode === "regular";
    fill($("ct-days"), !s.dates.length ? DAYS.map((n, i) => chip(n, s.days.includes(i), () => set({days: toggle(s.days, i)})))
      : regular ? numbers().map((n) => chip(`Каждое ${n}-е число ×`, true,
        () => set({dates: s.dates.filter((k) => day(k).getDate() !== n)})))
        : s.dates.map((k) => chip(`${full(day(k))} ×`, true, () => set({dates: s.dates.filter((x) => x !== k)}))));
    $("ct-date").disabled = $("ct-cal-open").disabled = s.days.length > 0;
    const near = next();
    field($("ct-date"), s.days.length ? (near ? full(near) : "") : s.dates.length ? full(day(s.dates[s.dates.length - 1])) : "");
    field($("ct-time"), s.times[s.times.length - 1] || "");
    $("ct-mode").textContent = regular ? "Регулярно" : "Однократно";
    $("ct-mode").classList.toggle("regular", regular);
    const half = Array.from({length: 48}, (_, i) => `${pad(i >> 1)}:${i % 2 ? "30" : "00"}`);
    fill($("ct-times"), uniq([...half, ...s.times]).map((t) => chip(t, s.times.includes(t), () => set({times: toggle(s.times, t)}))));
  }

  function drawCal() {
    const v = s.view, first = iso(now());
    const move = (n) => () => { s.view = new Date(v.getFullYear(), v.getMonth() + n, 1); drawCal(); };
    const grid = el("div", {className: "cal-grid"}, ...W.map((n) => el("span", {className: "wd", textContent: n})));
    for (let i = 0; i < (v.getDay() + 6) % 7; i++) grid.append(el("span"));
    for (let n = 1; n <= new Date(v.getFullYear(), v.getMonth() + 1, 0).getDate(); n++) {
      const k = iso(new Date(v.getFullYear(), v.getMonth(), n));
      const b = btn(String(n), () => { set({dates: toggle(s.dates, k)}); drawCal(); },
        `${s.dates.includes(k) ? "edge" : ""}${k === first ? " today" : ""}`);
      b.disabled = k < first;
      grid.append(b);
    }
    $("ct-cal").replaceChildren(el("div", {className: "cal-head"}, btn("‹", move(-1)),
      el("span", {textContent: `${MONTHS[v.getMonth()]} ${v.getFullYear()}`}), btn("›", move(1))), grid,
    el("div", {className: "cal-foot"}, el("span", {textContent: s.mode === "regular" ? "Повтор каждый месяц" : "Можно несколько дат"}),
      btn("Готово", () => { $("ct-cal").hidden = true; })));
  }
  function drawClock() {
    const cur = s.times[s.times.length - 1] || "12:00";
    const put = (t) => () => { set({times: uniq([...s.times.filter((x) => x !== cur), t])}); s.times = [...s.times.filter((x) => x !== t), t]; drawClock(); };
    const col = (title, cls, items) => el("div", {}, el("b", {textContent: title}), el("div", {className: `ct-clock-grid ${cls}`}, ...items));
    $("ct-clock").replaceChildren(el("div", {className: "ct-clock-cols"},
      col("Часы", "h", Array.from({length: 24}, (_, h) => btn(pad(h), put(pad(h) + cur.slice(2)), cur.slice(0, 2) === pad(h) ? "edge" : ""))),
      col("Минуты", "m", Array.from({length: 12}, (_, i) => btn(pad(i * 5), put(cur.slice(0, 3) + pad(i * 5)), cur.slice(3) === pad(i * 5) ? "edge" : "")))),
    el("div", {className: "cal-foot"}, el("span", {textContent: "Время МСК"}), btn("Готово", () => { $("ct-clock").hidden = true; })));
  }

  // A text with its formatting, by textContent only; `join` - what fills the places of the link of a text of CBC
  function formatted(text, ents, join) {
    const cuts = uniq([0, text.length, ...ents.flatMap((e) => [e.offset, e.offset + e.length])].map((n) => String(n).padStart(6, "0"))).map(Number);
    return cuts.slice(0, -1).map((from, i) => {
      const own = ents.filter((e) => e.offset <= from && e.offset + e.length >= cuts[i + 1]);
      const part = text.slice(from, cuts[i + 1]), link = own.find((e) => e._ === TEXT_URL || e._ === "MessageEntityUrl");
      const emo = own.find((e) => e._ === CUSTOM);
      const href = !link ? null : addressOf(link._ !== TEXT_URL ? text.slice(link.offset, link.offset + link.length)
        : link.url === NULLINK ? join || " " : link.url);
      const className = own.map((e) => STYLES[e._]).filter((c) => c && c !== "a" || c === "a" && !href)
        .concat(href ? "a" : []).map((c) => `f-${c}`).join(" ");
      const box = href ? el("a", {className, href, target: "_blank", rel: "noopener noreferrer"}) : el("span", {className});
      if (!emo) box.textContent = part;
      else if (emo.offset === from) box.append(Emoji.node(String(emo.document_id), text.slice(from, from + emo.length)));
      return box;
    });
  }
  function shown(box) {
    if (!s.text) { box.textContent = "Нажмите, чтобы написать текст"; return; }
    box.replaceChildren(...formatted(s.text, s.ents, hasButton() && $("ct-link").value.trim()));
  }
  const bottom = () => { $("ct-chat").scrollTop = $("ct-chat").scrollHeight; };
  function picture(box) {
    const pic = picNow(), key = pic && JSON.stringify([pic.id, pic.title, pic.url, pic.note]);
    if (box.shown === key) return;  // made again it would jump at every letter
    box.shown = key;
    box.replaceChildren();
    if (!pic) return;
    box.append(pic.url ? el("img", {src: pic.url, alt: pic.title, onload: bottom})
      : el("div", {className: "ct-pic-card"}, el("b", {textContent: pic.title}), el("span", {textContent: pic.note || `№${pic.id} из банка CBC`})));
    s.down = true;
  }
  function drawLink() {
    const url = $("ct-url").value.trim(), b = $("ct-link-ok"), old = linkAt(s.sel);
    const can = Boolean(s.sel) && (url ? Boolean(addressOf(url)) : Boolean(old));
    field($("ct-sel"), s.sel ? s.text.slice(s.sel.from, s.sel.to) : "");
    $("ct-url").classList.toggle("bad", Boolean(url) && !addressOf(url));
    b.disabled = !can && !s.linked;
    b.className = `ct-ok${s.linked ? " done" : can ? " can" : ""}`;
    b.title = s.linked ? "Ссылка поставлена" : can && !url ? "Снять ссылку" : "Сделать ссылкой";
  }

  function drawJoin() {  // the button under the post, so not for a bot; a long press on ✔ - its colour
    const raw = $("ct-link").value.trim(), good = Boolean(addressOf(raw)), b = $("ct-button"), on = hasButton();
    for (const id of ["ct-link", "ct-label"]) {
      $(id).disabled = isBot();
      $(id).title = isBot() ? "В бота рассылка уходит без кнопки" : "";
    }
    field($("ct-label"), s.label);
    $("ct-label").classList.toggle("bad", on && !s.label.trim());
    $("ct-link").classList.toggle("bad", Boolean(raw) && !good && !isBot());
    b.disabled = isBot();  // with no link yet a press leads to its field, a long one - to the colours
    b.className = `ct-ok c-${s.color}${on ? " done" : good && !isBot() ? " can" : " off"}`;
    b.setAttribute("aria-pressed", String(on));
    b.title = isBot() ? "В бота рассылка уходит без кнопки" : `${on ? "Убрать кнопку" : good ? "Добавить кнопку" : "Сначала укажите ссылку"}. Удерживайте, чтобы выбрать цвет`;
  }

  function draw() {
    if (!s.data) return;
    drawWhen();
    editor.draw();
    picture($("ct-pic"));
    picture($("ct-msg-pic"));
    $("ct-pic-empty").hidden = Boolean(s.pic);
    $("ct-pic-del").hidden = !s.pic;
    $("ct-drop").classList.toggle("empty", !s.pic);
    if (s.pic) peek(false);
    const fresh = Boolean(s.pic?.own || (s.pic?.gone && s.pic.url));
    $("ct-to-bank").textContent = s.saving ? "Сохраняю в банк…" : s.pic && !fresh && !s.pic.gone ? "Уже в банке" : "Добавить в банк";
    $("ct-to-bank").disabled = s.saving || !fresh;
    drawLink();
    fill($("ct-targets"), s.data.targets.map((t) => {
      const b = chip(t.title, t.code === s.target, () => set({target: t.code}), t.ready ? t.what : "ещё не найден");
      b.disabled = !t.ready;
      return b;
    }));
    drawJoin();
    $("ct-msg-button").hidden = !hasButton();
    $("ct-msg-button").textContent = s.label.trim() || LABEL;
    $("ct-msg-button").className = `ct-msg-button c-${s.color}`;
    shown($("ct-msg-text"));
    const near = next(), rows = [["Название", $("ct-name").value.trim() || "—"], ["Куда", target()?.title || "—"], ["Когда", when() || "—"], ["Время", s.times.length ? `${uniq(s.times).join(", ")} МСК` : keptWhen() ? "как было" : "—"],
      ["🖼️ Пикча", s.pic ? `${s.pic.title}${s.pic.series ? ` · ${picNow().note}` : ""}` : "нет"], ["Символов", `${s.text.length} из ${s.pic ? 1024 : 4096}`],
      ["Ближайшая", keptWhen() ? `${s.edit.at || "—"}` : when() && near ? `${full(near)} ${pad(near.getHours())}:${pad(near.getMinutes())}` : "—"]];
    $("ct-sum").replaceChildren(...rows.map(([k, v]) => el("div", {}, el("span", {textContent: k}), el("span", {textContent: v}))));
    $("ct-editing").hidden = !s.edit;
    $("ct-editing-word").textContent = s.edit ? `Правка №${s.edit.id}${s.edit.paused ? " · на паузе" : ""}` : "";
    $("ct-reset").disabled = pristine();
    drawSend();
    if (s.down) { s.down = false; bottom(); }
  }
  function drawSend() {
    const b = $("ct-send"), stop = why(), done = s.made, runs = done && done.runs.map((r) => `№${r.id} · ${r.at}`).join(", ");
    const off = !done && stop === OFF;  // the press opens the settings
    b.className = `send${done ? " done" : stop || s.busy ? " wait" : ""}${off ? " off" : ""}`;
    b.disabled = Boolean(s.busy || done?.now || done?.cancelled || done?.edited || (!done && stop && !off));
    const [head, sub] = s.busy ? ["Проверяю права и отправляю…", ""] : done?.edited && !done.cancelled ? ["Сохранено", runs] : done?.now ? ["Отправляется сейчас", `№${done.now.id} · ${done.now.at}`]
      : done?.cancelled ? ["Отменено", runs] : done ? ["Запланировано", `${runs}. Нажмите ещё раз — отправить сейчас`]
        : stop ? [s.edit ? "Сохранить" : s.mode === "regular" ? "Запустить" : "Отправить", off ? `${stop} — открыть настройки` : stop]
          : s.edit ? ["Сохранить", keptWhen() ? `${s.edit.words} · ${target().title}` : `${when()} в ${join(uniq(s.times))} МСК · ${target().title}`]
          : [`${s.mode === "regular" ? "Отправлять" : "Отправить"} ${when()}`, `в ${join(uniq(s.times))} МСК · ${target().title}`];
    b.replaceChildren(el("b", {textContent: head}), el("span", {textContent: sub}));
    $("ct-undo").hidden = !done || Boolean(done.cancelled) || Boolean(done.now && s.mode === "once");
    $("ct-again").hidden = !done;
  }

  // ---- a window over the page: Esc, a click past it and its button close it
  function open(id, closer) {
    const back = $(id), was = document.activeElement;
    const close = () => { back.hidden = true; document.removeEventListener("keydown", key); was?.focus?.(); };
    const key = (e) => { if (e.key === "Escape" && $("dialog").hidden) close(); };
    back.hidden = false;
    document.addEventListener("keydown", key);
    $(closer).onclick = close;
    back.onclick = (e) => { if (e.target === back) close(); };
    $(closer).focus();
    return close;
  }
  // the bank: the pictures, the texts, the mailings to come and those of before - one window
  const STATES = {queued: "запланирована", paused: "на паузе", done: "отправлена", failed: "не отправлена", cancelled: "отменена"};
  const premium = (x) => x.entities.some((e) => e._ === CUSTOM);
  const flat = (text, ents) => el("span", {className: "ct-tile-text"},
    ...formatted(text, ents, null).map((n) => el("span", {className: n.className}, ...n.childNodes)));  // no links in a button
  const thumb = (pic, none) => el("span", {className: "ct-tile-pic"}, pic?.url ? el("img", {src: pic.url, alt: "", loading: "lazy"}) : none);
  const TABS = [["pics", "Пикчи"], ["texts", "Тексты"], ["live", "Текущие"], ["past", "Прошлые"]];
  let bankTab = "pics", bankTurn = 0;
  function openBank(tab) {
    const close = open("ct-bank", "ct-bank-no"), list = $("ct-gallery"), ok = $("ct-bank-ok"), change = $("ct-bank-edit");
    const back = $("ct-bank-back"), no = $("ct-bank-no"), full = $("ct-full");
    const note = (text) => list.replaceChildren(el("p", {className: "muted", textContent: text}));
    const fetched = async (path) => {  // null - the tab was changed (or the window opened again) meanwhile
      const turn = bankTurn;
      try { const data = await call(path); return turn === bankTurn ? data : null; } catch (e) {
        if (turn === bankTurn) note(e.message === "Failed to fetch" ? "Нет связи с сервером" : e.message);
        return null;
      }
    };
    const choose = (tiles, b) => tiles.forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", String(x === b)); });
    const buttons = (word, runs) => {
      ok.textContent = word;
      ok.hidden = !word;
      ok.disabled = change.disabled = true;
      change.hidden = !runs;
      change.title = "";
      back.hidden = !runs;
      back.onclick = close;
      no.hidden = runs;
    };
    function pics() {
      buttons("Прикрепить", false);
      const tiles = [];
      const tile = (pic, seen, sub) => {
        const b = btn("", () => { choose(tiles, b); ok.disabled = false; ok.onclick = () => { close(); set({pic}); }; }, "ct-tile");
        b.setAttribute("aria-pressed", "false");
        b.append(thumb(seen, "🖼️"), el("b", {textContent: pic.title}), el("span", {textContent: sub}));
        tiles.push(b);
      };
      for (const m of s.data.matches || []) {  // a series: every send takes the picture of its own day
        tile({series: m.series, title: m.title}, m.days[0], m.days.length ? `На ${m.days.map((d) => short(d.date)).join(", ")} · меняется сама` : "Новых пикч пока нет");
      }
      for (const p of s.data.pics) tile(p, p, `№${p.id}`);
      const add = btn("", () => { close(); choosePic(true); }, "ct-tile add");
      add.append(el("span", {className: "ct-tile-pic", textContent: "+"}), el("b", {textContent: "Новая пикча"}), el("span", {textContent: "С компьютера сразу в банк"}));
      list.replaceChildren(add, ...tiles);
    }
    async function texts() {  // a card opens the whole text; from there it goes into the field
      buttons("", false);
      note("Загружаю…");
      const data = await fetched("/api/content/texts");
      if (!data) return;
      let from = null;
      const whole = (x) => {
        list.hidden = Boolean(x);
        full.hidden = ok.hidden = back.hidden = !x;
        if (!x) { from?.focus(); return; }
        $("ct-full-premium").hidden = !premium(x);
        $("ct-full-text").replaceChildren(...formatted(x.plain, x.entities, null));
        $("ct-full-text").scrollTop = 0;
        ok.textContent = "Вставить";
        ok.disabled = false;
        ok.onclick = () => { close(); editor.put(x.plain, x.entities, {from: 0, to: s.text.length}); s.down = true; draw(); };
        back.onclick = () => whole(null);
        ok.focus();
      };
      if (!data.texts.length) { note("Банк пуст"); return; }
      list.replaceChildren(...data.texts.map((x) => {
        const b = btn("", () => { from = b; whole(x); }, "ct-tile");
        b.append(el("b", {textContent: x.title || x.plain.trim().split("\n")[0] || `Текст №${x.id}`}), flat(x.plain, x.entities),
          ...(premium(x) ? [el("span", {className: "ct-tag", textContent: "Premium-эмодзи"})] : []), el("span", {textContent: `№${x.id}`}));
        return b;
      }));
    }
    async function runs(live) {
      buttons("Скопировать", true);
      note("Загружаю…");
      const data = await fetched("/api/content/mailings");
      if (!data) return;
      const own = data.mailings.filter((m) => m.live === live), busy = data.mailings.filter((m) => m.live).map((m) => m.name.toLowerCase());
      const tiles = own.map((m) => {
        const b = btn("", () => {
          choose(tiles, b);
          ok.disabled = false;
          ok.onclick = () => { close(); copy(m, busy); };
          change.disabled = !live;
          change.title = live ? "" : "Уже завершена — скопируйте";
          change.onclick = () => { close(); edit(m); };
        }, "ct-tile run");
        b.setAttribute("aria-pressed", "false");
        b.append(thumb(m.pic?.url ? m.pic : m.kept ? {url: m.kept} : null, m.series || m.lost ? "🖼️" : "📝"), el("b", {textContent: m.name || `№${m.id}`}), el("span", {textContent: `${m.title} · ${m.words}`}),
          flat(m.text, m.entities), el("span", {textContent: `№${m.id} · ${m.paused ? STATES.paused : STATES[m.state] || m.state}${m.live && !m.paused && m.at ? ` на ${m.at}` : ""}`}));
        return b;
      });
      if (tiles.length) list.replaceChildren(...tiles); else note(live ? "Запланированных рассылок нет" : "Прошлых рассылок нет");
    }
    function turn(to) {
      bankTab = to;
      bankTurn++;
      list.hidden = false;
      full.hidden = true;
      list.scrollTop = 0;
      list.classList.toggle("texts", to !== "pics");
      $("ct-bank-tabs").replaceChildren(...TABS.map(([key, name]) => {
        const b = btn(name, () => turn(key), key === bankTab ? "on" : "");
        b.setAttribute("role", "tab");
        b.setAttribute("aria-selected", String(key === bankTab));
        return b;
      }));
      if (to === "pics") pics(); else if (to === "texts") texts(); else runs(to === "live");
    }
    turn(tab);
  }

  // ---- the whole choice of the page: cleared, given back, taken from a mailing
  const BLANK = {mode: "once", days: [], dates: [], times: [], text: "", ents: [], pic: null, target: null, button: false, label: LABEL, color: "success", edit: null, name: "", link: ""};
  const snapshot = () => ({...Object.fromEntries(Object.keys(BLANK).map((k) => [k, s[k]])), name: $("ct-name").value, link: $("ct-link").value});
  const pristine = () => { const is = snapshot(); return Object.keys(BLANK).every((k) => JSON.stringify(is[k]) === JSON.stringify(BLANK[k])); };
  function apply(from) {
    const {name, link, ...rest} = {...BLANK, ...from};
    $("ct-name").value = name;
    $("ct-link").value = link;
    $("ct-url").value = "";
    $("ct-note").hidden = true;
    set({...rest, sel: null, linked: false, down: true});
  }
  function reset() {
    const was = snapshot();
    apply({});
    toast("Отправлено в утиль, вы восхитительны!", {ms: 10000, action: {label: "Вернуть", run: () => apply(was)}});
  }
  function formOf(m) {
    const form = m.form || {mode: "once", days: [], dates: [], times: []};
    return {mode: form.mode, days: form.days, dates: form.dates, times: form.times, text: m.text, ents: m.entities, name: m.name,
      pic: m.pic || (m.series ? {series: m.series, title: `Актуал матч ${m.series.toUpperCase()}`}
        : m.lost && m.kept ? {gone: true, title: "Прежняя пикча", url: m.kept} : null),
      target: s.data.targets.some((x) => x.code === m.target && x.ready) ? m.target : null, link: m.link, button: Boolean(m.link), label: m.label || LABEL, color: m.color || "success"};
  }
  function copy(m, busy) {
    const form = formOf(m), lost = [], first = iso(now());
    if (!m.form) lost.push("расписание");
    if (form.mode === "regular" && form.dates.length) {  // «каждое 25-е число»: from the nearest such day on
      form.dates = form.dates.map((k) => {
        const d = day(k), at = now();
        for (let i = 0; i < 14; i++) {
          const x = new Date(at.getFullYear(), at.getMonth() + i, d.getDate());
          if (x.getDate() === d.getDate() && iso(x) >= first) return iso(x);
        }
        return k;
      });
    } else if (form.dates.some((k) => k < first)) { form.dates = form.dates.filter((k) => k >= first); lost.push("прошедшая дата"); }
    if (m.lost) lost.push("пикча: её уже нет в банке");
    if (!form.target) lost.push("адрес");
    if (form.name && busy.includes(form.name.toLowerCase())) {
      const base = form.name;
      for (let i = 1; busy.includes(form.name.toLowerCase()); i++) {
        const mark = i === 1 ? " (копия)" : ` (копия ${i})`;
        form.name = base.slice(0, 50 - mark.length) + mark;
      }
    }
    apply(form);
    toast(lost.length ? `Рассылка скопирована. Не перенеслось: ${lost.join(", ")}` : "Рассылка скопирована", {ms: 6000});
  }
  function edit(m) {
    apply(formOf(m));
    s.edit = {id: m.id, name: m.name, words: m.words, at: m.at, form: Boolean(m.form), paused: m.paused, first: whenKey(), series: m.series};
    if (m.lost) toast("Пикчи этой рассылки уже нет в банке: выберите другую", {bad: true, ms: 8000});
    draw();
  }
  function drawSettings() {
    $("ct-sending").checked = s.data.sending;
    $("ct-sending-word").textContent = s.data.sending ? "Отправка с сайта включена" : "Отправка с сайта выключена";
  }
  async function openSettings() {
    const note = (text) => { $("settings-error").textContent = text; $("settings-error").hidden = !text; };
    note("");
    $("ct-sending").disabled = true;
    open("settings-box", "settings-close");
    try {
      if (!s.data) await load();
      $("ct-sending").disabled = false;
      drawSettings();
    } catch (e) { note(e.message); }
    $("ct-sending").onchange = (e) => {
      const on = e.target.checked;
      const flip = async () => {
        try { s.data.sending = (await call("/api/content/sending", {on})).sending; note(""); } catch (err) { note(err.message); }
        drawSettings();
        if (bound) draw();
      };
      if (!on) { flip(); return; }
      e.target.checked = false;
      ask("Включить отправку? Рассылки пойдут настоящим игрокам", flip);
    };
  }

  // ---- the picture of the computer: any format the browser reads, as JPG; the bank gets it by its button
  let toBank = false;
  function choosePic(bank) { toBank = bank; $("ct-file").click(); }
  async function save() {  // to the bank: CBC makes a card of it in cbcdb, then it can be sent
    const pic = s.pic;
    if (s.saving || !(pic?.own || pic?.gone)) return;
    s.saving = true;
    fail(null);
    draw();
    try {
      pic.file ||= pic.blob || await (await fetch(pic.url, {credentials: "same-origin"})).blob();
      pic.made ||= await call(`/api/content/pic?title=${encodeURIComponent(pic.title.replace(/\.jpg$/, ""))}`, pic.file);  // again after a lost answer: only asked about
      let is = "wait";
      for (let i = 0; i < 60 && is === "wait"; i++) {
        await new Promise((r) => setTimeout(r, 1500));
        is = (await call(`${pic.made.url}/state`)).state;
      }
      if (is === "failed") { pic.made = null; throw new Error("Telegram не принял пикчу, попробуйте другую"); }
      if (is === "wait") throw new Error("Пикча ещё сохраняется: Autocash не ответил за полторы минуты, она появится в банке позже");
      const {id, title, url} = pic.made;
      await load();
      s.saving = false;
      if (s.pic === pic) set({pic: {id, title, url}});
      toast("Пикча добавлена в банк, вы восхитительны!", {ms: 5000});
    } catch (e) { fail(e); }
    s.saving = false;
    draw();
  }
  function peek(on) {  // the painting behind the empty field without the blur, until anything else is touched
    $("ct-drop").classList.toggle("clear", on);
    $("ct-peek").setAttribute("aria-pressed", String(on));
  }
  function take(file, bank = false) {
    if (!file) return;
    const url = URL.createObjectURL(file), im = new Image();
    im.onerror = () => { URL.revokeObjectURL(url); fail(new Error(`Не картинка: ${file.name}`)); };
    im.onload = () => {
      const k = Math.min(1, 2560 / Math.max(im.width, im.height));
      const c = Object.assign(document.createElement("canvas"), {width: Math.round(im.width * k), height: Math.round(im.height * k)});
      const g = c.getContext("2d");
      g.fillStyle = "#fff";
      g.fillRect(0, 0, c.width, c.height);
      g.drawImage(im, 0, 0, c.width, c.height);
      URL.revokeObjectURL(url);
      c.toBlob((blob) => {
        if (!blob) { fail(new Error(`Не картинка: ${file.name}`)); return; }
        set({pic: {own: true, title: `${file.name.replace(/\.[^.]+$/, "")}.jpg`, url: URL.createObjectURL(blob), blob}});
        if (bank) save();
      }, "image/jpeg", .92);
    };
    im.src = url;
  }

  // the check of CBC before a post: the rights in the channel and FloodWait
  function checked(made) {
    if (made.check?.ok === false) toast(`Пост не уйдёт: ${made.check.error}. Исправьте — проверю снова перед отправкой`, {bad: true, ms: 15000});
    else if (made.check && made.check.ok === null) toast("Проверка прав ещё идёт: без них пост не уйдёт", {ms: 8000});
    return made.check?.ok !== false;
  }
  function sendNow() {
    const n = s.made.runs.length * uniq(s.times).length;
    ask(`Отправить прямо сейчас?${s.mode === "once" ? n > 1 ? " Все запланированные отправки будут сняты" : " Запланированная отправка будет снята"
      : " Расписание не изменится"}`, async () => {
      if (s.busy || !s.made) return;
      s.busy = true;
      fail(null);
      drawSend();
      try { s.made = await call("/api/content/now", {token: s.token}); checked(s.made); } catch (e) { fail(e); }
      s.busy = false;
      drawSend();
    });
  }

  async function send() {
    if (s.busy) return;
    if (s.made?.edited) return;
    if (s.made) { if (!s.made.now && !s.made.cancelled) sendNow(); return; }
    if (why() === OFF) { openSettings(); return; }
    if (why()) return;
    s.busy = true;
    s.token ||= crypto.randomUUID();  // a repeat after a lost answer makes no second mailing
    fail(null);
    drawSend();
    try {
      const name = $("ct-name").value.trim(), body = {token: s.token, mode: s.mode, days: s.days, dates: s.dates, times: s.times,
        name, text: s.text, entities: s.ents, pic: s.pic?.id ?? null, series: s.pic?.series ?? null, target: s.target,
        link: hasButton() ? $("ct-link").value.trim() : "", label: s.label.trim(), color: s.color};
      if (s.edit) {
        const was = s.edit, keep = [...(keptWhen() ? ["when"] : []), ...(s.pic?.series && s.pic.series === s.edit.series ? ["pic"] : [])];
        const words = keptWhen() ? was.words : `${when()} ${uniq(s.times).join(", ")}`;
        s.made = {...await call("/api/content/edit", {...body, id: was.id, keep}), edited: true};
        const {same, runs} = s.made, own = `№${was.id}`;
        // the next change edits the same mailing; several made of one - they are edited from the list
        s.edit = runs.length === 1 ? {...was, id: runs[0].id, at: runs[0].at, name, words, form: was.form || !keptWhen(), first: whenKey(), series: s.pic?.series ?? null} : null;
        if (checked(s.made)) toast(same ? `${name ? `«${name}»` : own} сохранено, вы восхитительны!`
          : `${name ? `«${name}»` : own} сохранено, новый номер: ${runs.map((x) => `№${x.id}`).join(", ")}. Вы восхитительны!`, {ms: 6000});
      } else {
        s.made = await call("/api/content/send", body);
        const many = !name && s.made.runs.length > 1;
        if (checked(s.made)) toast(`${name ? `«${name}»` : s.made.runs.map((x) => `№${x.id}`).join(", ")} ${many ? "будут отправлены" : "будет отправлено"}, вы восхитительны!`, {ms: 5000});
      }
    } catch (e) { fail(e); }
    s.busy = false;
    draw();
  }

  async function undo() {
    const made = s.made;
    try {
      const {states} = await call("/api/content/cancel", {ids: made.runs.map((r) => r.id)});
      made.cancelled = true;
      s.edit = null;
      made.runs = made.runs.map((r) => ({...r, at: {ok: "отменена", closed: "уже завершена", missing: "не найдена"}[states[r.id]] || states[r.id]}));
    } catch (e) { fail(e); }
    draw();
  }

  function bind() {
    // Digits only, up to the first one that leads past the limits: 31 days, 12 months, 23 hours, 59 minutes
    const within = (part, low, high) => (part.length < 2 ? Number(part) <= Math.floor(high / 10) : Number(part) >= low && Number(part) <= high);
    const digits = (input, sizes, sep, limits) => {
      let g = "";
      for (const c of input.value.replace(/\D/g, "").slice(0, sizes.reduce((a, b) => a + b))) {
        const more = g + c, i = g.length >> 1, limit = limits[i];
        if (limit && !within(more.slice(i * 2), ...limit)) break;
        g = more;
      }
      let at = 0;
      input.value = sizes.map((n) => { const p = g.slice(at, at + n); at += n; return p; }).filter(Boolean).join(sep);
      return at === g.length;
    };
    const bad = (input, is) => input.classList.toggle("bad", is);
    $("ct-date").oninput = (e) => {
      const ok = digits(e.target, [2, 2, 4], ".", [[1, 31], [1, 12]]);
      const [d, m, y] = e.target.value.split(".").map(Number), k = ok ? new Date(y, m - 1, d) : null;
      const real = ok && full(k) === e.target.value && iso(k) >= iso(now());
      bad(e.target, ok && !real);
      if (real) set({dates: uniq([...s.dates.slice(0, -1), iso(k)])});
    };
    $("ct-time").oninput = (e) => {
      const ok = digits(e.target, [2, 2], ":", [[0, 23], [0, 59]]), [h, m] = e.target.value.split(":").map(Number), real = ok && h < 24 && m < 60;
      bad(e.target, ok && !real);
      if (real) { const t = e.target.value; set({times: [...s.times.slice(0, -1).filter((x) => x !== t), t]}); }
    };
    for (const id of ["ct-date", "ct-time"]) $(id).onblur = (e) => { bad(e.target, false); drawWhen(); };
    const pop = (id, other, make) => (e) => {
      e.stopPropagation();
      $(other).hidden = true;
      $(id).hidden = !$(id).hidden;
      if (!$(id).hidden) make();
    };
    $("ct-cal-open").onclick = pop("ct-cal", "ct-clock", () => {
      const d = s.dates.length ? day(s.dates[0]) : now();
      s.view = new Date(d.getFullYear(), d.getMonth(), 1);
      drawCal();
    });
    $("ct-clock-open").onclick = pop("ct-clock", "ct-cal", drawClock);
    for (const id of ["ct-cal", "ct-clock"]) $(id).onclick = (e) => e.stopPropagation();
    document.addEventListener("click", () => { $("ct-cal").hidden = $("ct-clock").hidden = true; });
    $("ct-mode").onclick = () => set({mode: s.mode === "once" ? "regular" : "once"});
    for (const id of ["ct-days", "ct-times", "ct-targets"]) slide($(id));
    $("ct-name").oninput = () => set({});
    $("ct-link").oninput = () => set({button: s.button && Boolean($("ct-link").value.trim())});
    $("ct-link").onkeydown = (e) => { if (e.key === "Enter" && !s.button) $("ct-button").click(); };
    const text = $("ct-text");
    const select = () => {  // what is selected in the text; it is kept while the address is typed
      if (document.activeElement !== text) return;
      const at = editor.selection(), part = s.text.slice(at.from, at.to);
      const from = at.from + part.length - part.trimStart().length, to = from + part.trim().length;
      const sel = to > from ? {from, to} : null;
      if (sel?.from === s.sel?.from && sel?.to === s.sel?.to) return;
      s.sel = sel;
      s.linked = false;
      $("ct-url").value = linkAt(sel)?.url || "";
      drawLink();
    };
    document.addEventListener("selectionchange", select);
    $("ct-url").oninput = () => { s.linked = false; drawLink(); };
    $("ct-url").onkeydown = (e) => { if (e.key === "Enter") $("ct-link-ok").click(); };
    $("ct-link-ok").onclick = () => {
      if (s.linked || !s.sel) return;
      const raw = $("ct-url").value.trim(), {from, to} = s.sel, url = raw ? addressOf(raw) : null;
      if (raw && !url) return;
      const kept = s.ents.filter((e) => !(e._ === TEXT_URL && e.offset < to && e.offset + e.length > from));
      s.linked = Boolean(url);
      set({ents: url ? [...kept, {_: TEXT_URL, offset: from, length: to - from, url}] : kept});
    };
    const menu = (on) => { $("ct-menu").hidden = !on; $("ct-pic-load").setAttribute("aria-expanded", String(on)); };
    $("ct-pic-load").onclick = (e) => { e.stopPropagation(); menu($("ct-menu").hidden); };
    document.addEventListener("click", () => menu(false));
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") menu(false); });
    $("ct-from-bank").onclick = () => openBank("pics");
    $("ct-list").onclick = () => openBank("live");
    $("ct-reset").onclick = reset;
    $("ct-editing-off").onclick = () => apply({});
    $("ct-from-file").onclick = () => choosePic(false);
    $("ct-file").onchange = (e) => { take(e.target.files[0], toBank); e.target.value = ""; };
    $("ct-to-bank").onclick = save;
    $("ct-peek").onclick = () => peek(!$("ct-drop").classList.contains("clear"));
    for (const type of ["pointerdown", "keydown", "focusin", "dragenter"]) {
      document.addEventListener(type, (e) => { if (e.target !== $("ct-peek")) peek(false); }, true);
    }
    $("ct-pic-del").onclick = () => set({pic: null});
    const drop = $("ct-drop");
    drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
    drop.ondragleave = () => drop.classList.remove("over");
    drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); take(e.dataTransfer.files[0]); };
    $("ct-label").oninput = () => set({label: $("ct-label").value});
    const ok = $("ct-button"), colors = $("ct-colors");
    let press = null, long = false;
    const palette = (on) => {
      if (on) {
        colors.replaceChildren(...COLORS.map(([key, name]) => {
          const b = btn("", () => { set({color: key}); palette(false); ok.focus(); }, key === s.color ? "on" : "");
          b.setAttribute("role", "menuitemradio");
          b.setAttribute("aria-checked", String(key === s.color));
          b.append(el("i", {className: `c-${key}`}), name);
          return b;
        }));
      }
      colors.hidden = !on;
    };
    ok.onclick = () => {
      if (long) { long = false; return; }  // the end of a long press
      if (!s.button && !addressOf($("ct-link").value.trim())) $("ct-link").focus(); else set({button: !s.button});
    };
    ok.onpointerdown = (e) => {
      long = false;
      if (e.button === 0) press = setTimeout(() => { long = true; palette(true); }, 450);
    };
    for (const type of ["pointerup", "pointerleave", "pointercancel"]) ok.addEventListener(type, () => clearTimeout(press));
    ok.oncontextmenu = (e) => { e.preventDefault(); if (!ok.disabled) palette(true); };
    ok.onkeydown = (e) => { if (e.key === "ArrowDown") { e.preventDefault(); palette(true); colors.firstChild.focus(); } };
    colors.onkeydown = (e) => {
      const to = {ArrowDown: "nextSibling", ArrowUp: "previousSibling"}[e.key];
      if (to) { e.preventDefault(); document.activeElement[to]?.focus(); }
    };
    document.addEventListener("pointerdown", (e) => { if (!colors.contains(e.target)) palette(false); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") palette(false); });
    $("ct-text-bank").onclick = () => openBank("texts");
    Emoji.panel({button: $("ct-smile"), box: $("ct-emoji"), tabs: $("ct-emoji-tabs"), title: $("ct-emoji-title"),
      grid: $("ct-emoji-grid"), pick: (e) => editor.emoji(e)});
    $("ct-msg-text").onclick = (e) => { if (!e.target.closest("a")) editor.focus(); };
    $("ct-send").onclick = send;
    $("ct-undo").onclick = undo;
    $("ct-again").onclick = () => set({edit: null});
  }

  // A row is turned by dragging, the wheel or a finger; a drag is not a click.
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
    row.addEventListener("dragstart", (e) => e.preventDefault());
    row.addEventListener("wheel", (e) => {
      if (row.scrollWidth <= row.clientWidth || e.ctrlKey) return;
      e.preventDefault();
      row.scrollLeft += (Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY) * (e.deltaMode ? 30 : 1);
    }, {passive: false});
  }

  let bound = false;
  async function load() {
    const data = await call("/api/content");
    s.clock = performance.now();
    s.data = data;
  }
  async function show() {
    if (!bound) {
      bound = true;
      editor = Editor($("ct-text"), {get: () => ({text: s.text, ents: s.ents}), change: typed, image: take});
      bind();
    }
    try {
      await load();
      try { await Emoji.load(call); } catch { /* the usual emoji are shown in the places of the custom ones */ }
      editor.redraw();
      fail(null);
      const first = $("ct-times").childElementCount === 0;
      draw();
      if (first) $("ct-times").scrollLeft = $("ct-times").scrollWidth * now().getHours() / 24;
      watch();
    } catch (e) { fail(e); }
  }
  // the emoji sent to «Добавить источник»: told once when all of them are read, also of those done while the page was closed
  const SEEN = "ct-emoji-seen", WATCH_MS = 5000;
  let watching = null, seen = null;
  try { seen = localStorage.getItem(SEEN); } catch { /* the storage is off */ }
  async function watch() {
    clearTimeout(watching);
    if (state.page !== "content") return;
    try {
      const now = await call(`/api/content/emoji/state${seen ? `?since=${encodeURIComponent(seen)}` : ""}`);
      if (now.done && !now.waiting) {
        seen = now.done;
        try { localStorage.setItem(SEEN, seen); } catch { /* the storage is off */ }
        if (now.got) { await Emoji.load(call); editor.redraw(); }
        if (!now.got) toast("Эмодзи не скачались: набор не найден", {bad: true, ms: 8000});
        else toast(now.got < now.total ? `Эмодзи добавлены: ${now.got} из ${now.total}` : "Эмодзи добавлены", {ms: 8000});
      }
    } catch { /* the next look */ }
    clearTimeout(watching);
    watching = setTimeout(watch, WATCH_MS);
  }
  $("settings").onclick = openSettings;
  return {show, state: s};
})();
