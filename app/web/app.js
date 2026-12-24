// Senior Pomidor — главное окно: лента вопросов и ответов, вкладки «Спросить» и «Слушать», чаты, панели.
"use strict";

const SRC_NAME = { voice: "голосом", f7: "со звука", text: "", materials: "материалы", quick: "", hint: "" };
const QUICKS = ["Короче", "Подробнее", "Объясни проще", "Пример"];
const LANGS = { cs: "C#", csharp: "C#", "c#": "C#", cpp: "C++", "c++": "C++", c: "C", py: "Python", python: "Python", js: "JavaScript", javascript: "JavaScript",
                ts: "TypeScript", typescript: "TypeScript", java: "Java", sql: "SQL", html: "HTML", css: "CSS", bash: "Bash", sh: "Bash", json: "JSON", go: "Go", php: "PHP", kotlin: "Kotlin" };
const st = { cards: new Map(), tab: "ask", hotkeys: {}, mathRender: true, mats: [], cut: false, shot: null, busy: false, panel: null, recLevels: [], rec: false, tail: false,
             listen: { paused: false, source: "system", error: "" }, state: "loading", text: "", compact: false, feeds: {} };
const plural = (n, one, few, many) => { const a = n % 100, b = n % 10; return a > 10 && a < 20 ? many : b === 1 ? one : b > 1 && b < 5 ? few : many; };
const moreText = n => tr(plural(n, "Показать ещё {n} строку", "Показать ещё {n} строки", "Показать ещё {n} строк"), { n });

// ======================================================================= Markdown + формулы + код
if (window.marked) marked.setOptions({ gfm: true, breaks: true });

function texHtml(tex, display) {
  if (!st.mathRender || !window.katex) return `<span class="mfall">${esc(tex)}</span>`;
  try { return katex.renderToString(tex, { displayMode: display, throwOnError: true, strict: "ignore", output: "html" }); }
  catch (e) { return `<span class="mfall">${esc(tex)}</span>`; }
}

function codeHtml(c, i) {
  let body = esc(c.body);
  if (window.hljs && c.body.length < 20000) {
    try {
      const lang = (c.lang || "").toLowerCase();
      body = lang && hljs.getLanguage(lang) ? hljs.highlight(c.body, { language: lang, ignoreIllegals: true }).value
                                            : (c.body.length < 4000 ? hljs.highlightAuto(c.body).value : body);
    } catch (e) { /* без подсветки */ }
  }
  const lines = c.body.split("\n").length, long = lines > 12;      // длинный код — первые 10 строк, остальное по кнопке
  return `<div class="codeb${long ? " long" : ""}"><div class="ch"><span>${esc(LANGS[(c.lang || "").toLowerCase()] || c.lang || tr("код"))}</span>` +
         `<button class="cp" data-code="${i}">${tr("Копировать")}</button></div><pre class="code"><code>${body}</code></pre>` +
         (long ? `<button class="more" data-n="${lines - 10}">${moreText(lines - 10)}</button>` : "") + `</div>`;
}

