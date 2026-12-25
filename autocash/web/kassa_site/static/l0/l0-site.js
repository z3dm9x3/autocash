"use strict";
// Joins the program of Dmitry (l0.js, as it was) to the site: the handlers of its markup, the tabs and the themes of
// the site, the saving on the server instead of the download of an edited copy (l0.py, D-WEB-5).
(() => {
  for (const event of ["click", "change", "input", "blur"]) {  // the handlers that were onclick="…" (the CSP)
    for (const el of document.querySelectorAll(`[data-${event}-call]`)) {
      const name = el.getAttribute(`data-${event}-call`), arg = el.dataset.arg;
      el.addEventListener(event, () => (arg === undefined ? window[name]() : window[name](arg)));
    }
  }

  // l0.js calls this name wherever it saved itself: a function of the page, so the new one is taken everywhere.
  window.downloadEditedHtmlCopy = async () => {
    writeDatabaseCards();
    let failed = "";
    try {
      const res = await fetch("/api/l0", {method: "POST", credentials: "same-origin",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({kassas: JSON.parse(serializeKassaDatabase()), cards: databaseCards,
          templates: STANDARD_TEMPLATE_SOURCES})});
      if (res.status === 401) { window.top.location.reload(); return; }
      if (!res.ok) failed = (await res.json()).error || "Ошибка";
    } catch (e) {
      failed = "Нет связи с сервером";
    }
    if (failed) {
      kassaUnsynced = true;  // still to be saved: the badge stays red
      updateKassaUnsyncBadge();
      showToast(`Не сохранено: ${failed}`, 4000);
    } else {
      showToast("Сохранено на сайте", 1200);
    }
  };

  // The badge of the sync is gone (customer, 2026-12-24): a change is saved by itself; one that failed is tried again.
  let saving = 0;
  const later = (ms) => { clearTimeout(saving); saving = setTimeout(save, ms); };
  async function save() {
    if (!kassaUnsynced) return;
    for (const list of [kassaData, kassaArchive]) applyRucashManagerRule(list);  // as the button of the sync did
    kassaDatabaseVersion = `Версия базы ${formatKassaVersionDate()}`;
    updateKassaDbVersionBadge(activeView === "kassa");
    kassaUnsynced = false;  // a change made while it is on its way marks it again
    await window.downloadEditedHtmlCopy();
    if (kassaUnsynced) later(10000);
  }
  const markHere = window.markKassaUnsynced;
  window.markKassaUnsynced = () => { markHere(); later(600); };
  window.addEventListener("beforeunload", (e) => { if (kassaUnsynced) e.preventDefault(); });

  ALL_THEMES.push("theme-classic");
  const theme = (name) => {
    document.body.classList.remove(...ALL_THEMES);
    document.body.classList.add(`theme-${name}`);
    themeSelect.value = name;
    applyThemeTone(name);
  };
  const applyHere = window.applyTheme;
  window.applyTheme = (name, withToast) => {  // a theme chosen inside (the console) is the theme of the whole site
    applyHere(name, withToast);
    if (window.parent !== window && window.parent.App) window.parent.App.theme(name);
  };
  const viewHere = window.applyViewSwitch;
  window.applyViewSwitch = (view) => {  // the menu of the site follows
    viewHere(view);
    if (window.parent !== window && window.parent.App) window.parent.App.l0View(view);
  };
  window.L0 = {theme, show: (view) => switchView(view)};
  renderKassaResults(getVisibleKassaList());
  if (!loadedTemplateFiles.length) setTemplateMode("standard", false);  // else the tab opens empty
  if (window.parent !== window && window.parent.App) window.parent.App.l0Ready(window.L0);
})();
