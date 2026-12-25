"use strict";
// The tab Accounts (README.md, D-AW-3, D-POOL-SW-1): the accounts in the second level of the sidebar; the page of an
// account - its own head bar (TGID, username, role, date added: a click copies, the username opens Telegram), the
// parameters in lines (Autosup Away, Autosup, Outbox, the working hours) and, to the right, the view of the parameter
// clicked: everything there applies on the fly (the texts - a moment after the typing stops).

(() => {
  const el = (tag, props = {}, ...kids) => {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...kids.filter((k) => k !== null && k !== undefined));
    return node;
  };
  const $ = (id) => document.getElementById(id);
  const STATES = {active: "в пуле", paused: "пауза", restricted: "ограничен", disconnected: "не подключён",
    lost: "потерян"};
  // The lines: by the name, a submodule right under its module (customer, 2026-12-21).
  const PARAMS = [{key: "autosup", name: "Autosup"}, {key: "away", name: "Away", parent: "autosup"},
    {key: "outbox", name: "Outbox"}, {key: "hours", name: "Рабочее время"}];
  const ORDER = (() => {
    const cmp = (a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0);  // Latin before Cyrillic
    const out = [];
    for (const top of PARAMS.filter((x) => !x.parent).sort(cmp)) {
      out.push(top);
      out.push(...PARAMS.filter((x) => x.parent === top.key).sort(cmp));
    }
    return out;
  })();
  const ACCESS = "access";  // the page «Доступы» in the place of an account
  const TYPE_PAUSE_MS = 700;  // a text is saved this long after the last key
  const acc = {data: null, current: null, param: ORDER[0].key, pending: null};

  async function call(url, body) {
    const res = await fetch(url, body === undefined ? {credentials: "same-origin", cache: "no-store"} : {
      method: "POST", credentials: "same-origin", cache: "no-store",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    if (res.status === 401) { location.reload(); throw new Error("login"); }
    const data = await res.json().catch(() => ({error: "Ошибка сервера"}));
    if (!res.ok) throw new Error(data.error || "Ошибка");
    return data;
  }

  let last = null;  // one notice at a time here
  function toast(text, bad) {
    last?.close();
    last = window.toast(text, {bad: Boolean(bad)});
  }

  // A change goes at once. `keepView`: the view on the right stays as it is (a text being typed keeps its caret).
  async function change(body, done, keepView) {
    try {
      acc.data = await call("/api/account", body);
      if (keepView) { list(); rows(); } else draw();
      if (window.App.sync) window.App.sync();
      status(`${done || "Сохранено"} · ${new Date().toLocaleTimeString("ru-RU")}`, false);
      return true;
    } catch (e) {
      toast(e.message, true);
      status(e.message, true);
      if (!keepView) draw();
      return false;
    }
  }

  function status(text, bad) {
    const s = $("view-status");
    if (!s) { if (!bad) toast(text); return; }
    s.textContent = text;
    s.className = "view-status" + (bad ? " bad" : "");
  }

  // A text saved after a pause in the typing; switching away saves it at once.
  function later(body, done) {
    flush();
    acc.pending = {body, done, timer: setTimeout(flush, TYPE_PAUSE_MS)};
    status("Печатаете…", false);
  }

  function flush() {
    const p = acc.pending;
    if (!p) return;
    acc.pending = null;
    clearTimeout(p.timer);
    change(p.body, p.done, true);
  }

  const current = () => (acc.data ? acc.data.accounts.find((a) => a.id === acc.current) : null);

  // ---- the second level of the sidebar -----------------------------------------------------------------------
  function list() {
    $("acc-list").replaceChildren(...acc.data.accounts.map((a) => {
      const b = el("button", {type: "button", className: "nav2-item" + (a.id === acc.current ? " active" : "")},
        el("span", {className: "nav2-title", textContent: a.title}),
        el("span", {className: "nav2-sub", textContent: a.kind === "bot" ? "бот" : (roleText(a.role, a.role_sub) || "аккаунт")}));
      b.onclick = () => window.App.go({page: "accounts", account: a.id});
      return b;
    }));
    if (!window.App.boss) return;
    const b = el("button", {type: "button", className: "nav2-item" + (acc.current === ACCESS ? " active" : "")},
      el("span", {className: "nav2-title", textContent: "Доступы"}), el("span", {className: "nav2-sub", textContent: "роли и разделы"}));
    b.onclick = () => window.App.go({page: "accounts", account: ACCESS});
    $("acc-list").append(b);
  }

  // ---- «Доступы»: which role sees which section (D-WEB-11) ----------------------------------------------------
  function drawAccess(data) {
    const head = el("tr", {}, el("th", {textContent: "Роль"}), ...data.sections.map((s) => el("th", {textContent: s.title})));
    const body = data.rows.map((r) => el("tr", {}, el("td", {textContent: r.title}), ...data.sections.map((s) => {
      const box = toggle(r.open.includes(s.code), r.fixed, async (on, input) => {
        input.disabled = true;
        try {
          drawAccess(await call("/api/access", {row: r.row, section: s.code, on}));
          toast(`${r.title}: ${s.title} — ${on ? "включено" : "выключено"}`);
        } catch (e) { toast(e.message, true); input.checked = !on; input.disabled = false; }
      });
      box.firstChild.setAttribute("aria-label", `${r.title}: ${s.title}`);
      return el("td", {}, box);
    })));
    $("acc-panel").replaceChildren(
      el("header", {className: "acc-head localbar"}, el("div", {className: "acc-title"}, el("h2", {textContent: "Доступы"}))),
      el("section", {className: "switches access"}, el("table", {}, el("thead", {}, head), el("tbody", {}, ...body)),
        el("p", {className: "hint", textContent: data.on
          ? "Изменение действует сразу и пишется в logs. Строки admin и dev не меняются."
          : "Сейчас вход по общему паролю, он открывает всё. Таблица начнёт действовать после /web tg on."})));
  }

  // ---- the pieces --------------------------------------------------------------------------------------------
  function toggle(on, disabled, onchange) {
    const input = el("input", {type: "checkbox", checked: on, disabled});
    input.onchange = () => onchange(input.checked, input);
    const sw = el("label", {className: "switch" + (disabled ? " disabled" : ""), title: on ? "Включено" : "Выключено"},
      input, el("span", {className: "slider"}));
    sw.addEventListener("click", (e) => e.stopPropagation());  // the switch works by itself, it is not the line
    return sw;
  }

  function segmented(options, value, disabled, onpick) {
    const box = el("div", {className: "seg" + (disabled ? " disabled" : "")});
    for (const [key, label] of options) {
      const b = el("button", {type: "button", className: key === value ? "on" : "", textContent: label, disabled});
      b.onclick = (e) => { e.stopPropagation(); if (key !== value) onpick(key); };
      box.append(b);
    }
    return box;
  }

  async function copy(text, what) {
    try {
      await navigator.clipboard.writeText(text);
      toast(`${what} скопирован: ${text}`);
    } catch (e) {
      toast("Браузер не дал скопировать", true);
    }
  }

  function chip(label, value, onclick, cls) {
    const b = el("button", {type: "button", className: "chip " + (cls || ""), disabled: !value},
      el("span", {className: "chip-k", textContent: label}), el("span", {className: "chip-v", textContent: value || "—"}));
    if (value && onclick) b.onclick = onclick;
    return b;
  }

  // ---- the parameters ----------------------------------------------------------------------------------------
  // name, hint, value text (+ its class), quick controls in the line - per parameter of the account `a`.
  function awayControls(a) {
    const bot = a.kind === "bot";
    return [
      segmented([["common", "Общий"], ["own", "Свой"]], a.away.mode, bot,
        (mode) => change({account: a.id, away: {mode}}, mode === "own" ? "Away: свой шаблон" : "Away: общий шаблон")),
      toggle(a.away.on && !bot, bot, (on) => change({account: a.id, away: {on}}, on ? "Away включён" : "Away выключен")),
    ];
  }

  function autosupControl(a) {
    const bot = a.kind === "bot";
    return toggle(a.autosup && !bot, bot, (on, input) => {
      if (on && !confirm(`Включить Autosup на «${a.title}»? Он начнёт отвечать игрокам.`)) { input.checked = false; return; }
      change({account: a.id, autosup: on}, on ? "Autosup включён" : "Autosup выключен");
    });
  }

  function outboxControl(a) {
    return toggle(a.outbox, false, (on, input) => {
      if (!on && !confirm(`Запретить «${a.title}» писать? Outbox ничего не отправит через этот аккаунт, ` +
        "задачи для его личек будут ждать.")) { input.checked = true; return; }
      change({account: a.id, outbox: on}, on ? "Outbox: пишет" : "Outbox: не пишет");
    });
  }

  function describe(a) {
    const bot = a.kind === "bot";
    const away = a.away;
    return {
      away: ["Away", "подмодуль Autosup",
        bot ? "бот отвечает меню" : !away.on ? "выключен" : "",  // on: the switch «Общий / Свой» says it
        away.on && !bot ? "" : "dim", awayControls(a)],
      autosup: ["Autosup", "ведёт диалоги игроков", bot ? "бот — своё меню" : a.autosup ? "включён" : "выключен",
        a.autosup && !bot ? "" : "dim", [autosupControl(a)]],
      outbox: ["Outbox", "право писать сообщения", a.outbox ? "пишет" : "не пишет", a.outbox ? "" : "bad",
        [outboxControl(a)]],
      hours: ["Рабочее время",
        {site: "задано на сайте", file: "account.yaml", default: "по умолчанию", broken: "ошибка"}[a.hours.source],
        a.hours.text, "", []],
    };
  }

  function rows() {
    const a = current();
    const box = $("params");
    if (!a || !box) return;
    const d = describe(a);
    box.replaceChildren(...ORDER.map(({key, parent}) => {
      const [name, hint, value, cls, controls] = d[key];
      const row = el("div", {className: "param" + (parent ? " sub" : "") + (key === acc.param ? " selected" : ""),
        tabIndex: 0},
        el("div", {className: "param-name"}, el("span", {textContent: name}), el("span", {className: "param-hint", textContent: hint})),
        el("div", {className: "param-value"}, el("span", {className: cls, textContent: value})),
        el("div", {className: "param-controls"}, ...controls));
      const pick = () => { if (acc.param !== key) { flush(); acc.param = key; rows(); view(); } };
      row.addEventListener("click", pick);
      row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } });
      return row;
    }));
  }

  // ---- the view on the right ---------------------------------------------------------------------------------
  function counted(value, max, onchange) {
    const area = el("textarea", {className: "acc-text", value, rows: 8, maxLength: max + 200});
    const c = el("span", {className: "acc-count"});
    const upd = () => { c.textContent = `${area.value.length} / ${max}`; c.classList.toggle("over", area.value.length > max); };
    area.addEventListener("input", () => { upd(); onchange(area.value); });
    upd();
    return el("div", {className: "field"}, area, c);
  }

  function viewAway(a, box) {
    if (a.kind === "bot") {
      box.append(el("p", {className: "muted", textContent: "Бот отвечает игрокам своим меню, away он не отправляет."}));
      return;
    }
    const max = acc.data.max;
    const users = acc.data.accounts.filter((x) => x.kind !== "bot" && x.away.on && x.away.mode === "common").map((x) => x.title);
    box.append(
      el("p", {className: "muted", textContent: "Ответ игроку в нерабочее время аккаунта — один раз за нерабочий период."}),
      el("div", {className: "view-controls"}, ...awayControls(a)),
      el("h4", {textContent: "Свой шаблон" + (a.away.mode === "own" ? " — отправляется" : "")}),
      counted(a.away.text, max, (text) => later({account: a.id, away: {text}}, "Свой шаблон сохранён")),
      el("p", {className: "hint", textContent: "Пустой свой шаблон — отправляется общий."}),
      el("h4", {textContent: "Общий шаблон" + (a.away.mode === "common" ? " — отправляется" : "")}),
      counted(acc.data.common, max, (text) => later({common: text}, "Общий шаблон сохранён")),
      el("p", {className: "hint", textContent: "Общий для всех аккаунтов в режиме «Общий»" + (users.length ? `: ${users.join(", ")}.` : ".")}));
  }

  function viewAutosup(a, box) {
    box.append(
      el("p", {className: "muted", textContent: a.kind === "bot" ? "Бот ведёт игроков своим меню, Autosup на нём не работает."
        : "Autosup 1.0 ведёт диалоги игроков в личке аккаунта. Выключен — отвечает только away (вне рабочего времени)."}),
      el("div", {className: "view-controls"}, autosupControl(a), el("span", {textContent: a.autosup && a.kind !== "bot" ? "включён" : "выключен"})),
      el("p", {className: "hint", textContent: "Отладка /asd работает при любом положении."}));
  }

  function viewOutbox(a, box) {
    box.append(
      el("p", {className: "muted", textContent: "Право аккаунта писать сообщения. Выключено — Outbox ничего не отправляет через " +
        "этот аккаунт: задачи для его личек ждут и уходят после включения (проверка раз в 30 с), в группах пишут другие аккаунты пула."}),
      el("div", {className: "view-controls"}, outboxControl(a), el("span", {textContent: a.outbox ? "пишет" : "не пишет"})),
      el("p", {className: "hint", textContent: "Чтение и удаление сообщений не затрагиваются."}));
  }

  function viewHours(a, box) {
    const h = a.hours;
    const start = el("input", {type: "time", value: h.start, step: 300});
    const end = el("input", {type: "time", value: h.end === "24:00" ? "23:59" : h.end, step: 300});
    const days = acc.data.days.map((name, i) => {
      const input = el("input", {type: "checkbox", checked: h.days.includes(i)});
      return [input, el("label", {className: "day"}, input, el("span", {textContent: name}))];
    });
    const save = () => {
      const picked = days.map(([input], i) => (input.checked ? i : -1)).filter((i) => i >= 0);
      if (!start.value || !end.value) return;
      change({account: a.id, hours: {start: start.value, end: end.value === "23:59" ? "24:00" : end.value, days: picked}},
        "Рабочее время сохранено");
    };
    start.onchange = save;
    end.onchange = save;
    for (const [input] of days) input.onchange = save;
    const reset = el("button", {type: "button", className: "ghost", textContent: "Вернуть account.yaml", disabled: h.source !== "site"});
    reset.onclick = () => change({account: a.id, hours: null}, "Рабочее время из account.yaml");
    box.append(
      el("p", {className: "muted", textContent: `Сейчас: ${h.text}. Вне этого времени аккаунт отвечает away.`}),
      el("div", {className: "hours-row"}, el("label", {className: "field"}, el("span", {textContent: "С (МСК)"}), start),
        el("label", {className: "field"}, el("span", {textContent: "До (МСК)"}), end)),
      el("div", {className: "days"}, ...days.map(([, label]) => label)),
      el("p", {className: "hint", textContent: "Время на сайте важнее account.yaml. 23:59 — до конца суток."}),
      reset);
  }

  function view() {
    const a = current();
    const box = $("view");
    if (!a || !box) return;
    const [name, hint] = describe(a)[acc.param];
    const body = el("div", {className: "view-body"});
    ({away: viewAway, autosup: viewAutosup, outbox: viewOutbox, hours: viewHours})[acc.param](a, body);
    box.replaceChildren(
      el("div", {className: "view-head"}, el("h3", {textContent: name}), el("span", {className: "param-hint", textContent: hint})),
      body, el("div", {id: "view-status", className: "view-status", textContent: "Изменения применяются сразу"}));
  }

  // ---- the role: a list of the roles, manager with its second level to the right -------------------------------
  // The site reads the database only: the role picked waits for a restart of Autocash (the mark «Не синхронизировано»
  // of the head bar), Role Manager sets it at the start.
  function roleText(role, sub) {
    return role ? role + (sub ? ` · ${sub}` : "") : null;
  }

  function closeMenu() {
    document.querySelectorAll(".role-menu").forEach((m) => m.remove());
  }
  document.addEventListener("click", closeMenu);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenu(); });

  function roleMenu(a, anchor) {
    closeMenu();
    const want = a.role_pending || {role: a.role, sub: a.role_sub};
    const pick = (role, sub) => {
      closeMenu();
      change({account: a.id, role: {role, sub}}, (role === a.role && (sub || null) === (a.role_sub || null))
        ? "Роль: как в базе" : "Роль ждёт перезапуска Autocash");
    };
    const menu = el("div", {className: "role-menu"});
    menu.addEventListener("click", (e) => e.stopPropagation());
    const subs = el("div", {className: "menu-col sub"});
    const main = el("div", {className: "menu-col"});
    const showSubs = (r) => {
      subs.replaceChildren(...(r.subs || []).map((s) => {
        const b = el("button", {type: "button", className: "menu-item" + (want.role === r.code && want.sub === s.code ? " on" : ""),
          title: s.hint || ""}, el("span", {textContent: s.title}), s.hint ? el("span", {className: "menu-hint", textContent: s.hint}) : null);
        b.onclick = () => pick(r.code, s.code);
        return b;
      }));
      subs.hidden = !r.subs;
    };
    for (const r of acc.data.roles) {
      const b = el("button", {type: "button", className: "menu-item" + (want.role === r.code ? " on" : "") + (r.subs ? " has-sub" : "")},
        el("span", {textContent: r.code}), r.subs ? el("span", {className: "menu-hint", textContent: "›"}) : null);
      b.onmouseenter = () => { showSubs(r); main.querySelectorAll(".menu-item").forEach((x) => x.classList.toggle("open", x === b)); };
      b.onclick = () => (r.subs ? showSubs(r) : pick(r.code, null));
      main.append(b);
    }
    subs.hidden = true;
    const current = acc.data.roles.find((r) => r.code === want.role && r.subs);
    if (current) showSubs(current);
    menu.append(main, subs);
    const box = anchor.getBoundingClientRect();
    menu.style.left = `${box.left}px`;
    menu.style.top = `${box.bottom + 4}px`;
    document.body.append(menu);
  }

  function roleChip(a) {
    const pending = a.role_pending;
    const value = pending ? `${roleText(pending.role, pending.sub)} ⟳` : roleText(a.role, a.role_sub);
    const b = chip("role", value || (a.kind === "bot" ? null : "—"), null, pending ? "pending" : "");
    b.title = pending ? `Сейчас: ${roleText(a.role, a.role_sub) || "—"}. Новая роль применится после перезапуска Autocash`
      : "Сменить роль";
    if (a.kind === "bot") { b.disabled = true; return b; }
    b.disabled = false;
    b.onclick = (e) => { e.stopPropagation(); if (window.App.boss) roleMenu(a, b); else toast("Роли меняют только admin и dev", true); };
    return b;
  }

  // ---- the page ----------------------------------------------------------------------------------------------
  function headBar(a) {
    const user = a.username ? `@${a.username}` : null;
    return el("header", {className: "acc-head localbar"},
      el("div", {className: "acc-title"}, el("h2", {textContent: a.title}),
        el("span", {className: "badge " + (a.state === "active" ? "good" : "warn"), textContent: STATES[a.state] || a.state}),
        el("span", {className: "badge", textContent: a.kind === "bot" ? "бот" : "аккаунт"})),
      el("div", {className: "chips"},
        chip("TGID", a.id, () => copy(a.id, "TGID"), "mono"),
        chip("username", user, () => window.open(`https://t.me/${encodeURIComponent(a.username)}`, "_blank", "noopener")),
        roleChip(a),
        chip("добавлен", a.added, () => copy(a.added, "Дата"))));
  }

  function draw() {
    if (!acc.data) return;
    list();
    const a = current();
    const panel = $("acc-panel");
    if (!a) { panel.replaceChildren(el("p", {className: "muted pad", textContent: "Аккаунтов нет"})); return; }
    panel.replaceChildren(headBar(a),
      el("div", {className: "acc-body"}, el("section", {className: "params", id: "params"}),
        el("aside", {className: "view", id: "view"})));
    rows();
    view();
  }

  async function show(id) {
    flush();
    if (id) acc.current = id;
    try {
      acc.data = await call("/api/accounts");
    } catch (e) {
      $("acc-panel").replaceChildren(el("p", {className: "error pad", textContent: e.message}));
      return;
    }
    if (acc.current === ACCESS && window.App.boss) {
      list();
      try { drawAccess(await call("/api/access")); } catch (e) {
        $("acc-panel").replaceChildren(el("p", {className: "error pad", textContent: e.message}));
      }
      return;
    }
    if (!current()) acc.current = acc.data.accounts.length ? acc.data.accounts[0].id : null;
    if (acc.current && acc.current !== id) {  // the address names the account shown
      history.replaceState(null, "", `/autocash/web/accounts/${acc.current}`);
      window.App.crumbs({page: "accounts", account: acc.current});
    }
    draw();
  }

  window.addEventListener("beforeunload", flush);
  window.Accounts = {show, current: () => acc.current};
})();