// → {html, codes}
function renderMd(md) {
  const codes = [], inl = [], maths = [];
  let s = String(md || "").replace(/\r\n/g, "\n");
  // 1) блоки кода (в том числе ещё не закрытый — пока ответ печатается)
  s = s.replace(/```([^\n`]*)\n([\s\S]*?)(?:```|$)/g, (m, lang, body) => {
    codes.push({ lang: lang.trim(), body: body.replace(/\n$/, "") });
    return `\n\n@@C${codes.length - 1}@@\n\n`;
  });
  // 2) код в строке
  s = s.replace(/`([^`\n]+)`/g, (m, c) => { inl.push(c); return `@@I${inl.length - 1}@@`; });
  // 3) формулы
  const put = (tex, disp) => { maths.push({ tex: tex.trim(), disp }); return disp ? `\n\n@@D${maths.length - 1}@@\n\n` : `@@M${maths.length - 1}@@`; };
  s = s.replace(/\$\$([\s\S]+?)\$\$/g, (m, t) => put(t, true))
       .replace(/\\\[([\s\S]+?)\\\]/g, (m, t) => put(t, true))
       .replace(/\\\(([\s\S]+?)\\\)/g, (m, t) => put(t, false))
       .replace(/(^|[^\\$\w])\$(?!\s)([^\n$]+?)(?<![\s\\])\$(?![\w$])/g, (m, pre, t) => pre + put(t, false));
  let html = window.marked ? marked.parse(s) : `<p>${esc(s).replace(/\n/g, "<br>")}</p>`;
  html = html.replace(/<p>\s*@@D(\d+)@@\s*<\/p>/g, (m, i) => texHtml(maths[+i].tex, true))
             .replace(/@@D(\d+)@@/g, (m, i) => texHtml(maths[+i].tex, true))
             .replace(/@@M(\d+)@@/g, (m, i) => texHtml(maths[+i].tex, false))
             .replace(/@@I(\d+)@@/g, (m, i) => `<code>${esc(inl[+i])}</code>`)
             .replace(/<p>\s*@@C(\d+)@@\s*<\/p>/g, (m, i) => codeHtml(codes[+i], +i))
             .replace(/@@C(\d+)@@/g, (m, i) => codeHtml(codes[+i], +i));
  return { html, codes: codes.map(c => c.body) };
}

// ответы на F7: «Скажи:» — главное (подпись «Подсказка» уже есть у карточки), «Если спросят подробнее» — мельче
function decorate(el, inTip) {
  for (const p of el.querySelectorAll(":scope > p")) {
    const f = p.firstElementChild, txt = p.textContent.trim();
    if (f && f.tagName === "STRONG" && /^(скажи|say):?$/i.test(f.textContent.trim()) && p.firstChild === f) {
      f.remove();
      const d = document.createElement("div"); d.className = "say";
      d.innerHTML = (inTip ? "" : `<b>${esc(tr("Скажи"))}:</b> `) + p.innerHTML.replace(/^\s*:?\s*/, "");
      p.replaceWith(d);
    } else if (/^(\*\*)?(если спросят|якщо (запитають|спитають)|if (they|asked))/i.test(txt)) p.classList.add("more-t");
  }
}

// ======================================================================= лента (своя у каждой вкладки)
for (const [k, id] of [["ask", "feedAsk"], ["listen", "feedListen"]]) {
  const el = $(id), spacer = document.createElement("div");
  spacer.className = "spacer"; el.appendChild(spacer);
  st.feeds[k] = { el, spacer, end: spacer, lastId: null, follow: true };
}
st.feeds.listen.end = $("recb");       // запись вопроса — всегда последней в ленте
const cur = () => st.feeds[st.tab];

function setTab(name) {
  if (st.tab !== name) {
    st.tab = name;
    document.documentElement.classList.toggle("t-listen", name === "listen");
    $("viewAsk").hidden = name !== "ask"; $("viewListen").hidden = name !== "listen";
    drawSect();
    document.querySelectorAll("#tabs button").forEach(b => b.setAttribute("aria-pressed", b.dataset.tab === name));
    fit(); if (cur().follow) toLast();
  }
  drawState();
}
$("tabs").onclick = e => { const b = e.target.closest("button"); if (b) setTab(b.dataset.tab); };

function addSys(text, kind) {
  const d = document.createElement("div"), f = cur();
  d.className = "sys " + (kind || "");
  d.innerHTML = ic(kind === "err" ? "error" : kind === "hint" ? "bulb" : "info", "s") + `<span>${esc(text)}</span>`;
  f.el.insertBefore(d, f.end);
  if (st.tab === "listen" && kind === "err") setSect("hints");      // лента — в «Подсказках»: ошибку должно быть видно
  drawListen();
  fit();
  if (f.follow && f.lastId == null) f.el.scrollTop = f.el.scrollHeight;
}

function begin(p) {
  if (!p.old) { closePanel(); closeChats(); }
  const tab = p.tab === "listen" ? "listen" : "ask", f = st.feeds[tab];
  const c = document.createElement("div");
  c.className = "card cur";
  const meta = [p.src ? tr(SRC_NAME[p.src]) : "", p.t, p.meta ? tr(p.meta) : ""].filter(Boolean).join(" · ");
  const thumb = p.thumb ? `<img class="thumb" src="${p.thumb}" alt="" data-shot="${p.id}">` : "";
  const wait = '<div class="wait"><i></i><i></i><i></i></div>';
  // «Короче» — надпись программы (переводится), вопрос словами — текст человека
  const asked = () => esc(p.src === "quick" || p.src === "hint" && QUICKS.includes(p.question) ? tr(p.question) : p.question);
  if (p.src === "hint") {
    c.innerHTML = `<div class="q"><div class="qtext">${asked()}</div></div><div class="tipc"><small>Подсказка</small><div class="a">${wait}</div></div>`;
  } else if (tab === "listen") {
    c.innerHTML = `<div class="heardq"><div><small>Услышал</small><div class="qtext">${esc(p.question)}</div>${thumb}</div>` +
      `<button class="ib" data-fix="${p.id}" aria-label="Исправить услышанное" data-tip="Исправить услышанное">${ic("pencil")}</button></div><div class="tipc"><small>Подсказка</small><div class="a">${wait}</div></div>`;
  } else {
    c.innerHTML = `<div class="q">${thumb}<div class="qtext">${asked()}</div><div class="meta">${esc(meta)}</div></div><div class="a">${wait}</div>`;
  }
  f.el.querySelectorAll(".card.cur").forEach(x => x.classList.remove("cur"));
  f.el.insertBefore(c, f.end);
  st.cards.set(p.id, { id: p.id, el: c, md: "", codes: [], tab });
  f.lastId = p.id; f.follow = true;
  setTab(tab);
  if (tab === "listen") setSect("hints");
  fit(); toLast();
}

function setAnswer(p) {
  const card = st.cards.get(p.id);
  if (!card) return;
  card.md = p.md || "";
  const f = st.feeds[card.tab], a = card.el.querySelector(".a"), keep = f.follow ? null : f.el.scrollTop;
  const open = [...a.querySelectorAll(".codeb")].map(x => x.classList.contains("open"));
  const r = renderMd(card.md);
  card.codes = r.codes;
  a.innerHTML = r.html + (p.final ? "" : '<span class="caret"></span>');
  a.querySelectorAll(".codeb").forEach((x, i) => { if (open[i]) toggleCode(x, true); });
  if (!p.final) {   // курсор печати — в конец последнего абзаца
    const caret = a.querySelector(":scope > .caret"), last = caret && caret.previousElementSibling;
    if (last && /^(P|UL|OL)$/.test(last.tagName)) (last.tagName === "P" ? last : last.querySelector("li:last-child") || last).appendChild(caret);
  }
  decorate(a, card.tab === "listen");
  fit();
  if (f.follow) toLast(); else f.el.scrollTop = keep;
}

function finish(p) {
  const card = st.cards.get(p.id);
  if (!card) return;
  if (p.md !== undefined) setAnswer({ id: p.id, md: p.md, final: true });
  const a = card.el.querySelector(".a");
  a.querySelectorAll(".caret, .wait").forEach(x => x.remove());
  if (!card.md.trim() && !p.error && !p.note) a.innerHTML = `<p class="note">${esc(tr("(пустой ответ)"))}</p>`;
  if (p.error) a.insertAdjacentHTML("beforeend", `<div class="errl">${ic("error")}<span>${esc(p.error)}</span></div>` + (p.hint ? `<p class="hint">${esc(tr(p.hint))}</p>` : ""));
  if (p.note) a.insertAdjacentHTML("beforeend", `<p class="note">${esc(tr(p.note))}</p>`);
  const acts = document.createElement("div");
  acts.className = "acts" + (p.error ? " need" : "");
  if (card.md.trim()) acts.innerHTML = `<button class="btn cpa" data-act="copy" aria-label="Копировать ответ" data-tip="Копировать ответ">${ic("copy", "s")}</button>` +
    (p.quick ? QUICKS.filter(x => card.tab === "ask" || x !== "Объясни проще").map(x => `<button class="btn" data-quick="${x}">${x}</button>`).join("") : "");
  if (p.error && p.login) acts.innerHTML += '<button class="btn pri" data-act="login">Войти в Claude</button>';
  if (p.error && p.fix) acts.innerHTML += '<button class="btn pri" data-act="settings">Открыть настройки</button>';
  if (acts.innerHTML) card.el.appendChild(acts);
  if (card.tab === "listen" && !p.old) newHint();
  fit();
  if (st.feeds[card.tab].follow) toLast();
}

function toggleCode(box, on) {
  const b = box.querySelector(".more");
  if (!b) return;
  const open = box.classList.toggle("open", on);
  b.textContent = open ? tr("Свернуть код") : moreText(+b.dataset.n);
}
const cardOf = el => [...st.cards.values()].find(c => c.el.contains(el));
$("body").addEventListener("click", e => {
  const fix = e.target.closest("[data-fix]");
  if (fix) return void api("listen_ui", "fix", +fix.dataset.fix);
  const cp = e.target.closest(".cp"), more = e.target.closest(".codeb .more"), b = e.target.closest(".acts .btn"), th = e.target.closest(".thumb");
  if (cp) { const c = cardOf(cp); if (c) { api("copy", c.codes[+cp.dataset.code] || "", "код"); cp.textContent = tr("Скопировано"); setTimeout(() => { cp.textContent = tr("Копировать"); }, 1600); } }
  else if (more) { cur().follow = false; toggleCode(more.closest(".codeb")); fit(); }
  else if (b) {
    if (b.dataset.act === "copy") api("copy", cardOf(b).md, "ответ");
    else if (b.dataset.act === "settings") api("open_settings", "models");
    else if (b.dataset.act === "login") api("login");
    else if (b.dataset.quick) api("quick", b.dataset.quick, cardOf(b).id);
  } else if (th) api("shot_full", +th.dataset.shot).then(url => { if (url) { $("zoomImg").src = url; $("zoom").classList.add("on"); } });
});
$("zoom").onclick = () => $("zoom").classList.remove("on");

// «Спросить»: новый вопрос встаёт в верх окна, ответ дописывается ниже; пустое место снизу — чтобы было куда подняться.
// «Слушать»: новое — внизу, прежняя подсказка остаётся видна над ним, пока есть место
const lastCard = f => f.lastId != null && st.cards.get(f.lastId);
function fit() {
  const f = cur(), last = lastCard(f);
  f.spacer.style.height = last && st.tab === "ask" ? Math.max(0, f.el.clientHeight - last.el.offsetHeight - 28) + "px" : "0px";
  updDown();
}
function toLast() { const f = cur(), last = lastCard(f); if (st.tab === "listen" && (st.rec || st.tail)) f.el.scrollTop = f.el.scrollHeight; else if (last) f.el.scrollTop = last.el.offsetTop - 12; updDown(); }
function updDown() {
  const f = cur(), last = lastCard(f);
  let need = false;
  if (last && !f.follow) { const r = last.el.getBoundingClientRect(), fr = f.el.getBoundingClientRect(); need = r.top > fr.bottom - 40 || r.bottom < fr.top + 10; }
  $("down").classList.toggle("on", need);
}
// сам листает — окно больше не прыгает к ответу
for (const f of Object.values(st.feeds)) {
  f.el.addEventListener("wheel", () => { f.follow = false; setTimeout(updDown, 50); }, { passive: true });
  f.el.addEventListener("pointerdown", e => { if (e.offsetX > f.el.clientWidth) f.follow = false; });
  f.el.addEventListener("keydown", e => { if (/Page|Arrow|Home|End/.test(e.key)) f.follow = false; });
  f.el.addEventListener("scroll", updDown, { passive: true });
  new ResizeObserver(() => { if (f === cur()) { fit(); if (f.follow) toLast(); } }).observe(f.el);
}
$("down").onclick = () => { cur().follow = true; toLast(); };

// ======================================================================= шапка и состояние
$("bGear").onclick = () => api("open_settings");
$("bCompact").onclick = () => api("toggle_compact");
$("pill").onclick = () => { if (pairLive()) { setTab("listen"); setSect("pair"); } api("toggle_compact"); };
$("bHide").onclick = () => api("hide");
$("shield").onclick = () => { if (st.compact) api("toggle_compact"); showCheck(); };
$("head").addEventListener("dblclick", e => { if (!e.target.closest("button")) api("toggle_compact"); });
$("hhOk").onclick = () => { $("hideHint").classList.remove("on"); api("hide_ok"); };

// шапка не помещается (узкое окно, длинный язык, крупная точка записи) — уступает по шагам, самое нужное остаётся
function squeeze() {
  const cl = document.documentElement.classList;
  cl.remove("sq1", "sq2", "sq3");
  if (st.compact) return;
  for (const step of ["sq1", "sq2", "sq3"]) { if ($("tabs").offsetWidth <= $("mid").clientWidth - 8) break; cl.add(step); }
  document.querySelectorAll("#tabs button").forEach(b => { b.dataset.tip = cl.contains("sq3") ? b.getAttribute("aria-label") : ""; });
}
for (const id of ["head", "tabs"]) new ResizeObserver(squeeze).observe($(id));

function drawState() {
  const L = st.listen, key = st.hotkeys.listen || "F7", listenTab = st.tab === "listen";
  const setDot = (el, cls) => { el.className = "dot " + cls; };
  // строка над полем: только когда что-то происходит (в покое окно чистое)
  const quiet = st.state === "idle" && !st.step, recNow = st.rec || st.tail;
  const cls = st.state === "error" ? "err" : st.state === "download" || st.state === "loading" ? "warn" : quiet ? "" : "on" + (st.step ? " pulse" : "");
  $("status").classList.toggle("on", !(listenTab && recNow) && (!quiet || !!st.heard));
  $("statusTxt").textContent = quiet ? "" : st.text; $("statusTxt").hidden = quiet;
  document.querySelector("#status .dot").hidden = quiet;
  setDot(document.querySelector("#status .dot"), cls);
  drawListen();
  // свёрнутое окно
  const live = quiet && pairLive();
  $("pillTime").hidden = !live;
  $("pillTxt").textContent = !quiet ? st.text : live ? "Пара" : listenTab ? (L.paused ? "Прослушивание на паузе" : "Слушаю") : "Спросить";
  setDot(document.querySelector("#pill .dot"), recNow ? "rec pulse" : !quiet ? cls : live ? pairDot() : listenTab && !L.paused ? "on" : "");
  $("pillKey").textContent = tr("{key} подсказка", { key }); $("pillKey").hidden = !(quiet && listenTab && !L.paused && !live);
  $("send").innerHTML = ic(st.busy ? "stop" : "send");
  $("send").setAttribute("aria-label", tr(st.busy ? "Остановить" : "Отправить"));
  $("send").dataset.tip = st.busy ? "Остановить" : "Отправить (Enter)";
  $("bMic").classList.toggle("on", st.state === "await" || st.step === "hear" && !recNow);
}

// ======================================================================= поле вопроса
const inp = $("inp");
inp.addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); submit(); }
  else if (e.key === "Escape") { inp.value = ""; inp.blur(); }
});
function submit() { const v = inp.value.trim(); if (!v) return; inp.value = ""; api("submit", v); }
$("send").onclick = () => { if (st.busy && !inp.value.trim()) api("cancel"); else { submit(); inp.focus(); } };
$("bShot").onclick = () => api("pick_region");
$("bMic").onclick = () => api("talk");
$("bClasses").onclick = () => api("classes", $("bClasses").getAttribute("aria-pressed") !== "true");     // загорится, когда ответит программа
$("model").insertAdjacentHTML("beforeend", ic("up", "s"));

