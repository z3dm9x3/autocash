"use strict";
// «Что нового» (D-WEB-8): the changes of the site by days, from static/changelog.json; read at every opening.
window.Changelog = (() => {
  const OF = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];
  const el = (tag, props = {}, ...kids) => {
    const e = Object.assign(document.createElement(tag), props);
    e.append(...kids);
    return e;
  };
  const title = (date) => { const [y, m, d] = date.split("-").map(Number); return `${d} ${OF[m - 1]} ${y}`; };
  async function show() {
    const note = $("changelog-error");
    try {
      const res = await fetch("/api/changelog", {credentials: "same-origin", cache: "no-store"});
      if (res.status === 401) { location.reload(); return; }
      if (res.status === 404) throw new Error("Сайт обновляется, откройте страницу чуть позже");
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Ошибка");
      note.hidden = true;
      $("changelog").replaceChildren(...data.days.map((day) => el("section", {}, el("h3", {textContent: title(day.date)}),
        ...day.items.map((i) => el("p", {}, el("b", {textContent: i.title}), el("span", {textContent: i.text}))))));
    } catch (e) {
      note.textContent = e.message === "Failed to fetch" ? "Нет связи с сервером" : e.message;
      note.hidden = false;
    }
  }
  return {show};
})();
