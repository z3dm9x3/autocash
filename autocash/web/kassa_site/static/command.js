"use strict";
// The search of the head bar: a line that starts with «/» is a command of Autocash (D-WEB-10), its answer is a notice.
(() => {
  const input = $("search"), KEY = "ks-commands", POLL_MS = 1500, WAIT_MS = 45000, RESTART_MS = 200000;
  let list = [], at = -1;
  try { list = JSON.parse(sessionStorage.getItem(KEY) || "[]"); } catch { /* the storage is off */ }

  async function call(path, body) {
    const res = await fetch(path, body === undefined ? {credentials: "same-origin", cache: "no-store"} : {method: "POST",
      credentials: "same-origin", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    if (res.status === 401) { location.reload(); throw new Error("Войдите заново"); }
    if (res.status === 404) throw new Error("Сайт обновляется, повторите чуть позже");
    const data = await res.json();
    if (!res.ok) throw Object.assign(new Error(data.error || "Ошибка"), {busy: res.status === 503});
    return data;
  }
  const wait = (ms) => new Promise((done) => { setTimeout(done, ms); });

  async function run(text) {
    const token = crypto.randomUUID(), restart = /^\/rac\b/i.test(text), until = Date.now() + (restart ? RESTART_MS : WAIT_MS);
    let note = toast(restart ? "Autocash перезапускается…" : `Выполняю ${text}`, {ms: 0}), last = "";
    const show = (words, bad = false) => { note.close(); note = toast(words, {ms: 0, bad}); };
    try {
      await call("/api/command", {token, text});
      while (Date.now() < until) {
        await wait(POLL_MS);
        let now;
        try { now = await call(`/api/command/${token}`); } catch (e) {
          if (e.busy || e.message === "Failed to fetch") continue;  // the base or the site is away for a moment
          throw e;
        }
        if (now.state === "refused") { show(now.answer, true); return; }
        if (now.answer && now.answer !== last) { if (last) note.set(`${text}\n${now.answer}`); else show(`${text}\n${now.answer}`); last = now.answer; }
        if (now.state === "done") break;
      }
      if (!last) show(`${text}\nКоманда принята, ответа пока нет`);
    } catch (e) { show(e.message === "Failed to fetch" ? "Нет связи с сервером" : e.message, true); }
  }

  input.onkeydown = (e) => {
    if (e.key === "ArrowUp" || e.key === "ArrowDown") {
      const to = at + (e.key === "ArrowUp" ? 1 : -1);
      if (to >= list.length || to < -1) return;
      e.preventDefault();
      at = to;
      input.value = at < 0 ? "" : list[at];
      return;
    }
    if (e.key !== "Enter" || e.isComposing) return;
    const text = input.value.trim();
    if (!text) return;
    if (!text.startsWith("/")) { toast("Поиска пока нет. Команды начинаются с /", {ms: 4000}); return; }
    list = [text, ...list.filter((x) => x !== text)].slice(0, 30);
    at = -1;
    try { sessionStorage.setItem(KEY, JSON.stringify(list)); } catch { /* the storage is off */ }
    input.value = "";
    run(text);
  };
})();