// ----------------------------------------------------------------------- кто отвечает: окошко с моделями подключённых сервисов
const modelsOpen = () => menuEl.classList.contains("on") && menuEl._anchor === $("model");
const STATES = { loading: "Загружаю список моделей…", error: "Список моделей не загрузился" };
$("model").onclick = async () => {
  if (modelsOpen()) return closeMenu();
  const known = await api("models");                  // сначала — что известно сразу, потом — списки сервисов из интернета
  if (!known) return;
  openMenu($("model"), "", true);
  drawModels(known);
  const full = await api("models", true);              // заодно узнаём, запущена ли модель на этом компьютере
  if (full && modelsOpen() && JSON.stringify(full) !== JSON.stringify(known)) drawModels(full);
};
function drawModels(r) {
  const old = menuEl.querySelector(".find input"), text = old ? old.value : "", top = menuEl.scrollTop;
  const groups = r.groups.map(g => `<div class="g"><div class="lbl">${esc(g.title)}</div>` + g.models.map(([id, name]) => {
    const on = g.id === r.service && id === g.model;
    return `<button class="it" data-v="${esc(g.id + " " + id)}" aria-selected="${on}"><span class="t ${id === name ? "notr" : ""}">${esc(name)}</span>${on ? ic("check", "s") : ""}</button>`;
  }).join("") + (g.state ? `<div class="none">${STATES[g.state]}</div>` : "") + "</div>").join("");
  const many = r.groups.reduce((n, g) => n + g.models.length, 0) > 12;
  menuEl.classList.add("models");
  menuEl.innerHTML = (many ? '<div class="find"><input type="text" autocomplete="off" spellcheck="false" aria-label="Найти модель" placeholder="Найти модель"></div>' : "") +
    groups + `<div class="none" id="noModels" hidden>Ничего не найдено</div><div class="foot"><div class="sep"></div><button class="it" data-v="settings">${ic("sliders")}<span class="t">Другие сервисы и ключи…</span></button></div>`;
  menuEl._pick = v => {
    if (v === "settings") return api("open_settings", "models");
    const i = v.indexOf(" ");
    api("use_model", v.slice(0, i), v.slice(i + 1));
  };
  if (many) {
    const f = menuEl.querySelector(".find input");
    f.value = text; f.oninput = () => filterModels(f.value); f.focus({ preventScroll: true });
    f.onkeydown = e => { if (e.key === "Enter") { const it = [...menuEl.querySelectorAll(".g .it")].find(x => x.offsetParent); if (it) it.click(); } };
    filterModels(text);
  }
  placeMenu($("model"), true);
  menuEl.scrollTop = top;
}
function filterModels(text) {
  const words = text.toLowerCase().split(/\s+/).filter(Boolean);
  let found = false;
  for (const g of menuEl.querySelectorAll(".g")) {
    const title = g.firstChild.textContent.toLowerCase();
    let any = false;
    g.querySelectorAll(".it").forEach(it => { const s = title + " " + it.textContent.toLowerCase(); it.hidden = !words.every(w => s.includes(w)); any = any || !it.hidden; });
    g.hidden = !any && words.length > 0; found = found || any;
  }
  $("noModels").hidden = found || !words.length;
  placeMenu($("model"), true);
}
$("bMat").onclick = e => {
  const items = st.mats.map(m => `<button class="it" data-v="rm:${m.id}">${ic(m.icon)}<span class="t notr">${esc(m.title)}</span>${ic("close", "s")}</button>`).join("");
  if (openMenu(e.currentTarget, `<button class="it" data-v="files">${ic("clip")}<span class="t">Прикрепить файлы…</span></button>` +
    `<button class="it" data-v="paste">${ic("paste")}<span class="t">Текст из буфера</span><span class="r">Ctrl+V</span></button>` +
    (items ? `<div class="sep"></div><div class="lbl">Материалы (щёлкни, чтобы убрать)</div>${items}<button class="it" data-v="clear">${ic("trash")}<span class="t">Убрать все</span></button>` : ""), true))
    menuEl._pick = v => v === "files" ? api("pick_files") : v === "paste" ? api("paste_material") : v === "clear" ? api("clear_materials") : api("remove_material", v.slice(3));
};
function drawChips() {
  const box = $("chips");
  box.innerHTML = (st.shot ? `<span class="chip" data-tip="К следующему вопросу приложится этот кусок экрана">${ic("camera", "s")}<span class="t">${st.shot.w}×${st.shot.h}</span><button class="x" data-rm="shot" aria-label="Убрать">${ic("close", "s")}</button></span>` : "") +
    st.mats.map(m => `<span class="chip">${ic(m.icon, "s")}<span class="t notr">${esc(m.title)}</span><button class="x" data-rm="${m.id}" aria-label="Убрать">${ic("close", "s")}</button></span>`).join("") +
    (st.cut ? '<span class="chip warn">Часть текста не поместилась: материалов слишком много</span>' : "");
  box.classList.toggle("on", !!box.innerHTML);
  fit();
}
$("chips").onclick = e => { const x = e.target.closest("[data-rm]"); if (x) x.dataset.rm === "shot" ? api("clear_shot") : api("remove_material", x.dataset.rm); };

