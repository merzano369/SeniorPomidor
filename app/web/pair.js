// Senior Pomidor — вкладка «Слушать»: разделы «Подсказки» (F7) и «Пара» (запись пары и конспект), кнопки внизу.
// Здесь только вид. Состояние пары присылает программа — событие "pair" (можно только изменившиеся поля):
//   stage     before | all | live | writing | ready | text      что показывать; all — «Все пары»; text — расшифровка прошлой пары (doc.title и lines)
//   subject, subjects[]                            выбранный предмет и список для выбора
//   secs                                           сколько записано, секунд
//   levels[]  0…1                                  громкость звука (до записи)
//   past[]    {id, title, subject, date: "ГГГГ-ММ-ДД", secs, note, saved, wait, text}     прошлые пары; note — конспект есть, saved — он сохранён в
//             файл; wait — [расшифровано, всего] минут, пока расшифровка не готова, иначе null; text — читать уже есть что
//   paused, silent (минут без звука, 0 — звук есть), device, done (расшифровано до, секунд; 0 — расшифровки нет), note (почему
//             запись встала на паузу сама)                                                          во время записи
//   about[]   абзацы «О чём речь» (Markdown); aboutSpan [с, по] — о каких секундах пары; aboutFull — это все 3 минуты; aboutNote — что
//             происходит или почему объяснения нет
//   lines[] {id: номер абзаца, t: секунда, text, fixed: текст исправлен}     расшифровка;  на экране text в doc — id и название пары
//   edited    {id, ok}                             правка абзаца id сохранена (ok) или нет — тогда поле остаётся открытым
//   job, progress 0…1, now, offline                конспект какой пары делается сейчас (id или ""), сколько готово, что пишется; offline — ждём интернет
//   queue[], fails {id: почему}                    пары, которые ждут своей очереди; пары, конспект которых не получился
//   parts                                          что будет в конспекте (строка);  на экране writing в doc — id и название пары
//   doc       {id, title, sections: [{title, md}]} готовый конспект; знак CHECK в тексте — метка «проверь» (notes.CHECK)
//   path, saved, error                             папка и файл; saved — уже записан туда; error — почему не записался
//   copied    true                                 конспект скопирован: кнопка 2 секунды показывает «Скопировано»
//   badge                                          цифра у «Пара»: сколько готовых конспектов ещё не открыто
// Нажатия уходят в программу: api("listen_ui", действие, значение) — App.listen_ui.
// Ещё события: pair_ask {text} — запись встала сама: продолжить или завершить; ask_quit {restart} — выход из любого места, пока идёт
// запись (restart — что запустить потом); ask_space {text} — мало места, записывать ли; ask_model {text} — скачать ли модель про запас;
// notice {text} — сообщение с «Понятно».
// Действия: start (force — и при нехватке места), subject (выбранный или новый, можно и во время записи), note (id пары — открыть конспект, посмотреть, как он делается, или сделать), again (сделать заново открытый), cancel_note (не делать тот, что на экране), seen (id — готовый конспект увидели), back (на шаг назад: от конспекта к списку, от «Все пары» к последним), all («Все пары»), lecture_subject ([id, предмет]), delete (id: пару со всем, что о ней есть), pause, resume, finish, about, silence_ok, transcript (id пары; без него — пара открытого конспекта), model (скачать модель про запас), folder, save, copy, reveal (показать в папке),
// screen ("1"/"0" — делать ли снимок экрана к вопросу F7; сейчас так или нет — screen в событии listen),
// fix_text ([id пары, id абзаца, текст]), restore_text ([id пары, id абзаца]: вернуть, как было), draft (то же, что fix_text, но ещё не сохранять; null — черновика нет), text_note (сделать заново конспект пары, расшифровка которой открыта),
// quit (завершить пару и выйти; значение — restart из ask_quit), fix (номер подсказки — исправить услышанное).
"use strict";

const CHECK = "\ue000";
const PAIR = { stage: "before", subject: "", subjects: [], secs: 0, levels: [], past: [], paused: false, silent: 0, device: "", note: "",
               done: 0, about: [], aboutNote: "", aboutSpan: null, aboutFull: false, lines: [], job: "", queue: [], fails: {}, offline: false, now: "", progress: 0, parts: "", doc: null, path: "", saved: false, error: "", copied: false, badge: 0 };
