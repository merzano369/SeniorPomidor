// Senior Pomidor — общее для всех окон: связь с программой, перевод, значки, списки, подсказки.
// Программа (Python) присылает события пачками: ui.recv([[имя, данные], …]); окно зовёт программу через pywebview.api.
"use strict";

const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const api = (fn, ...a) => {
  try { if (window.pywebview && pywebview.api && pywebview.api[fn]) return pywebview.api[fn](...a); } catch (e) { console.error(e); }
  return Promise.resolve(null);
};

// ======================================================================= значки (линии, как в макете)
const ICONS = {
  menu: '<path d="M3 6h14M3 10h14M3 14h9"/>',
  eyeoff: '<path d="M3 3l14 14M8.3 5.2A7.8 7.8 0 0 1 10 5c4.500 0 7 5 7 5a12.600 12.600 0 0 1-2.100 2.800M5.600 6.600C3.900 7.900 3 10 3 10s2.500 5 7 5a7 7 0 0 0 3.300-.8"/>',
  eye: '<path d="M3 10s2.500-5 7-5 7 5 7 5-2.500 5-7 5-7-5-7-5z"/><circle cx="10" cy="10" r="2.200"/>',
  sliders: '<path d="M3 6h7M14 6h3M3 14h3M10 14h7"/><circle cx="12" cy="6" r="2"/><circle cx="8" cy="14" r="2"/>',
  up: '<path d="M5 12l5-5 5 5"/>', down: '<path d="M5 8l5 5 5-5"/>', minus: '<path d="M4 10h12"/>', plus: '<path d="M10 4v12M4 10h12"/>',
  next: '<path d="M4 10h12M11 5l5 5-5 5"/>',
  close: '<path d="M5 5l10 10M15 5L5 15"/>', check: '<path d="M4 10.500l4 4 8-9"/>', back: '<path d="M12 5l-5 5 5 5"/>',
  clip: '<path d="M15.500 9.500l-5.800 5.800a3.500 3.500 0 0 1-5-5l6.100-6.100a2.300 2.300 0 0 1 3.300 3.300L8.100 13.500a1.100 1.100 0 0 1-1.600-1.600L12 6.400"/>',
  camera: '<path d="M3 7.500A1.500 1.500 0 0 1 4.500 6h2l1.500-2h4l1.500 2h2A1.500 1.500 0 0 1 17 7.500v7a1.500 1.500 0 0 1-1.500 1.500h-11A1.500 1.500 0 0 1 3 14.500z"/><circle cx="10" cy="11" r="3"/>',
  mic: '<rect x="7.500" y="2.500" width="5" height="9" rx="2.500"/><path d="M4.500 9.500a5.500 5.500 0 0 0 11 0M10 15v2.500"/>',
  send: '<path d="M10 16V4M5 9l5-5 5 5" stroke-width="1.900"/>', arrowdown: '<path d="M10 4v12M5 11l5 5 5-5"/>',
  stop: '<rect x="6" y="6" width="8" height="8" rx="1.500" fill="currentColor"/>',
  info: '<circle cx="10" cy="10" r="7"/><path d="M10 9v4.500M10 6.500v.1"/>', error: '<circle cx="10" cy="10" r="7"/><path d="M10 6v5M10 13.500v.1"/>',
  bulb: '<path d="M7.500 14.500h5M8.500 17h3M10 3a5 5 0 0 0-3 9c.4.4.5.9.5 1.500h5c0-.6.1-1.100.5-1.500a5 5 0 0 0-3-9z"/>',
  copy: '<rect x="7" y="7" width="9" height="9" rx="2"/><path d="M13 7V5.500A1.500 1.500 0 0 0 11.500 4h-6A1.500 1.500 0 0 0 4 5.500v6A1.500 1.500 0 0 0 5.500 13H7"/>',
  file: '<path d="M6 3h5l4 4v8.500a1.500 1.500 0 0 1-1.500 1.500h-7.500A1.500 1.500 0 0 1 4.500 15.500v-11A1.500 1.500 0 0 1 6 3zM11 3v4h4"/>',
  image: '<rect x="3" y="4" width="14" height="12" rx="2"/><circle cx="7.500" cy="8.500" r="1.200"/><path d="M4 14l4-3 2.500 2 2.500-2.500 4 3.500"/>',
  slides: '<rect x="3" y="4" width="14" height="9" rx="1.500"/><path d="M10 13v3M7 17h6"/>',
  paste: '<rect x="5" y="4.500" width="10" height="12.500" rx="2"/><path d="M8 4.500V3h4v1.500M8 9h4M8 12h4"/>',
  pencil: '<path d="M12.500 4.500l3 3L7 16H4v-3z"/>', warn: '<path d="M10 3.500L17.500 16.500h-15zM10 8.500v3.500M10 14.300v.1"/>', rec: '<circle cx="10" cy="10" r="8"/><circle cx="10" cy="10" r="3.500" fill="currentColor"/>',
  chat: '<path d="M4 5.500A1.500 1.500 0 0 1 5.500 4h9A1.500 1.500 0 0 1 16 5.500v6a1.500 1.500 0 0 1-1.500 1.500H9l-3.500 3v-3A1.500 1.500 0 0 1 4 11.500z"/>',
  headphones: '<path d="M4 12.500V10a6 6 0 0 1 12 0v2.500"/><rect x="3" y="11" width="3.500" height="5.500" rx="1.500"/><rect x="13.500" y="11" width="3.500" height="5.500" rx="1.500"/>',
  trash: '<path d="M4 6h12M8 6V4h4v2M6 6l.7 10h6.600L14 6"/>', download: '<path d="M10 3v9M6 8.500l4 4 4-4M4 16h12"/>',
  login: '<path d="M11 4h4a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-4M3 10h8M8 7l3 3-3 3"/>',
  more: '<path d="M5 10v.1M10 10v.1M15 10v.1" stroke-width="2.600"/>',
  power: '<path d="M10 3v6M6 5.500a6 6 0 1 0 8 0"/>', book: '<path d="M10 5.500C8.500 4.300 6 4 3.500 4.300v10.500C6 14.500 8.500 14.800 10 16c1.500-1.200 4-1.500 6.500-1.200V4.300C14 4 11.500 4.300 10 5.500zM10 5.500V16"/>',
  click: '<path d="M8 8l8 3-3.500 1.500L11 16zM4 4l1.500 1.500M8.500 3v2M3 8.500h2"/>',
};
const ic = (name, cls) => `<svg class="i ${cls || ""}" viewBox="0 0 20 20" aria-hidden="true">${ICONS[name] || ICONS.info}</svg>`;
document.querySelectorAll("[data-ic]").forEach(e => e.insertAdjacentHTML("afterbegin", ic(e.dataset.ic)));