document.addEventListener("keydown", e => {
  if (e.key === "Escape") {
    if ($("zoom").classList.contains("on")) $("zoom").classList.remove("on");
    else if ($("modal").classList.contains("on")) $("modal").classList.remove("on");
    else if (menuEl.classList.contains("on")) closeMenu();
    else if (st.panel) closePanel(); else closeChats();
  }
  if (!e.ctrlKey || e.altKey) return;
  if (e.code === "Equal" || e.code === "NumpadAdd") { api("font", 1); e.preventDefault(); }
  else if (e.code === "Minus" || e.code === "NumpadSubtract") { api("font", -1); e.preventDefault(); }
  else if (e.code === "KeyV" && !e.target.matches("input, textarea")) { api("paste_material"); e.preventDefault(); }   // по коду клавиши — и в русской раскладке
});
document.addEventListener("wheel", e => { if (e.ctrlKey) { api("font", e.deltaY < 0 ? 1 : -1); e.preventDefault(); } }, { passive: false });
// перетащенный текст (файлы ловит сама программа — ей нужны полные пути)
document.addEventListener("dragover", e => e.preventDefault());
document.addEventListener("drop", e => {
  e.preventDefault();
  if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) return;
  const t = e.dataTransfer && e.dataTransfer.getData("text");
  if (t && t.trim()) api("drop_text", t);
});