const pairLive = () => PAIR.stage === "live";
const pairInside = () => ["writing", "ready", "text", "all"].includes(PAIR.stage);      // есть куда вернуться
const pairDot = () => PAIR.paused ? "" : PAIR.silent ? "warn" : "rec pulse";
const two = n => String(n).padStart(2, "0");
const clock = s => (s >= 3600 ? Math.floor(s / 3600) + ":" : "") + two(Math.floor(s / 60) % 60) + ":" + two(Math.floor(s) % 60);
const hours = s => Math.floor(s / 3600) + ":" + two(Math.floor(s / 60) % 60);

// перерисовать, только если изменилось: иначе кнопка исчезла бы прямо под мышкой
function put(el, html) { if (el._html !== html) { el._html = html; el.innerHTML = html; } }

function drawWave(cv, levels, color) {
  const k = devicePixelRatio || 1, w = cv.width = Math.round(cv.clientWidth * k), h = cv.height = Math.round(cv.clientHeight * k);
  const g = cv.getContext("2d"), step = 7 * k, n = Math.floor(w / step);
  g.fillStyle = getComputedStyle(document.documentElement).getPropertyValue(color);
  for (let i = 0; i < n; i++) {
    const bar = Math.max(3 * k, (levels[levels.length - n + i] ?? 0) * h);
    g.beginPath(); g.roundRect(i * step, (h - bar) / 2, 3 * k, bar, 2 * k); g.fill();
  }
}

// ======================================================================= разделы
let sect = "hints", newHints = 0;
function setSect(name) {
  if (sect === name) return;
  sect = name;
  drawSect(); drawListen();
  if (name === "hints") { fit(); if (cur().follow) toLast(); }
}
function drawSect() {
  const pair = sect === "pair";
  if (!pair && st.tab === "listen") newHints = 0;
  if (!pair || st.tab !== "listen") leaveEdit();         // набранное в абзаце расшифровки сохраняется
  $("hints").hidden = pair; $("pair").hidden = !pair;
  document.documentElement.classList.toggle("t-pair", pair && st.tab === "listen");
  document.querySelectorAll("#sect button").forEach(b => b.setAttribute("aria-pressed", b.dataset.sect === sect));
}
$("sect").onclick = e => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.sect === "pair" && sect === "pair" && pairInside()) leaveEdit(() => api("listen_ui", "back"));   // ещё раз «Пара» — к прошлым парам
  else setSect(b.dataset.sect);
};
// подсказка готова, а человек смотрит на другое — цифра у «Подсказки»
function newHint() { if (st.tab !== "listen" || sect !== "hints") { newHints++; drawListen(); } }

// ======================================================================= вкладка целиком
function drawListen() {
  const L = st.listen, recNow = st.rec || st.tail, live = pairLive();
  const badge = (el, n) => { el.hidden = !n; el.textContent = n || ""; };
  badge($("nHints"), newHints); badge($("nPair"), PAIR.badge);
  for (const [id, on] of [["pairDot", live && sect === "hints"], ["tabDot", live && st.tab === "ask"]]) { $(id).hidden = !on; $(id).className = "dot " + pairDot(); }
  $("pillTime").textContent = clock(PAIR.secs);
  // «Подсказки»: слушание на паузе или не получается — строка сверху
  $("lnote").hidden = !(L.error || L.paused);
  $("lnoteTxt").textContent = L.error || "Приостановлено";
  document.querySelector("#lnote .dot").className = "dot " + (L.error ? "err" : "");
  $("bResume").hidden = !L.paused;
  $("recb").hidden = !recNow;
  $("recTxt").textContent = st.tail ? "Дослушиваю секунду…" : "Записываю вопрос";
  $("bRecX").hidden = !st.rec;
  // вопрос записан, но ещё распознаётся — приглашение «нажми F7» не показываем
  if (recNow) st.hearing = true; else if (!st.step) st.hearing = false;
  const cards = !!st.feeds.listen.el.querySelector(".card");
  const empty = !cards && !recNow && !st.hearing && !st.feeds.listen.el.querySelector(".sys");
  $("hintsEmpty").hidden = !empty; $("feedListen").hidden = empty;
  $("follow").hidden = !cards || $("ask").classList.contains("off");
  put($("lbar"), barHtml(empty));
  if (sect === "pair") drawPair();
}
$("bResume").onclick = () => api("listen_toggle");
$("bRecX").onclick = () => api("listen_cancel");
function followUp() { const v = $("fInp").value.trim(); if (!v) return; $("fInp").value = ""; api("ask_hint", st.feeds.listen.lastId, v); }
$("fSend").onclick = followUp;
$("fInp").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); followUp(); } else if (e.key === "Escape") e.target.blur(); });

