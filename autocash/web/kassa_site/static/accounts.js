"use strict";
// The tab Accounts (README.md, D-AW-3, D-POOL-SW-1): the accounts in the second level of the sidebar; the page of an
// account - a pinned head bar (TGID, username, role, date added: a click copies, the username opens Telegram) and
// the parameters in lines: Autosup Away (common / own + a switch; a double click - the templates), Autosup,
// Outbox (the right to write), the working hours (a double click - edit).

(() => {
  const el = (tag, props = {}, ...kids) => {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...kids.filter((k) => k !== null && k !== undefined));
    return node;
  };
  const $ = (id) => document.getElementById(id);
  const STATES = {active: "в пуле", paused: "пауза", restricted: "ограничен", disconnected: "не подключён",
    lost: "потерян"};
  const acc = {data: null, current: null};

  async function call(url, body) {
    const res = await fetch(url, body === undefined ? {credentials: "same-origin", cache: "no-store"} : {
      method: "POST", credentials: "same-origin", cache: "no-store",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    if (res.status === 401) { location.reload(); throw new Error("login"); }
    const data = await res.json().catch(() => ({error: "Ошибка сервера"}));
    if (!res.ok) throw new Error(data.error || "Ошибка");
    return data;
  }

  let toastTimer = null;
  function toast(text, bad) {
    const t = $("toast");
    t.textContent = text;
    t.className = "toast" + (bad ? " bad" : "");
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, 2200);
  }

  async function change(body, done) {
    try {
      acc.data = await call("/api/account", body);
      draw();
      toast(done || "Сохранено");
      return true;
    } catch (e) {
      toast(e.message, true);
      draw();
      return false;
    }
  }

  const current = () => acc.data.accounts.find((a) => a.id === acc.current);

  // ---- the second level of the sidebar -----------------------------------------------------------------------
  function list() {
    const nav = $("acc-list");
    nav.replaceChildren(...acc.data.accounts.map((a) => {
      const b = el("button", {type: "button", className: "nav2-item" + (a.id === acc.current ? " active" : "")},
        el("span", {className: "nav2-title", textContent: a.title}),
        el("span", {className: "nav2-sub", textContent: a.kind === "bot" ? "бот" : (a.role || "аккаунт")}));
      b.onclick = () => open(a.id);
      return b;
    }));
  }

  function open(id) {
    acc.current = id;
    history.replaceState(null, "", `#accounts/${id}`);
    draw();
  }

  // ---- the pieces of a line ----------------------------------------------------------------------------------
  function toggle(on, disabled, onchange) {
    const input = el("input", {type: "checkbox", checked: on, disabled});
    input.onchange = () => onchange(input.checked, input);
    const sw = el("label", {className: "switch" + (disabled ? " disabled" : ""), title: on ? "Включено" : "Выключено"},
      input, el("span", {className: "slider"}));
    sw.addEventListener("dblclick", (e) => e.stopPropagation());  // the switch is not the line
    return sw;
  }

  function segmented(options, value, disabled, onpick) {
    const box = el("div", {className: "seg" + (disabled ? " disabled" : "")});
    for (const [key, label] of options) {
      const b = el("button", {type: "button", className: key === value ? "on" : "", textContent: label, disabled});
      b.onclick = () => { if (key !== value) onpick(key); };
      box.append(b);
    }
    box.addEventListener("dblclick", (e) => e.stopPropagation());
    return box;
  }

  function line(name, hint, value, controls, ondouble) {
    const row = el("div", {className: "param" + (ondouble ? " editable" : "")},
      el("div", {className: "param-name"}, el("span", {textContent: name}),
        hint ? el("span", {className: "param-hint", textContent: hint}) : null),
      el("div", {className: "param-value"}, value),
      el("div", {className: "param-controls"}, ...controls));
    if (ondouble) {
      row.title = "Двойной клик — редактировать";
      row.addEventListener("dblclick", ondouble);
    }
    return row;
  }

  // ---- the head bar ------------------------------------------------------------------------------------------
  function chip(label, value, onclick, cls) {
    const b = el("button", {type: "button", className: "chip " + (cls || ""), disabled: !value},
      el("span", {className: "chip-k", textContent: label}), el("span", {className: "chip-v", textContent: value || "—"}));
    if (value) b.onclick = onclick;
    return b;
  }

  async function copy(text, what) {
    try {
      await navigator.clipboard.writeText(text);
      toast(`${what} скопирован: ${text}`);
    } catch (e) {
      toast("Браузер не дал скопировать", true);
    }
  }

  function headBar(a) {
    const user = a.username ? `@${a.username}` : null;
    return el("header", {className: "acc-head"},
      el("div", {className: "acc-title"}, el("h2", {textContent: a.title}),
        el("span", {className: "badge " + (a.state === "active" ? "good" : "warn"), textContent: STATES[a.state] || a.state}),
        el("span", {className: "badge", textContent: a.kind === "bot" ? "бот" : "аккаунт"})),
      el("div", {className: "chips"},
        chip("TGID", a.id, () => copy(a.id, "TGID"), "mono"),
        chip("username", user, () => window.open(`https://t.me/${encodeURIComponent(a.username)}`, "_blank", "noopener")),
        chip("role", a.role, () => copy(a.role, "Роль")),
        chip("добавлен", a.added, () => copy(a.added, "Дата"))));
  }

  // ---- the page of an account --------------------------------------------------------------------------------
  function draw() {
    if (!acc.data) return;
    if (!current()) acc.current = acc.data.accounts.length ? acc.data.accounts[0].id : null;
    list();
    const box = $("acc-panel");
    const a = current();
    if (!a) { box.replaceChildren(el("p", {className: "muted pad", textContent: "Аккаунтов нет"})); return; }
    const bot = a.kind === "bot";
    const away = a.away;
    const awayValue = bot ? "бот отвечает меню, away не шлёт"
      : !away.on ? "выключен" : away.mode === "own" ? "свой шаблон" : "общий шаблон";
    const rows = el("section", {className: "params"},
      line("Autosup Away", "ответ вне рабочего времени", el("span", {className: away.on && !bot ? "" : "dim", textContent: awayValue}), [
        segmented([["common", "Общий"], ["own", "Свой"]], away.mode, bot,
          (mode) => change({account: a.id, away: {mode}}, mode === "own" ? "Away: свой шаблон" : "Away: общий шаблон")),
        toggle(away.on && !bot, bot, (on) => change({account: a.id, away: {on}}, on ? "Away включён" : "Away выключен")),
      ], bot ? null : () => templates(a)),
      line("Autosup", "ведёт диалоги игроков", el("span", {className: a.autosup ? "" : "dim", textContent: bot ? "бот — своё меню" : a.autosup ? "включён" : "выключен"}), [
        toggle(a.autosup && !bot, bot, (on, input) => {
          if (on && !confirm(`Включить Autosup на «${a.title}»? Он начнёт отвечать игрокам.`)) { input.checked = false; return; }
          change({account: a.id, autosup: on}, on ? "Autosup включён" : "Autosup выключен");
        }),
      ]),
      line("Outbox", "право писать сообщения", el("span", {className: a.outbox ? "" : "bad", textContent: a.outbox ? "пишет" : "не пишет"}), [
        toggle(a.outbox, false, (on, input) => {
          if (!on && !confirm(`Запретить «${a.title}» писать? Outbox ничего не отправит через этот аккаунт, ` +
            "задачи для его личек будут ждать.")) { input.checked = true; return; }
          change({account: a.id, outbox: on}, on ? "Outbox: пишет" : "Outbox: не пишет");
        }),
      ]),
      line("Рабочее время", {site: "задано на сайте", file: "account.yaml", default: "по умолчанию", broken: "ошибка"}[a.hours.source],
        el("span", {textContent: a.hours.text}), [], () => hoursDialog(a)));
    box.replaceChildren(headBar(a), rows,
      el("p", {className: "muted pad", textContent: "Двойной клик по строке — редактирование. Переключатели действуют сразу, без перезапуска."}));
  }

  // ---- the dialogs -------------------------------------------------------------------------------------------
  function dialog(title, body, onsave) {
    const d = $("modal");
    const status = el("span", {className: "modal-status"});
    const save = el("button", {type: "button", className: "primary", textContent: "Сохранить"});
    const close = el("button", {type: "button", className: "ghost", textContent: "Закрыть"});
    close.onclick = () => d.close();
    save.onclick = async () => {
      save.disabled = true;
      status.textContent = "Сохраняю…";
      const ok = await onsave();
      save.disabled = false;
      status.textContent = "";
      if (ok) d.close();
    };
    d.replaceChildren(el("h3", {textContent: title}), body, el("div", {className: "modal-actions"}, status, close, save));
    d.showModal();
  }

  function counted(value, max) {
    const area = el("textarea", {className: "acc-text", value, rows: 8, maxLength: max + 200});
    const c = el("span", {className: "acc-count"});
    const upd = () => { c.textContent = `${area.value.length} / ${max}`; c.classList.toggle("over", area.value.length > max); };
    area.addEventListener("input", upd);
    upd();
    return [area, c];
  }

  function templates(a) {
    const max = acc.data.max;
    const ownStart = a.away.text || acc.data.common;  // no own text yet: start from the common one
    const [own, ownCount] = counted(ownStart, max);
    const [common, commonCount] = counted(acc.data.common, max);
    const users = acc.data.accounts.filter((x) => x.kind !== "bot" && x.away.on && x.away.mode === "common").map((x) => x.title);
    const body = el("div", {className: "modal-body"},
      el("label", {className: "field"}, el("span", {textContent: `Свой шаблон «${a.title}»`}), own, ownCount),
      el("label", {className: "field"},
        el("span", {textContent: "Общий шаблон — для всех аккаунтов в режиме «Общий»" + (users.length ? ` (${users.join(", ")})` : "")}),
        common, commonCount));
    dialog("Шаблоны Autosup Away", body, async () => {
      if (common.value !== acc.data.common && !(await change({common: common.value}, "Общий шаблон сохранён"))) return false;
      if (own.value !== ownStart) return change({account: a.id, away: {text: own.value}}, "Шаблоны сохранены");
      return true;
    });
  }

  function hoursDialog(a) {
    const h = a.hours;
    const start = el("input", {type: "time", value: h.start, step: 300});
    const end = el("input", {type: "time", value: h.end === "24:00" ? "23:59" : h.end, step: 300});
    const days = acc.data.days.map((name, i) => {
      const box = el("input", {type: "checkbox", checked: h.days.includes(i)});
      return [box, el("label", {className: "day"}, box, el("span", {textContent: name}))];
    });
    const reset = el("button", {type: "button", className: "ghost", textContent: "Вернуть account.yaml",
      disabled: h.source !== "site"});
    reset.onclick = async () => { if (await change({account: a.id, hours: null}, "Рабочее время из account.yaml")) $("modal").close(); };
    const body = el("div", {className: "modal-body"},
      el("div", {className: "hours-row"}, el("label", {className: "field"}, el("span", {textContent: "С (МСК)"}), start),
        el("label", {className: "field"}, el("span", {textContent: "До (МСК)"}), end)),
      el("div", {className: "days"}, ...days.map(([, label]) => label)),
      el("p", {className: "muted", textContent: "Вне этого времени аккаунт отвечает away. Время на сайте важнее account.yaml."}),
      reset);
    dialog(`Рабочее время «${a.title}»`, body, () => {
      const endValue = end.value === "23:59" ? "24:00" : end.value;
      const picked = days.map(([box], i) => (box.checked ? i : -1)).filter((i) => i >= 0);
      return change({account: a.id, hours: {start: start.value, end: endValue, days: picked}}, "Рабочее время сохранено");
    });
  }

  async function show() {
    const m = location.hash.match(/^#accounts\/(\d+)/);
    if (m) acc.current = m[1];
    try {
      acc.data = await call("/api/accounts");
      draw();
      if (acc.current) history.replaceState(null, "", `#accounts/${acc.current}`);
    } catch (e) {
      $("acc-panel").replaceChildren(el("p", {className: "error pad", textContent: e.message}));
    }
  }

  window.Accounts = {show};
})();