// ======================================================================= чаты
let findT;
const dayKey = d => d.getFullYear() * 10000 + d.getMonth() * 100 + d.getDate();
async function loadChats() {
  const r = await api("chats", $("find").value) || { items: [] };
  const now = new Date(), yest = new Date(now); yest.setDate(now.getDate() - 1);
  let group = "", html = r.saving === false ? '<div class="none">Сохранение чатов выключено в настройках.</div>' : "";
  for (const c of r.items) {
    const d = new Date(c.t.replace(" ", "T")), k = dayKey(d);
    const g = k === dayKey(now) ? "Сегодня" : k === dayKey(yest) ? "Вчера" : "Раньше";
    const when = g === "Раньше" ? d.toLocaleDateString(document.documentElement.lang, { day: "numeric", month: "long" }) : c.t.slice(11, 16);
    if (g !== group) { group = g; html += `<div class="g">${g}</div>`; }
    html += `<button data-chat="${esc(c.id)}" aria-current="${c.id === r.current ? "page" : "false"}"><span class="n notr">${esc(c.title)}</span><span class="m">${esc(tr(c.tab === "listen" ? "Слушать" : "Спросить"))} · ${esc(when)}</span></button>`;
  }
  if (!r.items.length) html += `<div class="none">${$("find").value.trim() ? "Ничего не найдено" : "Здесь появятся твои чаты"}</div>`;
  $("chatList").innerHTML = html;
}
function closeChats() { document.documentElement.classList.remove("chats"); $("bMenu").classList.remove("on"); }
$("bMenu").onclick = () => {
  if (st.compact) api("toggle_compact");
  if (document.documentElement.classList.toggle("chats")) { $("bMenu").classList.add("on"); $("find").value = ""; loadChats(); } else closeChats();
};
$("scrim").onclick = closeChats;
$("bNew").onclick = () => { closeChats(); api("reset"); };
$("find").oninput = () => { clearTimeout(findT); findT = setTimeout(loadChats, 180); };
$("chatList").onclick = e => { const b = e.target.closest("[data-chat]"); if (b) { closeChats(); api("open_chat", b.dataset.chat); } };
$("bHelp").onclick = () => { closeChats(); api("open_help"); };
$("bQuit").onclick = () => { closeChats(); if (pairLive()) askQuitPair(); else ask("Выйти из программы? Голос и клавиши перестанут работать.", () => api("quit"), "Выйти"); };

