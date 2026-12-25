"use strict";
// The field of the text of a mailing (Content): what is typed, with custom emoji drawn in their places. Outside it is a
// text and its entities (offsets of Telegram = UTF-16, as in JS); the formatting itself is seen in the preview.
window.Emoji = (() => {
  const KEY = "ct-emoji-recent", RECENT = 32;
  let known = {}, sets = [];
  const src = (id) => `/api/content/emoji/${id}.webp`;
  const plain = (id, alt) => {
    const e = Object.assign(document.createElement("span"), {className: "emo none", textContent: alt});
    e.dataset.id = id;
    e.dataset.alt = alt;
    return e;
  };
  function node(id, alt) {  // a custom emoji; its picture is not there (yet) - the usual emoji under it
    const about = known[id];
    if (!about) return plain(id, alt);
    let e;
    if (about.mono) {
      e = Object.assign(document.createElement("span"), {className: "emo mono"});
      e.style.webkitMaskImage = e.style.maskImage = `url("${src(id)}")`;
    } else {
      e = Object.assign(document.createElement("img"), {className: "emo", src: src(id), alt, loading: "lazy", draggable: false});
      e.onerror = () => { const still = plain(id, alt); still.contentEditable = e.contentEditable; e.replaceWith(still); };
    }
    e.dataset.id = id;
    e.dataset.alt = alt;
    e.title = alt;
    return e;
  }
  async function load(call) {
    const data = await call("/api/content/emoji");
    known = data.emoji;
    sets = data.sets;
  }
  // The usual emoji: those drawn in colour by themselves, and a few that need FE0F
  const usual = () => {
    const out = [..."❤☀✉⚠☎✈✌☝‼✔♥☘❄☁⏱"].map((c) => `${c}\uFE0F`);
    for (const [a, b] of [[0x1F600, 0x1F64F], [0x1F910, 0x1F9FF], [0x1F300, 0x1F5FF], [0x1F680, 0x1F6FF], [0x2600, 0x27BF], [0x2B00, 0x2BFF]]) {
      for (let i = a; i <= b; i++) {
        const c = String.fromCodePoint(i);
        if (/^\p{Emoji_Presentation}$/u.test(c) && !/^\p{Emoji_Modifier}$/u.test(c)) out.push(c);
      }
    }
    return out.map((alt) => ({alt}));
  };
  const recent = () => {
    try {
      const list = JSON.parse(localStorage.getItem(KEY) || "[]");
      return list.filter((e) => e && typeof e.alt === "string" && (!e.id || known[e.id]));
    } catch { return []; }
  };
  function used(e) {
    const list = [e, ...recent().filter((x) => x.id !== e.id || x.alt !== e.alt)].slice(0, RECENT);
    try { localStorage.setItem(KEY, JSON.stringify(list)); } catch { /* the storage is full or off */ }
  }

  // The panel over the button: «Недавние», the usual ones, the sets of Telegram.
  function panel({button, box, tabs, title, grid, pick}) {
    let at = null;
    const one = (e, onclick) => {
      const b = Object.assign(document.createElement("button"), {type: "button", onclick, title: e.alt});
      b.append(e.id ? node(e.id, e.alt) : e.alt);
      return b;
    };
    const custom = (id) => ({id, alt: known[id].alt});
    const pages = () => [
      ...(recent().length ? [{name: "Недавние", icon: {alt: "🕘"}, list: recent}] : []),
      {name: "Эмодзи", icon: {alt: "😀"}, list: usual},
      ...sets.map((s) => ({name: s.title, icon: custom(s.emoji[0]), list: () => s.emoji.map(custom)}))];
    function show(name) {
      const all = pages(), page = all.find((p) => p.name === name) || all[0];
      at = page.name;
      const x = tabs.scrollLeft;
      tabs.replaceChildren(...all.map((p) => {
        const b = one(p.icon, () => show(p.name));
        b.title = p.name;
        b.setAttribute("aria-label", p.name);
        b.classList.toggle("on", p === page);
        return b;
      }));
      tabs.scrollLeft = x;
      title.textContent = sets.length ? page.name : `${page.name} · кастомных пока нет: пришлите их в «Добавить источник»`;
      grid.replaceChildren(...page.list().map((e) => one(e, () => { used(e); pick(e); })));
      grid.scrollTop = 0;
    }
    const open = (on) => {
      box.hidden = !on;
      button.setAttribute("aria-expanded", String(on));
      if (on) show(at);
    };
    box.addEventListener("mousedown", (e) => e.preventDefault());  // the caret stays in the text
    button.addEventListener("mousedown", (e) => e.preventDefault());
    button.onclick = (e) => { e.stopPropagation(); open(box.hidden); };
    box.addEventListener("click", (e) => e.stopPropagation());
    document.addEventListener("click", () => open(false));
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !box.hidden) open(false); });
  }
  return {node, load, panel};
})();