// ======================================================================= язык программы
// Постоянные надписи в коде — русские; словарь {русский: перевод} приходит из программы (init.i18n), переводится всё,
// что видно в окне, кроме вопросов, ответов, кода и полей ввода. Надпись со значением — tr("Шаг {n} из 3", { n }).
// Фразы из программы приходят уже переведёнными (app/i18n.py: translate).
const I18N = { on: false, texts: new Map() };
const I18N_SKIP = ".a, .qtext, code, pre, .katex, input, textarea, .notr";
const I18N_ATTRS = ["data-tip", "placeholder", "aria-label"];
function setI18n(p) {
  I18N.on = p.lang !== p.source;
  I18N.texts = new Map(Object.entries(p.dict).filter(([, dst]) => dst));
  document.documentElement.lang = p.lang;
}
function tr(t, vals) {
  const out = I18N.texts.get(t) ?? t;
  return vals ? out.replace(/\{(\w+)\}/g, (m, k) => vals[k] ?? m) : out;
}
function trTextNode(n) {
  const v = n.nodeValue;
  if (!v || !v.trim()) return;
  const p = n.parentElement;
  if (!p || p.closest(I18N_SKIP)) return;
  const m = v.match(/^(\s*)([\s\S]*?)(\s*)$/);
  const out = tr(m[2]);
  if (out !== m[2]) n.nodeValue = m[1] + out + m[3];
}
function trAttrs(el) {
  for (const a of I18N_ATTRS) {
    const v = el.getAttribute && el.getAttribute(a);
    if (v) { const out = tr(v); if (out !== v) el.setAttribute(a, out); }
  }
}
function trTree(root) {
  if (!I18N.on || !root) return;
  if (root.nodeType === 3) return trTextNode(root);
  if (root.nodeType !== 1) return;
  trAttrs(root);
  if (root.closest(I18N_SKIP)) return;
  const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
    acceptNode: x => {
      if (x.nodeType !== 1 || !x.matches(I18N_SKIP)) return NodeFilter.FILTER_ACCEPT;
      trAttrs(x);
      return NodeFilter.FILTER_REJECT;
    } });
  for (let x = w.nextNode(); x; x = w.nextNode()) x.nodeType === 3 ? trTextNode(x) : trAttrs(x);
}
new MutationObserver(muts => {
  if (!I18N.on) return;
  for (const m of muts) {
    if (m.type === "childList") m.addedNodes.forEach(trTree);
    else if (m.type === "characterData") trTextNode(m.target);
    else if (m.type === "attributes") trAttrs(m.target);
  }
}).observe(document.documentElement, { childList: true, subtree: true, characterData: true, attributes: true,
                                       attributeFilter: I18N_ATTRS });