// ======================================================================= панели: справка и проверка невидимости
function openPanel(name, title, html) {
  closeMenu(); closeChats();
  st.panel = name;
  $("panelBody").innerHTML = `<div class="ph"><h2>${esc(title)}</h2><button class="ib" id="phX" aria-label="Закрыть">${ic("close")}</button></div>${html}`;
  $("phX").onclick = closePanel;
  $("panel").classList.add("on");
}
function closePanel() { st.panel = null; $("panel").classList.remove("on"); }
$("panel").addEventListener("pointerdown", e => { if (e.target === $("panel")) closePanel(); });

async function showCheck() {
  const title = "Так тебя видят на демонстрации";
  openPanel("check", title, '<div class="pnote">Делаю снимок экрана…</div>');
  const r = await api("capture_check");
  if (st.panel !== "check") return;
  if (!r) return openPanel("check", title, '<div class="badmsg">Не удалось сделать снимок.</div>');
  const [L, T, R, B] = r.rect;
  openPanel("check", title, `<div class="${r.ok ? "okmsg" : "badmsg"}">${esc(r.msg)}</div>` +
    `<div class="ccheck"><img src="${r.img}" alt=""><div class="frame" style="left:${L / r.w * 100}%;top:${T / r.h * 100}%;width:${(R - L) / r.w * 100}%;height:${(B - T) / r.h * 100}%"></div></div>` +
    '<div class="pnote">Защита не спасает от камеры телефона, некоторых программ удалённого доступа (AnyDesk, TeamViewer) и очень старых драйверов захвата.</div>');
}

