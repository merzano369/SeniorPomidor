// Senior Pomidor — знакомство при первом запуске: три шага.
"use strict";
const st = { step: 1, key: "", hidden: false, keys: { listen: "F7", talk: "F8", region: "F10", toggle: "F9" } };
const COPY = {
  1: ["Два режима, одно окно", "Переключай их вверху окна. В каждом только нужные кнопки."],
  2: ["Попробуй главные клавиши", "Нажми клавишу и посмотри, что она делает."],
  3: ["Спрячь окно и верни его", "Одна клавиша делает и то, и другое. Попробуй дважды."],
};
const SAY = {
  listen: "Нажми в начале вопроса и ещё раз в конце. Помощник ответит на то, что услышал.",
  talk: "Говоришь вопрос голосом вместо того, чтобы печатать.",
  region: "Обводишь часть экрана и спрашиваешь о ней.",
};
const cap = (k, on) => `<button class="cap notr" data-k="${k}" aria-pressed="${on}">${esc(st.keys[k])}</button>`;
function draw() {
  const s = st.step;
  $("num").textContent = tr("Шаг {n} из {total}", { n: s, total: 3 });
  [$("title").textContent, $("text").textContent] = COPY[s];
  $("stage").innerHTML = s === 1
    ? '<div class="two"><div><h2>Спросить</h2><p>Пишешь вопрос или говоришь «Клод, …». Помощник видит экран и отвечает, как в обычном чате.</p><p>Можно обвести часть экрана или приложить файл.</p></div><div><h2>Слушать</h2><p>Помощник слушает звук компьютера: лекцию, видео или созвон.</p><p>Отметь начало и конец вопроса, и он ответит коротко и простыми словами.</p></div></div>'
    : s === 2 ? `<div class="keys"><div class="row">${["listen", "talk", "region"].map(k => cap(k, st.key === k)).join("")}</div><div id="say" aria-live="polite">${SAY[st.key] || "Начни с любой."}</div></div>`
    : `<div class="hide"><div class="pc ${st.hidden ? "off" : ""}" aria-hidden="true"><i style="top:24px;width:110px"></i><i style="top:46px;width:84px"></i><b></b></div><div class="r">${cap("toggle", false)}<div aria-live="polite">${st.hidden ? "Спрятано. Нажми ещё раз, чтобы вернуть." : "Нажми, чтобы спрятать окно."}</div></div></div>`;
  $("back").hidden = s === 1;
  $("next").textContent = s === 3 ? "Начать" : "Дальше";
  $("backKey").textContent = st.keys.toggle;
}
function press(k) {
  if (st.step === 2 && SAY[k]) st.key = k;
  else if (st.step === 3 && k === "toggle") { st.hidden = !st.hidden; document.querySelector(".pc").classList.toggle("off", st.hidden); setTimeout(draw, 190); return; }
  draw();
}
$("stage").addEventListener("click", e => { const b = e.target.closest("[data-k]"); if (b) press(b.dataset.k); });
$("skip").onclick = () => api("close");
$("back").onclick = () => { st.step--; draw(); };
$("next").onclick = () => { if (st.step === 3) api("close"); else { st.step++; draw(); } };
startPage({
  init(p) { setI18n(p.i18n); applyTheme(p.theme); applyView(p); st.keys = p.keys; draw(); trTree(document.body); },
  key(p) { press(p.action); },
});
draw();