// ======================================================================= цвета и настройки вида
function applyTheme(p) { for (const [k, v] of Object.entries((p && p.vars) || {})) document.documentElement.style.setProperty("--" + k, v); }
function applyView(p) {
  const r = document.documentElement;
  if ("protect" in p) r.classList.toggle("protect", !!p.protect);
  if ("alpha" in p) r.style.setProperty("--alpha", p.alpha);
}

// ======================================================================= выпадающие списки
const menuEl = document.body.appendChild(Object.assign(document.createElement("div"), { className: "menu scroll", id: "menu" }));
function openMenu(anchor, html, up) {
  if (menuEl.classList.contains("on") && menuEl._anchor === anchor) { closeMenu(); return false; }
  menuEl.innerHTML = html;
  menuEl.classList.remove("models");
  menuEl._anchor = anchor; menuEl._pick = null;
  menuEl.style.minWidth = "";
  menuEl.classList.add("on");
  placeMenu(anchor, up);
  return true;
}
function placeMenu(anchor, up) {
  const r = anchor.getBoundingClientRect(), W = innerWidth, H = innerHeight, mw = menuEl.offsetWidth, mh = menuEl.offsetHeight;
  menuEl.style.left = Math.max(8, Math.min(W - mw - 8, r.left > W / 2 ? r.right - mw : r.left)) + "px";
  const over = up || r.bottom + mh + 14 > H;
  menuEl.style.top = Math.max(8, Math.min(H - mh - 8, over ? r.top - mh - 6 : r.bottom + 6)) + "px";
}
function closeMenu() { menuEl.classList.remove("on"); menuEl._anchor = null; }
document.addEventListener("pointerdown", e => {
  if (menuEl.classList.contains("on") && !e.target.closest(".menu") && !(menuEl._anchor && menuEl._anchor.contains(e.target))) closeMenu();
}, true);
menuEl.addEventListener("click", e => { const it = e.target.closest("[data-v]"); if (it && menuEl._pick) { const f = menuEl._pick; closeMenu(); f(it.dataset.v); } });

// список выбора вместо <select>: options = [[значение, подпись], …]
function pickList(anchor, options, value, onPick) {
  const html = options.map(([v, t]) => `<button class="it" data-v="${esc(v)}" aria-selected="${v === value}"><span class="t">${esc(t)}</span>${v === value ? ic("check", "s") : ""}</button>`).join("");
  if (!openMenu(anchor, html)) return;
  menuEl.style.minWidth = anchor.offsetWidth + "px";
  placeMenu(anchor);
  menuEl._pick = onPick;
  const cur = menuEl.querySelector("[aria-selected=true]");
  if (cur) cur.scrollIntoView({ block: "nearest" });
}
document.addEventListener("keydown", e => {
  if (!menuEl.classList.contains("on") || !/^Arrow(Up|Down)$/.test(e.key)) return;
  const its = [...menuEl.querySelectorAll("button.it")].filter(x => x.offsetParent), i = its.indexOf(document.activeElement);
  if (its.length) { e.preventDefault(); its[(i + (e.key === "ArrowDown" ? 1 : -1) + its.length) % its.length].focus(); }
});