// ======================================================================= кнопки внизу
function barHtml(empty) {
  const key = `<kbd>${esc(st.hotkeys.listen || "F7")}</kbd>`;
  const btn = (act, text, cls, icon) => `<button class="btn ${cls || ""}" data-do="${act}">${icon ? ic(icon) : ""}<span>${text}</span></button>`;
  const question = pri => `<button class="btn ${pri ? "pri grow" : ""}" data-listen ${st.tail ? "disabled" : ""}><span>${st.rec ? "Подсказать сейчас" : "Записать вопрос"}</span>${pri && empty ? "" : key}</button>`;
  // снимок экрана к вопросу F7: та же настройка, что и в «Моделях ИИ»
  const shot = `<button class="btn shot" data-do="screen" data-v="${st.listen.screen ? 0 : 1}" aria-pressed="${!!st.listen.screen}" aria-label="Снимок экрана к вопросу" data-tip="${st.listen.screen ? "Снимок экрана уйдёт вместе с вопросом. Щёлкни, чтобы выключить" : "Снимок экрана не делается. Щёлкни, чтобы включить"}">${ic("camera")}</button>`;
  if (sect === "hints") return question(true) + shot;
  if (PAIR.stage === "writing") return btn("cancel_note", "Отменить") + btn("transcript", "Читать расшифровку", "grow");
  if (PAIR.stage === "text") return PAIR.lines.length ? btn("copy", PAIR.copied ? "Скопировано" : "Копировать", "pri grow") + textNote(btn) : "";
  if (PAIR.stage === "ready") return btn("copy", PAIR.copied ? "Скопировано" : "Копировать") + btn("save", "Сохранить конспект", "pri grow");
  if (!pairLive()) return btn("start", "Записать пару", "pri grow", "rec") + question();
  if (PAIR.silent && !PAIR.paused) return btn("pause", "Поставить на паузу", "pri grow") + btn("silence_ok", "Всё в порядке");
  return btn("about", "О чём речь?", "pri grow") + question();
}

// ======================================================================= раздел «Пара»
let copiedT, seenDoc = null;
function setPair(p) {
  Object.assign(PAIR, p);
  if (p.edited) editSaved(p.edited);
  if (p.stage && edit && !editing(edit.id)) leaveEdit();       // экран сменила программа
  if (p.copied) { clearTimeout(copiedT); copiedT = setTimeout(() => { PAIR.copied = false; drawListen(); }, 2000); }
  drawState();
  if (p.saved || p.error) $("pair").scrollTop = $("pair").scrollHeight;      // итог сохранения — под конспектом, он может быть длинным
}
function drawPair() {
  const box = $("pair"), body = { before: pairBefore, all: pairAll, live: pairNow, writing: pairWriting, ready: pairReady, text: pairText }[PAIR.stage];
  const same = box._stage === PAIR.stage, top = same ? box.scrollTop : 0;
  // новый абзац расшифровки: кто сам пролистал до последнего — видит и новый, остальные остаются на своём месте (вверху — «Завершить»)
  const follow = same && pairLive() && box.scrollHeight > box.clientHeight && top + box.clientHeight >= box.scrollHeight - 24;
  box._stage = PAIR.stage;
  const tab = document.querySelector("#sect [data-sect=pair]");
  if (pairInside()) tab.dataset.tip = tr("К прошлым парам"); else delete tab.dataset.tip;
  const field = edit && edit.el.contains(document.activeElement) && document.activeElement;
  put(box, body());
  if (edit) placeEdit(box, field);
  if (PAIR.stage === "ready" && PAIR.badge && PAIR.doc !== seenDoc && st.tab === "listen" && !st.compact) { seenDoc = PAIR.doc; if (seenDoc.id) api("listen_ui", "seen", seenDoc.id); }
  box.scrollTop = follow ? box.scrollHeight : top;
  const time = $("pTime"), wave = $("pWave");
  if (time) time.textContent = clock(PAIR.secs);
  if (wave) drawWave(wave, PAIR.levels, "--ok");
}
const change = (label, value, act, big, btn = "Изменить") => `<div class="pkv"><div class="g"><small>${label}</small><div class="notr ${big ? "" : "v"}">${big ? `<b>${esc(value)}</b>` : esc(value)}</div></div><button class="btn" data-do="${act}">${btn}</button></div>`;
const md = text => `<div class="a">${renderMd(text).html}</div>`;
const lineHtml = (l, now) => `<div class="pline"><time>${clock(l.t)}</time><div class="a g ${now ? "now" : ""}">${esc(l.text)}</div></div>`;

