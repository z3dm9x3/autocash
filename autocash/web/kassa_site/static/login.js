"use strict";
// The login by Telegram (D-WEB-11): the username -> a code in the private dialog with Dmitry -> the code here; or a
// login for one time, which enters at once.
(() => {
  const $ = (id) => document.getElementById(id);
  const POLL_MS = 2000;
  let timer = null, ends = 0, run = 0;

  async function call(path, body) {
    let res;
    try {
      res = await fetch(path, body === undefined ? {credentials: "same-origin", cache: "no-store"} : {method: "POST",
        credentials: "same-origin", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    } catch { throw Object.assign(new Error("Нет связи с сервером"), {away: true}); }
    const data = await res.json().catch(() => ({error: "Ошибка сервера"}));
    if (!res.ok) throw Object.assign(new Error(data.error || "Ошибка"), {away: res.status === 503});
    return data;
  }
  const say = (id, text) => { $(id).textContent = text; $(id).hidden = !text; };

  function busy(on) {
    $("ask-go").disabled = $("login").readOnly = on;
    say("ask-note", on ? "Отправляем код в Telegram. Это займёт до минуты…" : "");
  }
  function first(error = "") {
    clearInterval(timer);
    run += 1;
    $("enter").hidden = true;
    $("ask").hidden = false;
    busy(false);
    say("ask-error", error);
    $("login").focus();
  }
  function second(left) {
    ends = Date.now() + left * 1000;
    $("ask").hidden = true;
    $("enter").hidden = false;
    say("enter-error", "");
    $("code").value = "";
    $("code").focus();
    const tick = () => {
      const s = Math.max(0, Math.round((ends - Date.now()) / 1000));
      if (!s) { first("Код больше не действует, запросите новый"); return; }
      say("enter-note", `Код действует ещё ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`);
    };
    clearInterval(timer);
    timer = setInterval(tick, 1000);
    tick();
  }
  async function wait() {
    const mine = run += 1;
    busy(true);
    while (mine === run) {
      try {
        const now = await call("/api/login/state");
        if (mine !== run) return;
        if (now.state === "code") { second(now.left); return; }
        if (now.state !== "wait") { first(now.error || ""); return; }
      } catch (e) { if (!e.away) { first(e.message); return; } }
      await new Promise((done) => { setTimeout(done, POLL_MS); });
    }
  }

  $("ask").onsubmit = async (e) => {
    e.preventDefault();
    say("ask-error", "");
    $("ask-go").disabled = true;
    try {
      const now = await call("/api/login/start", {login: $("login").value});
      if (now.state === "in") location.reload(); else wait();
    } catch (err) { first(err.message); }
  };
  $("enter").onsubmit = async (e) => {
    e.preventDefault();
    $("enter-go").disabled = true;
    say("enter-error", "");
    try {
      await call("/api/login/code", {code: $("code").value});
      location.reload();
    } catch (err) {
      say("enter-error", err.message);
      $("code").select();
    } finally { $("enter-go").disabled = false; }
  };
  $("again").onclick = () => first();
  call("/api/login/state").then((now) => {  // the page was loaded again while the code was on its way
    if (now.state === "code") second(now.left); else if (now.state === "wait") wait();
  }).catch(() => {});
})();