// ======================================================================= подсказки, сообщения, вопрос «да / нет»
document.body.insertAdjacentHTML("beforeend", '<div id="toast" role="status"></div><div id="tip"></div>' +
  '<div id="modal"><div class="box" role="dialog"><h2 id="modalTitle" hidden></h2><div id="modalTxt"></div><div class="btns"><button id="modalNo" class="btn">Отмена</button><button id="modalYes" class="btn pri">Да</button></div></div></div>');
let tipT;
document.addEventListener("pointerover", e => {
  const t = e.target.closest("[data-tip]"), tip = $("tip");
  clearTimeout(tipT);
  if (!t || !t.dataset.tip) { tip.classList.remove("on"); return; }
  tipT = setTimeout(() => {
    tip.textContent = t.dataset.tip;
    const r = t.getBoundingClientRect(), w = tip.offsetWidth;
    tip.style.left = Math.max(6, Math.min(innerWidth - w - 6, r.left + r.width / 2 - w / 2)) + "px";
    tip.style.top = (r.bottom + 6 + tip.offsetHeight > innerHeight ? r.top - tip.offsetHeight - 6 : r.bottom + 6) + "px";
    tip.classList.add("on");
  }, 450);
});
document.addEventListener("pointerdown", () => { clearTimeout(tipT); $("tip").classList.remove("on"); });
let toastT;
function toast(icon, text) {
  $("toast").innerHTML = ic(icon || "check", "s") + `<span>${esc(text)}</span>`;
  $("toast").classList.add("on");
  clearTimeout(toastT);
  toastT = setTimeout(() => $("toast").classList.remove("on"), 2200);
}
// yes нет — просто сообщение с кнопкой «Понятно»; stay = {title, no, onNo} — вопрос с заголовком, где главная кнопка — «остаться»
function ask(text, yes, yesText, stay) {
  $("modalTxt").textContent = text;
  $("modalTitle").hidden = !stay;
  $("modalTitle").textContent = stay ? stay.title : "";
  $("modal").classList.toggle("stay", !!stay);
  $("modalNo").hidden = !yes;
  $("modalNo").textContent = stay ? stay.no : "Отмена";
  $("modalNo").classList.toggle("pri", !!stay); $("modalYes").classList.toggle("pri", !stay);
  $("modalYes").textContent = yes ? yesText || "Да" : "Понятно";
  $("modal").classList.add("on");
  $("modalYes").onclick = () => { $("modal").classList.remove("on"); if (yes) yes(); };
  $("modalNo").onclick = () => { $("modal").classList.remove("on"); if (stay && stay.onNo) stay.onNo(); };
}

// ======================================================================= окно: перетаскивание, размер, ссылки
document.addEventListener("pointerdown", e => {
  if (e.button !== 0) return;
  const z = e.target.closest(".rz");
  if (z) { e.preventDefault(); api("start_resize", z.dataset.e); }
  else if (e.target.closest(".drag") && !e.target.closest("button, input, textarea, .nodrag")) api("start_move");
});
document.addEventListener("click", e => { const a = e.target.closest("a[href]"); if (a) { e.preventDefault(); api("open_url", a.getAttribute("href")); } }, true);

// ======================================================================= события из программы
function startPage(handlers) {
  window.ui = { recv(batch) {
    for (const [name, p] of batch) {
      try { handlers[name] && handlers[name](p || {}); }
      catch (e) { console.error(name, e); api("log", `${name}: ${e && e.stack || e}`); }
    }
  } };
  window.addEventListener("pywebviewready", () => api("ready"));
  if (window.pywebview && window.pywebview.api && window.pywebview.api.ready) api("ready");
}
window.addEventListener("error", e => { if (!/ResizeObserver/.test(e.message)) api("log", String(e.message) + " @" + e.filename + ":" + e.lineno); });
window.addEventListener("unhandledrejection", e => api("log", "promise: " + (e.reason && e.reason.stack || e.reason)));