// на парах от часа время длиннее — колонка шире
const linesHtml = (cls, line) => `<section class="list ${cls} ${PAIR.lines.at(-1).t >= 3600 ? "long" : ""}"><h2>Расшифровка</h2>${PAIR.lines.map(line).join("")}</section>`;

const subjectName = () => (PAIR.subject ? `<span class="notr">${esc(PAIR.subject)}</span>` : "<span>Выбрать предмет</span>") + ic("down");
function pickSubject(b, current = PAIR.subject, onPick = v => api("listen_ui", "subject", v)) {
  const items = PAIR.subjects.map(s => `<button class="it" data-v="${esc(s)}" aria-selected="${s === current}"><span class="t notr">${esc(s)}</span>${s === current ? ic("check", "s") : ""}</button>`).join("");
  if (!openMenu(b, items + '<div class="find"><input type="text" autocomplete="off" spellcheck="false" maxlength="80" aria-label="Новый предмет" placeholder="Новый предмет"></div>')) return;
  menuEl.style.minWidth = Math.max(220, b.offsetWidth) + "px";
  placeMenu(b);
  menuEl._pick = onPick;
  const f = menuEl.querySelector(".find input");
  f.onkeydown = e => { if (e.key === "Enter" && f.value.trim()) { const v = f.value; closeMenu(); onPick(v); } };
  if (!items) f.focus({ preventScroll: true });
}

// как идут дела с конспектом пары; "" — его никто не делает
const noteState = id => PAIR.job === id ? (PAIR.offline ? tr("Жду интернет") : tr("Делаю конспект, {n} %", { n: Math.round(PAIR.progress * 100) })) :
  PAIR.queue.includes(id) ? tr("Конспект в очереди") : "";
function pastRow(p, more) {
  const day = new Date(p.date + "T00:00").toLocaleDateString(document.documentElement.lang, { day: "numeric", month: "long" });
  const making = noteState(p.id), text = p.wait && tr("Расшифровываю: {done} из {all} мин", { done: p.wait[0], all: p.wait[1] }), waits = text && PAIR.job !== p.id;
  const act = p.note || making && !waits ? "note" : p.text ? "transcript" : "", say = (cls, t) => `<span class="done notr ${cls}">${esc(t)}</span>`;
  return `<div class="past" ${act ? `data-do="${act}" data-v="${esc(p.id)}" role="button" tabindex="0"` : ""}><div class="g"><b class="notr">${esc(p.title)}</b><small class="notr">${esc(day)}, ${hours(p.secs)}</small>` +
    `${waits && !making ? `<small class="notr">${esc(text)}</small>` : ""}${PAIR.fails[p.id] ? `<small class="fail notr">${esc(PAIR.fails[p.id])}</small>` : ""}</div>` +
    (making ? say("wait", waits ? text : making) : p.saved ? '<span class="done">Сохранено</span>' : p.note ? '<span class="done new">Конспект готов</span>' :
      `<button class="btn" data-do="note" data-v="${esc(p.id)}">Сделать конспект</button>`) + (more ? `<button class="btn icon" data-more="${esc(p.id)}" aria-label="Ещё">${ic("more")}</button>` : "") + "</div>";
}