// ======================================================================= события из программы
let heardT, ghostT;
const H = {
  init(p) {
    setI18n(p.i18n); trTree(document.body);
    applyTheme(p.theme); H.font(p); H.hotkeys(p.hotkeys); H.mode(p.mode); H.prefs(p);
    H.textinput({ on: p.text_input }); H.compact({ on: p.compact });
    st.inited = true;
  },
  prefs(p) {
    applyView(p);
    if ("math" in p) st.mathRender = !!p.math;
    const cl = document.documentElement.classList;
    if ("ghost" in p) cl.toggle("ghost", !!p.ghost);
    if ("ghost_fade" in p) {
      document.documentElement.style.setProperty("--ghost", Math.max(.05, 1 - p.ghost_fade));
      if (st.inited) { cl.add("ghostpreview"); clearTimeout(ghostT); ghostT = setTimeout(() => cl.remove("ghostpreview"), 1500); }   // двигают ползунок — показываем, как будет
    }
  },
  theme: applyTheme,
  font(p) { document.documentElement.style.setProperty("--fs", p.fs + "px"); fit(); },
  hotkeys(p) {
    st.hotkeys = p || {};
    $("bShot").dataset.tip = tr("Снимок части экрана ({key})", { key: p.region });
    $("bMic").dataset.tip = tr("Сказать голосом ({key})", { key: p.talk });
    $("bHide").dataset.tip = tr("Спрятать окно ({key})", { key: p.toggle });
    $("heKey").textContent = p.listen;
    $("heTxt").textContent = tr("Нажми {key} в начале вопроса и ещё раз в конце. Ответ появится здесь.", { key: p.listen });
    drawState();
  },
  mode(p) { $("modelTxt").textContent = p.name || "не настроено"; $("model").classList.toggle("bad", !p.ok); },
  status(p) {
    st.step = p.step; st.state = p.state; st.text = p.text || ""; st.busy = p.step === "think" || p.step === "answer";
    document.documentElement.classList.toggle("busy", st.busy);      // призрачный режим не бледнеет, пока идёт ответ
    drawState();
  },
  heard(p) {
    st.heard = !!p.text; $("heard").textContent = p.text || "";
    clearTimeout(heardT);
    if (p.text && !p.sticky) heardT = setTimeout(() => { st.heard = false; $("heard").textContent = ""; drawState(); }, 6000);
    drawState();
  },
  begin, answer: setAnswer, finish,
  sys(p) { addSys(p.text, p.kind); },
  clear() {
    st.cards.clear();
    for (const f of Object.values(st.feeds)) { f.lastId = null; f.follow = true; f.el.querySelectorAll(".card, .sys").forEach(x => x.remove()); }
    drawListen(); fit();
  },
  hover(p) { document.documentElement.classList.toggle("hover", !!p.on); },
  rec(p) {
    const start = p.on && !st.rec && !st.tail;
    if (start) { setTab("listen"); setSect("hints"); cur().follow = true; }
    st.rec = !!p.on && !p.tail; st.tail = !!p.on && !!p.tail;
    document.documentElement.classList.toggle("recording", !!p.on);
    $("recT").textContent = st.rec ? p.time || "" : "";
    if (p.on) { st.recLevels.push(Math.max(0, Math.min(1, p.level || 0))); st.recLevels = st.recLevels.slice(-80); } else st.recLevels = [];
    drawState();
    // распознаём наживо — вместо «Записываю вопрос» и волны последние услышанные слова
    const say = p.on && p.say || "";
    $("recSay").hidden = !say; $("recTxt").hidden = $("wave").hidden = !!say; $("recSay").firstElementChild.textContent = say;
    if (p.on) drawWave($("wave"), st.recLevels, st.tail ? "--teal" : "--accent");
    if (start) toLast();
  },
  listen(p) { st.listen = p; drawState(); },
  pair(p) { setPair(p); },
  pair_ask: askContinue,
  ask_quit(p) { closePanel(); closeChats(); askQuitPair(p.restart); },
  ask_space(p) { ask(p.text, () => api("listen_ui", "start", "force"), "Всё равно записать"); },
  ask_model: askModel,
  notice(p) { ask(p.text); },
  mats(p) { st.mats = p.items || []; st.cut = !!p.cut; $("bMat").classList.toggle("on", st.mats.length > 0); drawChips(); },
  classes(p) {
    const b = $("bClasses");
    b.classList.toggle("on", !!p.on); b.setAttribute("aria-pressed", !!p.on);
    b.dataset.tip = p.on ? "Отвечаю по твоим парам. Щёлкни, чтобы выключить" : "Мои пары: отвечать по расшифровкам и конспектам";
  },
  shot(p) { st.shot = p && p.w ? p : null; drawChips(); },
  shield(p) {
    $("shield").className = p.level;
    $("shield").innerHTML = ic(p.level === "ok" ? "eyeoff" : "eye");
    $("shield").dataset.tip = p.level === "ok" ? "Невидимо для показа и записи экрана" : p.text;
  },
  compact(p) {
    st.compact = !!p.on;
    document.documentElement.classList.toggle("island", st.compact);
    $("bCompact").innerHTML = ic(p.on ? "down" : "up");
    $("bCompact").dataset.tip = p.on ? "Развернуть окно" : "Свернуть до шапки";
    if (p.on) { closePanel(); closeChats(); closeMenu(); }
    else setTimeout(() => { fit(); if (cur().follow) toLast(); }, 60);
  },
  click(p) { const b = $("clickBadge"); b.hidden = !p.on; b.textContent = tr("Клики проходят сквозь окно. Вернуть: {key}", { key: p.key }); },
  hidehint(p) { $("hhKey").textContent = p.key; $("hhTxt").textContent = tr("Чтобы вернуть его, нажми {key} или запусти программу ещё раз.", { key: p.key }); $("hideHint").classList.add("on"); $("hhOk").focus(); },
  textinput(p) { $("ask").classList.toggle("off", !p.on); drawListen(); },
  focus() { closePanel(); closeChats(); setTab("ask"); inp.focus(); },
  scroll(p) {
    const el = st.tab === "listen" && sect === "pair" ? $("pair") : cur().el;
    cur().follow = false; el.scrollBy({ top: (p.dir === "up" ? -1 : 1) * el.clientHeight * .6, behavior: "smooth" });
  },
  toast(p) { toast(p.icon, p.text); },
  help(p) {
    openPanel("help", "Справка", (p.mode ? `<div class="pnote">${esc(tr("Отвечает: {name}", { name: p.mode }))}</div>` : "") + p.sections.map(([t, rows]) =>
      `<div class="hsec">${esc(t)}</div>` + rows.map(([k, v]) => `<div class="hrow"><b>${esc(k)}</b><span>${esc(v)}</span></div>`).join("")).join(""));
  },
  check: showCheck,
};
drawState();
startPage(H);