window.Editor = (() => {
  const CUSTOM = "MessageEntityCustomEmoji", OWN = "application/x-cbc-text", STEP_MS = 700, DEEP = 200;

  // the entities after the part [from, end) of the text became `size` long
  function moved(ents, from, end, size) {
    const shift = size - (end - from), out = [];
    for (const e of ents) {
      let a = e.offset, b = e.offset + e.length;
      if (end > from && a >= from && b <= end) continue;  // its text is gone: what came in its place is not of it
      if (a >= end) a += shift; else if (a > from) a = from;
      if (b >= end && b > from) b += shift; else if (b > from) b = from;
      if (e._ === CUSTOM && b - a !== e.length) continue;
      if (b > a) out.push({...e, offset: a, length: b - a});
    }
    return out;
  }
  // what is in the field: the text and the custom emoji of it
  function read(root, whole = true) {
    let text = "";
    const emoji = [];
    const walk = (n) => {
      for (const c of n.childNodes) {
        if (c.nodeType === 3) text += c.data;
        else if (c.dataset?.id) {
          emoji.push({_: CUSTOM, offset: text.length, length: c.dataset.alt.length, document_id: c.dataset.id});
          text += c.dataset.alt;
        } else if (c.nodeName === "BR") { if (!whole || c !== root.lastChild) text += "\n"; } // the last one only holds the line
        else walk(c);
      }
    };
    walk(root);
    return {text, emoji};
  }
  const customs = (ents) => ents.filter((e) => e._ === CUSTOM).sort((a, b) => a.offset - b.offset);
  const same = (a, b) => a.length === b.length && a.every((e, i) => e.offset === b[i].offset && String(e.document_id) === String(b[i].document_id));

  // get() -> {text, ents}; change(text, ents) keeps them and draws the page; image(file) takes a picture dropped here
  return (root, {get, change, image}) => {
    let undo = [], redo = [], last = 0, caret = {from: 0, to: 0};

    function draw() {
      const {text, ents} = get(), list = customs(ents), now = read(root);
      root.classList.toggle("empty", !text);
      if (now.text === text && same(now.emoji, list)) return;
      const kids = [];
      let at = 0;
      for (const e of list) {
        if (e.offset < at) continue;
        if (e.offset > at) kids.push(text.slice(at, e.offset));
        const emo = Emoji.node(String(e.document_id), text.slice(e.offset, e.offset + e.length));
        emo.contentEditable = "false";
        kids.push(emo);
        at = e.offset + e.length;
      }
      if (at < text.length) kids.push(text.slice(at));
      if (text.endsWith("\n") || (list.length && at === text.length)) kids.push(document.createElement("br"));
      root.replaceChildren(...kids);
    }
    const offsetOf = (node, off) => {
      const r = document.createRange();
      r.setStart(root, 0);
      r.setEnd(node, off);
      return Math.min(read(r.cloneContents(), false).text.length, get().text.length);
    };
    function selection() {  // of the field, kept while the focus is in another place
      const s = getSelection();
      if (s.rangeCount && root.contains(s.anchorNode) && root.contains(s.focusNode)) {
        const r = s.getRangeAt(0);
        caret = {from: offsetOf(r.startContainer, r.startOffset), to: offsetOf(r.endContainer, r.endOffset)};
      }
      const most = get().text.length;
      return {from: Math.min(caret.from, most), to: Math.min(caret.to, most)};
    }
    function place(off) {
      let left = off;
      for (let i = 0; i < root.childNodes.length; i++) {
        const c = root.childNodes[i], size = c.nodeType === 3 ? c.data.length : c.dataset?.id ? c.dataset.alt.length : 1;
        if (left === 0) return c.nodeType === 3 ? [c, 0] : [root, i];
        if (c.nodeType === 3 && left <= size) return [c, left];
        left -= size;
        if (left <= 0) return [root, i + 1];
      }
      return [root, root.childNodes.length];
    }
    function select(from, to = from) {
      caret = {from, to};
      const s = getSelection();
      s.setBaseAndExtent(...place(from), ...place(to));
      const last_ = s.rangeCount ? s.getRangeAt(0).getClientRects()[0] : null, box = root.getBoundingClientRect();
      if (last_ && last_.bottom > box.bottom - 48) root.scrollTop += last_.bottom - box.bottom + 60;
      else if (last_ && last_.top < box.top) root.scrollTop += last_.top - box.top - 12;
    }
    function remember(typing) {
      const now = performance.now();
      if (!typing || now - last > STEP_MS || !undo.length) {
        undo.push({...get(), caret: {...caret}});
        if (undo.length > DEEP) undo.shift();
      }
      last = typing ? now : 0;
      redo = [];
    }
    function put(text, ents = [], at = selection()) {  // in the place of the selection
      const old = get();
      remember(false);
      const rest = moved(old.ents, at.from, at.to, text.length);
      const next = old.text.slice(0, at.from) + text + old.text.slice(at.to);
      const all = [...rest, ...ents.map((e) => ({...e, offset: e.offset + at.from}))];
      change(next, all);
      draw();
      root.focus({preventScroll: true});
      select(at.from + text.length);
    }
    function back(from, to) {
      if (!from.length) return;
      to.push({...get(), caret: {...caret}});
      const was = from.pop();
      last = 0;
      change(was.text, was.ents);
      draw();
      root.focus({preventScroll: true});
      select(Math.min(was.caret.from, was.text.length), Math.min(was.caret.to, was.text.length));
    }
    const part = () => {  // the selection for the clipboard
      const {from, to} = selection(), {text, ents} = get();
      const own = ents.filter((e) => e.offset < to && e.offset + e.length > from).map((e) => {
        const a = Math.max(e.offset, from), b = Math.min(e.offset + e.length, to);
        return {...e, offset: a - from, length: b - a};
      });
      return {text: text.slice(from, to), ents: own.filter((e) => e._ !== CUSTOM || ents.some((x) => x._ === CUSTOM
        && x.offset === e.offset + from && x.length === e.length))};
    };

    root.addEventListener("beforeinput", (e) => {
      const kind = e.inputType;
      if (kind === "historyUndo" || kind === "historyRedo") { e.preventDefault(); back(...(kind === "historyUndo" ? [undo, redo] : [redo, undo])); return; }
      if (kind === "insertParagraph" || kind === "insertLineBreak") { e.preventDefault(); put("\n"); return; }
      // pasted by `paste`; no formatting of the browser, no drag of the text
      if (/^format|^insertFrom(?!Composition)|^deleteBy(Cut|Drag)|List|HorizontalRule/.test(kind)) { e.preventDefault(); return; }
      if (!e.isComposing) { selection(); remember(kind === "insertText" || kind.startsWith("deleteContent")); }
    });
    root.addEventListener("compositionstart", () => { selection(); remember(false); });
    root.addEventListener("input", () => {
      const old = get(), now = read(root);
      let a = 0, b = 0;
      const most = Math.min(old.text.length, now.text.length);
      while (a < most && old.text[a] === now.text[a]) a++;
      while (b < most - a && old.text[old.text.length - 1 - b] === now.text[now.text.length - 1 - b]) b++;
      const rest = moved(old.ents.filter((e) => e._ !== CUSTOM), a, old.text.length - b, now.text.length - a - b);
      selection();
      change(now.text, [...rest, ...now.emoji.map((e) => {  // as it was given: the number keeps its type
        const was = old.ents.find((x) => x._ === CUSTOM && String(x.document_id) === e.document_id);
        return was ? {...was, offset: e.offset, length: e.length} : e;
      })]);
      caret = selection();
    });
    root.addEventListener("keydown", (e) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
      const undoKey = e.code === "KeyZ" && !e.shiftKey, redoKey = e.code === "KeyY" || (e.code === "KeyZ" && e.shiftKey);
      if (undoKey || redoKey) { e.preventDefault(); back(...(undoKey ? [undo, redo] : [redo, undo])); }
    });
    for (const type of ["copy", "cut"]) {
      root.addEventListener(type, (e) => {
        const own = part();
        if (!own.text) return;
        e.preventDefault();
        e.clipboardData.setData("text/plain", own.text);
        e.clipboardData.setData(OWN, JSON.stringify(own));
        if (type === "cut") put("");
      });
    }
    root.addEventListener("paste", (e) => {
      e.preventDefault();
      const own = e.clipboardData.getData(OWN), text = e.clipboardData.getData("text/plain").replace(/\r\n?/g, "\n");
      if (own) {
        try { const p = JSON.parse(own); put(p.text, p.ents); return; } catch { /* the plain text of it then */ }
      }
      if (text) put(text);
      else if (e.clipboardData.files.length) image(e.clipboardData.files[0]);
    });
    root.addEventListener("dragstart", (e) => e.preventDefault());
    root.addEventListener("dragover", (e) => e.preventDefault());
    root.addEventListener("drop", (e) => {
      e.preventDefault();
      if (e.dataTransfer.files.length) image(e.dataTransfer.files[0]);
      else put(e.dataTransfer.getData("text/plain").replace(/\r\n?/g, "\n"));
    });
    return {draw, put, selection, focus: () => { root.focus(); },
      emoji: ({id, alt}) => put(alt, id ? [{_: CUSTOM, offset: 0, length: alt.length, document_id: id}] : []),
      redraw: () => { root.replaceChildren(); draw(); }};
  };
})();