// ======================================================================= «Все пары»
let allSubject = "";            // "" — все предметы
function pairAll() {
  if (allSubject && !PAIR.past.some(p => p.subject === allSubject)) allSubject = "";       // последнюю пару предмета удалили
  const months = new Map();
  for (const p of PAIR.past) if (!allSubject || p.subject === allSubject) { const m = p.date.slice(0, 7); months.set(m, [...(months.get(m) || []), p]); }
  const name = m => { const s = new Date(m + "-01T00:00").toLocaleDateString(document.documentElement.lang, { month: "long", year: "numeric" }); return s[0].toUpperCase() + s.slice(1); };
  return `<div class="prow"><div class="g"><h1>Все пары</h1></div><button class="btn" data-do="back">${ic("back")}<span>Назад</span></button></div>` +
    `<div><button class="btn" id="pFilter" aria-label="Предмет">${allSubject ? `<span class="notr">${esc(allSubject)}</span>` : "<span>Все предметы</span>"}${ic("down")}</button></div>` +
    ([...months].map(([m, rows]) => `<section class="list"><h2 class="notr">${esc(name(m))}</h2>${rows.map(p => pastRow(p, true)).join("")}</section>`).join("") ||
      '<section class="list"><div class="past"><small class="g">Здесь появятся записанные пары</small></div></section>');
}
function pickFilter(b) {
  const names = [...new Set(PAIR.past.map(p => p.subject).filter(Boolean))].sort((a, c) => a.localeCompare(c));
  pickList(b, [["", tr("Все предметы")], ...names.map(n => [n, n])], allSubject, v => { allSubject = v; $("pair").scrollTop = 0; drawPair(); });
}
function pairMenu(b) {
  const p = PAIR.past.find(x => x.id === b.dataset.more), it = (v, icon, t) => `<button class="it" data-v="${v}">${ic(icon, "s")}<span class="t">${t}</span></button>`;
  if (!p || !openMenu(b, (p.text ? it("transcript", "file", "Расшифровка") : "") + it("subject", "pencil", "Изменить предмет") + it("delete", "trash", "Удалить"))) return;
  menuEl._pick = v => v === "transcript" ? api("listen_ui", v, p.id) :
    v === "subject" ? pickSubject(b, p.subject, s => api("listen_ui", "lecture_subject", [p.id, s])) :
    ask("Пропадут запись, расшифровка и конспект этой пары. Файлы .md, которые ты сохранил, останутся.", () => api("listen_ui", "delete", p.id), "Удалить", { title: tr("Удалить пару «{name}»?", { name: p.title }), no: "Не удалять" });
}

function pairBefore() {
  const L = st.listen, heard = PAIR.levels.length > 0;
  const sound = L.error ? L.error : L.paused ? "Приостановлено" : heard ? "Слышу звук компьютера" : "Слушаю звук компьютера";
  const past = PAIR.past.slice(0, 3).map(p => pastRow(p)).join("");
  return `<section class="pbox head"><div class="prow"><span class="dot"></span><span id="pTime" class="off"></span>` +
    `<button class="btn" id="pSubj" aria-label="Предмет">${subjectName()}</button></div>` +
    `<div class="pok ${L.error || L.paused ? "warn" : ""}">${L.error || L.paused ? "" : ic("check", "s")}<small>${esc(sound)}</small>${heard && !L.paused && !L.error ? '<canvas class="wave" id="pWave"></canvas>' : ""}` +
    `${L.error ? "" : `<button class="btn quiet" id="pSound">${L.paused ? "Продолжить" : "Пауза"}</button>`}</div></section>` +
    `<section class="list"><h2>Прошлые пары</h2>${past || '<div class="past"><small class="g">Здесь появятся записанные пары</small></div>'}</section>` +
    (PAIR.past.length ? '<div><button class="btn" data-do="all">Все пары</button></div>' : "");
}

function aboutHtml() {
  const span = PAIR.aboutSpan;
  if (!PAIR.about.length && !PAIR.aboutNote) return "";
  return `<section class="pbox pabout"><small>${PAIR.aboutFull ? "О чём речь, последние 3 минуты" : "О чём речь"}</small>` +
    (span ? `<small class="notr">${esc(tr("за {from}–{to}", { from: clock(span[0]), to: clock(span[1]) }))}</small>` : "") +
    PAIR.about.map(md).join("") + (PAIR.aboutNote ? `<small class="notr" role="status">${esc(PAIR.aboutNote)}</small>` : "") + "</section>";
}

function pairNow() {
  const quiet = PAIR.silent && !PAIR.paused, last = PAIR.lines.length - 1;
  const state = PAIR.paused ? '<div class="pok"><small>Запись на паузе</small></div>' + (PAIR.note ? `<small class="notr">${esc(PAIR.note)}</small>` : "") : quiet ? '<div class="pok warn"><small>Запись идёт, но в ней тишина</small></div>' :
    `<div class="pok">${ic("check", "s")}<small>${PAIR.done ? esc(tr("Сохранено на компьютере, расшифровано до {time}", { time: clock(PAIR.done) })) : "Сохранено на компьютере"}</small></div>`;
  const head = `<section class="pbox head"><div class="prow"><span class="dot ${pairDot()}"></span><span id="pTime"></span><button class="psub" id="pSubj" aria-label="Предмет">${subjectName()}</button>` +
    `<button class="btn" data-do="${PAIR.paused ? "resume" : "pause"}">${PAIR.paused ? "Продолжить" : "Пауза"}</button><button class="btn" data-do="finish">Завершить</button></div>${state}</section>`;
  if (quiet) return head + `<section class="pbox pwarn" role="alert"><div class="msg">${ic("warn")}<div><h1>${esc(tr(plural(PAIR.silent, "Не слышу звука уже {n} минуту", "Не слышу звука уже {n} минуты", "Не слышу звука уже {n} минут"), { n: PAIR.silent }))}</h1>` +
    `<p>Проверь, не выключен ли звук пары. Если сейчас перерыв, поставь запись на паузу.</p></div></div>${change("Откуда слушаю", PAIR.device, "device", true)}</section>` + aboutHtml() +
    (last >= 0 ? `<section class="list"><h2>Последнее, что слышал</h2>${lineHtml(PAIR.lines[last])}</section>` : "");
  return head + aboutHtml() +
    (last >= 0 ? linesHtml("", (l, i) => lineHtml(l, i === last)) : "");
}

const pairTitle = title => `<div class="g"><h1>${title}</h1><small class="notr">${esc([PAIR.subject, clock(PAIR.secs)].filter(Boolean).join(", "))}</small></div>`;

function pairWriting() {
  const step = (icon, title, note) => `<div class="s">${icon}<div><b>${title}</b><small>${note}</small></div></div>`, ok = `<i>${ic("check")}</i>`;
  const mine = PAIR.doc && PAIR.job === PAIR.doc.id, pc = mine ? Math.round(PAIR.progress * 100) : 0;
  const now = mine && !PAIR.offline ? PAIR.now && tr("Сейчас: {part}", { part: PAIR.now.toLowerCase() }) : noteState(PAIR.doc && PAIR.doc.id);
  return pairTitle("Делаю конспект") + `<section class="pbox psteps">` + step(ok, "Запись сохранена", "На твоём компьютере") + step(ok, "Расшифровка готова", "Её уже можно читать") +
    step('<i class="now"></i>', "Пишу конспект", now ? `<span class="notr">${esc(now)}</span>` : "") +
    `<div class="pbar" role="progressbar" aria-label="Конспект" aria-valuenow="${pc}" aria-valuemin="0" aria-valuemax="100"><div style="width:${pc}%"></div></div></section>` +
    `<p>Можешь перейти в другую вкладку. Когда закончу, у «Пара» появится цифра.</p>` + change("Что будет в конспекте", PAIR.parts, "parts");
}

function pairText() {
  const fail = PAIR.fails[(PAIR.doc || {}).id];
  return `<div class="prow">${pairTitle(`<span class="notr">${esc((PAIR.doc || {}).title || "")}</span>`)}</div>` + (fail ? `<small class="fail notr">${esc(fail)}</small>` : "") +
    (PAIR.lines.length ? linesHtml("ptext", textLine) : "<p>В записи не нашлось речи.</p>");
}
// «Сделать конспект заново» — только если он уже был; делается или ждёт очереди — вместо кнопки, как идут дела
function textNote(btn) {
  const id = (PAIR.doc || {}).id, making = noteState(id);
  if (making) return `<span class="making notr" role="status">${esc(making)}</span>`;
  return PAIR.past.some(p => p.id === id && p.note) ? btn("text_note", "Сделать конспект заново") : "";
}

// ======================================================================= исправление абзаца расшифровки
// Поле живёт отдельно от HTML экрана: экран перерисовывается целиком, а поле с набранным, курсором и фокусом встаёт на своё место.
// Закрывается оно, только когда программа ответила, что сохранила (edited); не сохранилось — остаётся с набранным текстом.
let edit = null;                // {lecture, id, was, el, ta, busy: ждём ответа, then: что сделать, когда сохранится}
let draftT, openT;
const editing = id => !!edit && PAIR.stage === "text" && edit.lecture === (PAIR.doc || {}).id && edit.id === id;
const lineEl = id => document.querySelector(`#pair [data-line="${id}"]`);
const textLine = l => `<div class="pline" data-line="${l.id}"><time>${clock(l.t)}</time>` + (editing(l.id) ? "<div data-slot></div>" :
  `<div class="g"><div class="a pfix" role="button" tabindex="0">${esc(l.text)}</div>${l.fixed ? '<span class="tag">исправлено</span>' : ""}</div>`) + "</div>";

function placeEdit(box, field) {
  const slot = box.querySelector("[data-slot]"), ta = edit.ta;
  if (!slot) return;
  const at = [ta.selectionStart, ta.selectionEnd, ta.selectionDirection];
  slot.replaceWith(edit.el);
  ta.setSelectionRange(...at);
  if (field) field.focus({ preventScroll: true });
}
function openEdit(id, at) {
  if (editing(id)) return;
  const y = lineEl(id).getBoundingClientRect().top;
  leaveEdit(() => {
    const l = PAIR.lines.find(x => x.id === id);
    if (!l || PAIR.stage !== "text") return;
    const el = document.createElement("div"), lecture = PAIR.doc.id;
    el.className = "g pedit";
    el.innerHTML = '<textarea class="scroll" rows="6" autocomplete="off" spellcheck="false" aria-label="Текст абзаца"></textarea><div class="btns">' +
      '<button class="btn pri" data-edit="save">Сохранить</button><button class="btn" data-edit="cancel">Отменить</button>' +
      (l.fixed ? '<button class="btn" data-edit="restore">Вернуть, как было</button>' : "") + "</div>";
    const ta = el.firstElementChild;
    ta.value = l.text;
    edit = { lecture, id, was: ta.value, el, ta, busy: false, then: null };
    // черновик знает и программа: из неё могут выйти мимо окна
    ta.oninput = () => { clearTimeout(draftT); draftT = setTimeout(() => api("listen_ui", "draft", [lecture, id, ta.value]), 300); };
    el.onkeydown = e => {
      const save = e.key === "Enter" && e.ctrlKey;
      if (!save && e.key !== "Escape") return;
      e.preventDefault(); e.stopPropagation();
      save ? leaveEdit() : cancelEdit();
    };
    el.onclick = e => { const b = e.target.closest("[data-edit]"); if (b) ({ save: () => leaveEdit(), cancel: cancelEdit, restore: () => sendEdit("restore_text") })[b.dataset.edit](); };
    drawListen();
    $("pair").scrollTop += lineEl(id).getBoundingClientRect().top - y;       // прежнее поле закрылось — абзац остаётся под мышкой
    ta.focus({ preventScroll: true });
    ta.setSelectionRange(at ?? ta.value.length, at ?? ta.value.length);
    el.scrollIntoView({ block: "nearest" });
  });
}
function sendEdit(action, then) {
  if (edit.busy) return;
  clearTimeout(draftT);
  Object.assign(edit, { busy: true, then });
  edit.ta.readOnly = true;                       // набранное после отправки пропало бы
  api("listen_ui", action, [edit.lecture, edit.id, ...(action === "fix_text" ? [edit.ta.value] : [])]);
}
function editSaved(p) {
  if (!edit || !edit.busy || edit.id !== p.id) return;
  const then = edit.then;
  Object.assign(edit, { busy: false, then: null });
  edit.ta.readOnly = false;
  if (p.ok) closeEdit(then);
}
function closeEdit(then) {
  const id = edit.id, here = editing(id) && edit.el.contains(document.activeElement);
  clearTimeout(draftT);
  edit = null;
  drawListen();
  if (then) then();
  else if (here && lineEl(id)) lineEl(id).querySelector(".pfix").focus({ preventScroll: true });
}
function cancelEdit() { if (edit.busy) return; api("listen_ui", "draft", null); closeEdit(); }
// сохранить открытый абзац и только потом — then; не сохранился — then не будет
function leaveEdit(then) {
  if (!edit) { if (then) then(); }
  else if (edit.busy) edit.then = then || edit.then;
  else if (edit.ta.value.trim() === edit.was.trim()) { api("listen_ui", "draft", null); closeEdit(then); }
  else sendEdit("fix_text", then);
}
$("pair").addEventListener("click", e => {
  const a = e.target.closest(".pfix");
  if (!a) return;
  clearTimeout(openT);
  const id = +a.closest("[data-line]").dataset.line, picked = () => !getSelection().isCollapsed;
  if (!e.detail) return openEdit(id);            // с клавиатуры
  if (e.detail > 1 || picked()) return;          // выделяют текст: мышкой или двойным щелчком
  const r = document.caretRangeFromPoint(e.clientX, e.clientY), at = r && a.contains(r.startContainer) ? r.startOffset : null;
  openT = setTimeout(() => { if (lineEl(id) && !picked()) openEdit(id, at); }, 250);
});

function pairReady() {
  const d = PAIR.doc || { title: "", sections: [] }, mark = `<span class="tag warn">${esc(tr("проверь"))}</span>`;
  const where = PAIR.error ? `<section class="pbox pwarn" role="alert"><div class="msg">${ic("warn")}<div><h1>Конспект не сохранён</h1><p class="notr">${esc(PAIR.error)}</p><p>Конспект остался здесь, выбери другую папку.</p></div></div>` +
      change("Куда сохранить", PAIR.path, "folder", false, "Выбрать папку") + "</section>" :
    PAIR.saved ? `<div class="pkv" role="status"><div class="g"><div class="pok">${ic("check", "s")}<small>Сохранено</small></div><div class="notr v">${esc(PAIR.path)}</div></div><button class="btn" data-do="reveal">Показать в папке</button></div>` :
    change("Куда сохранить", PAIR.path, "folder");
  const making = noteState(d.id), fail = PAIR.fails[d.id];
  const again = making ? `<div class="pkv" role="status"><div class="g"><small class="notr">${esc(making)}</small></div><button class="btn" data-do="cancel_note">Отменить</button></div>` :
    d.id ? `${fail ? `<small class="fail notr">${esc(fail)}</small>` : ""}<div><button class="btn" data-do="again">Сделать заново</button></div>` : "";
  return `<div class="prow">${pairTitle("Конспект готов")}<button class="btn" data-do="transcript">Расшифровка</button></div><section class="pbox pdoc"><b class="notr">${esc(d.title)}</b>` +
    d.sections.map(s => `<div><h2 class="notr">${esc(s.title)}</h2>${md(s.md).replaceAll(CHECK, mark)}</div>`).join("") +
    `</section>` + where + again;
}

$("viewListen").parentElement.addEventListener("click", e => {
  const b = e.target.closest("[data-do], [data-listen], [data-more], #pSubj, #pSound, #pFilter");
  if (!b) return;
  if ("listen" in b.dataset) api("listen");
  else if (b.id === "pSound") api("listen_toggle");
  else if (b.id === "pSubj") pickSubject(b);
  else if (b.id === "pFilter") pickFilter(b);
  else if (b.dataset.more) pairMenu(b);
  else if (b.dataset.do === "device") api("open_settings", "speech");      // «Откуда брать звук» уже есть в настройках
  else if (b.dataset.do === "parts") api("open_settings", "notes");
  else leaveEdit(() => api("listen_ui", b.dataset.do, b.dataset.v ?? null));
});

$("pair").addEventListener("keydown", e => { if (e.target.matches(".past, .pfix") && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); e.target.click(); } });

// ======================================================================= вопросы посреди записи
function askContinue(p) {
  setTab("listen"); setSect("pair");
  ask(p.text, () => api("listen_ui", "finish"), "Завершить пару", { title: "Запись приостановлена", no: "Продолжить", onNo: () => api("listen_ui", "resume") });
}
// первая пара, а модель распознавания не скачана: запись уже идёт и ответа не ждёт
function askModel(p) {
  ask(p.text, () => api("listen_ui", "model"), "Скачать", { title: "Скачать модель про запас?", no: "Не надо" });
}
// restart — программа не просто закрывается, а перезапустится (мастер, настройки)
function askQuitPair(restart) {
  const n = Math.floor(PAIR.secs / 60);
  const text = tr(plural(n, "Записана {n} минута.", "Записано {n} минуты.", "Записано {n} минут."), { n });
  ask(text + " " + tr("Запись сохранится. Расшифровка и конспект продолжатся, когда откроешь программу снова."), () => api("listen_ui", "quit", restart ?? null), "Завершить и выйти",
      { title: "Завершить пару и выйти?", no: "Писать дальше" });
}
