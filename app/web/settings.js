// Senior Pomidor — окно настроек: рисует элементы, которые прислала программа (app/ui/ui_settings.py).
"use strict";
const st = { tab: "", opened: new Set() };
const starts = { friendly: "Смотри, всё просто. ", neutral: "", formal: "Пояснение. " };
const bodies = {
  short: "Стек выдаёт последний добавленный элемент первым.",
  normal: "Стек выдаёт последний добавленный элемент первым. Представь стопку тарелок: берёшь ту, которую положили последней.",
  long: "Стек выдаёт последний добавленный элемент первым. Представь стопку тарелок: берёшь ту, которую положили последней. Есть два главных действия: Push кладёт элемент сверху, Pop забирает верхний. Так работает отмена действия в редакторе.",
};
const CONFIRM = { model_delete: ["Удалить скачанную модель? Её можно будет скачать снова.", "Удалить"], mat_clear: ["Убрать все материалы?", "Убрать"],
                  svc_forget: ["Убрать ключ? Сервис перестанет работать, пока не введёшь новый.", "Убрать"], clear_history: ["Удалить все чаты? Это нельзя отменить.", "Удалить"] };

const fmtNum = v => { const n = Number(v); return (Math.abs(n) >= 10000 ? n.toLocaleString("ru") : String(+n.toFixed(3))).replace(".", ","); };
const label = i => `<span class="l"><span>${esc(i.label)}</span>${i.hint ? `<small>${esc(i.hint)}</small>` : ""}</span>`;
const button = ([act, text, kind, arg]) => `<button class="btn ${kind === "off" ? "" : kind || ""}" data-act="${esc(act)}" ${arg !== undefined ? `data-arg="${esc(arg)}"` : ""} ${kind === "off" ? "disabled" : ""}>${esc(text)}</button>`;
const range = i => `<input type="range" data-key="${i.key}" data-fmt="${esc(tr(i.fmt))}" ${i.live ? `data-live="${i.live}"` : ""} aria-label="${esc(i.label)}" min="${i.min}" max="${i.max}" step="${i.step}" value="${i.value}" style="--p:${(i.value - i.min) / (i.max - i.min) * 100}%">`;
const out = i => `<output>${esc(tr(i.fmt).replace("{}", fmtNum(i.value)))}</output>`;

const foldLink = (id, labels) => { const on = st.opened.has(id); return `<button class="link" data-act="more" data-arg="${id}" aria-expanded="${on}">${esc(labels[on ? 1 : 0])}</button>`; };

const R = {
  h: i => `<div class="h"><div><h2>${esc(i.text)}</h2>${i.note ? `<span class="small">${esc(i.note)}</span>` : ""}</div>${i.fold ? foldLink(i.fold, i.labels) : ""}</div>`,
  p: i => `<p class="p">${esc(i.text)}</p>`,
  note: i => i.text ? `<div class="note ${i.cls || ""}" role="status">${esc(i.text)}</div>` : "",
  pre: i => `<pre class="pre notr">${esc(i.text)}</pre>`,
  btns: i => `<div class="btns">${i.items.map(button).join("")}</div>`,
  seg: i => `<div class="r">${label(i)}<div class="seg">${i.opts.map(([v, t]) => `<button data-key="${i.key}" data-v="${esc(v)}" aria-pressed="${v === i.value}">${esc(t)}</button>`).join("")}</div></div>`,
  select: i => `<div class="r">${label(i)}<button class="sel" data-sel="${i.key}" data-opts="${esc(JSON.stringify(i.opts))}" data-v="${esc(i.value)}" aria-label="${esc(i.label)}"><span>${esc((i.opts.find(o => o[0] === i.value) || ["", i.value])[1])}</span>${ic("down", "s")}</button></div>`,
  toggle: i => `<div class="r">${label(i)}<button class="sw" role="switch" data-sw="${i.key}" ${i.arg ? `data-arg="${esc(i.arg)}"` : ""} aria-checked="${!!i.value}" aria-label="${esc(i.label)}"></button></div>`,
  range: i => i.wide ? `<div class="wide"><div class="top"><span>${esc(i.label)}</span>${out(i)}</div>${range(i)}${i.hint ? `<span class="small">${esc(i.hint)}</span>` : ""}${i.preview ? `<div class="preview" data-size="1" style="font-size:${i.value}px">${esc(i.preview)}</div>` : ""}</div>`
                     : `<div class="r">${label(i)}<div class="rng">${range(i)}${out(i)}</div></div>`,
  text: i => `<div class="r">${label(i)}<div class="txt"><input type="${i.secret ? "password" : "text"}" data-key="${i.key}" ${i.btn ? 'data-btn="1"' : ""} value="${esc(i.value)}" placeholder="${esc(i.placeholder || "")}" aria-label="${esc(i.label)}" autocomplete="off" spellcheck="false">` +
    (i.btn ? `<button class="btn" data-save="${i.key}">${esc(i.btn)}</button>` : "") + (i.list && i.list.length > 1 ? `<button class="ib" data-list="${i.key}" data-opts="${esc(JSON.stringify(i.list))}" aria-label="Выбрать из списка">${ic("down")}</button>` : "") + `</div></div>`,
  area: i => `<div class="col"><span>${esc(i.label)}</span><textarea class="scroll ${i.mono ? "mono" : ""}" data-key="${i.key}" ${i.save ? 'data-btn="1"' : ""} rows="${i.rows || 3}" placeholder="${esc(i.placeholder || "")}" aria-label="${esc(i.label)}" spellcheck="false">${esc(i.value)}</textarea>${i.save ? `<div class="btns"><button class="btn" data-save="${i.key}">Сохранить</button></div>` : ""}</div>`,
  sample: i => `<div class="sample"><small>Пример: что такое стек?</small><div>${esc(tr(starts[i.tone]) + (starts[i.tone] ? " " : "") + tr(bodies[i.len]))}</div></div>`,
  meter: i => `<div class="r"><span class="l notr">${esc(tr(i.label))}</span><div class="bar meter"><i data-m="${i.id}"></i></div></div>`,
  card: i => `<div class="card ${i.on ? "on" : ""}"><div class="in"><div class="w"><div class="n"><span class="notr">${esc(i.raw ? i.title : tr(i.title))}</span>${i.tag ? `<span class="tag">${esc(i.tag)}</span>` : ""}</div>${i.note ? `<div class="m">${esc(i.note)}</div>` : ""}</div>${i.btns.map(button).join("")}</div>` +
    (i.pct !== undefined ? `<div class="bar" role="progressbar" aria-valuenow="${i.pct}"><i style="width:${i.pct}%"></i></div>` : "") + (i.err ? `<div class="err">${esc(i.err)}</div>` : "") + `</div>`,
  // облачные сервисы: строка целиком — кнопка, которая разворачивает (.who::after), переключатель лежит поверх неё
  svcs: i => `<div class="svcs">${i.items.map(draw).join("")}</div>`,
  svc: i => `<div class="svc ${i.open ? "open" : ""}"><div class="top"><button class="who" data-act="svc" data-arg="${i.id}" aria-expanded="${i.open}"><i class="dot ${i.dot}"></i><span class="nm"><span class="notr">${esc(i.title)}</span><small class="${i.dot}">${esc(i.state)}</small></span></button>` +
    (i.on !== null ? `<button class="sw" role="switch" data-sw="_svc" data-arg="${i.id}" aria-checked="${i.on}" aria-label="${esc(i.label)}"></button>` : i.open ? "" : button(["svc_key", "Добавить ключ", "", i.id])) +
    `${ic(i.open ? "up" : "down")}</div>${i.open ? svcBody(i) : ""}</div>`,
  order: i => `<div class="order">${i.rows.map(([title, line]) => `<div><span>${esc(title)}</span><div class="line">${line.map(([name, now, why], n) =>
    `<div>${n ? ic("next", "s") : ""}<${why ? "s" : "span"} class="chip ${now ? "on" : ""}" ${now ? 'aria-current="true"' : ""} ${why ? `data-tip="${esc(why)}"` : ""}>${esc(name)}</${why ? "s" : "span"}></div>`).join("")}</div></div>`).join("")}</div>`,
  checks: i => `<div class="checks">${i.groups.map(([title, list]) => `<div role="group" aria-label="${esc(title)}"><span class="small">${esc(title)}</span>${list.map(([v, t, on]) =>
    `<button class="ck" role="checkbox" data-sw="${i.key}" data-arg="${esc(v)}" aria-checked="${on}"><i>${ic("check", "s")}</i><span class="notr">${esc(t)}</span></button>`).join("")}</div>`).join("")}</div>`,
  results: i => `<div class="results">${i.rows.map(([name, secs, text, best]) => `<div class="res"><div class="top"><span class="nm">${esc(name)}</span>${best ? `<span class="tag">Быстрее всех</span>` : ""}<span class="t">${esc(secs)}</span></div>${text ? `<div class="quote notr">${esc(text)}</div>` : ""}</div>`).join("")}</div>`,
  key: i => `<div class="keyr"><span class="l">${esc(i.label)}</span>${i.changed && !i.wait ? button(["key_reset", "Как было", "quiet", i.key]) : ""}<kbd class="${i.wait ? "wait" : ""}">${i.wait ? "Нажми клавишу…" : esc(i.value)}</kbd>${button(["key_change", "Изменить", "", i.key])}</div>`,
  fold: i => { const on = st.opened.has(i.id); return on || i.labels ? `<div class="fold">${on ? i.items.map(draw).join("") : ""}${i.labels ? foldLink(i.id, i.labels) : ""}</div>` : ""; },       // без labels ссылка — в заголовке
  more: i => { const on = st.opened.has(i.id); return `<div class="more"><button class="link" data-act="more" data-arg="${i.id}" aria-expanded="${on}"><span>${esc(i.label)}</span>${ic(on ? "up" : "down")}</button>${on ? `<div class="body">${i.items.map(draw).join("")}</div>` : ""}</div>`; },
};
const draw = i => R[i.t](i);
const svcBody = i => `<div class="more-in">${i.facts.map(([k, v]) => `<div class="fact"><span>${esc(k)}</span><span>${esc(v)}</span></div>`).join("")}` +
  (i.warn ? `<div class="note warn">${esc(i.warn)}</div>` : "") + i.items.map(draw).join("") + (i.form ? keyForm(i) : "") +
  (i.btns.length ? `<div class="btns">${i.btns.map(button).join("")}</div>` : "") + (i.said ? draw({ t: "note", text: i.said[0], cls: i.said[1] }) : "") + `</div>`;
const keyForm = ({ id, form }) => `<div class="keyform">${button(["open", "Где взять ключ", "quiet", form.url])}` +
  form.fields.map(([name, label, saved]) => `<label><span class="small">${esc(label)}</span><input type="password" data-field="${name}" placeholder="${esc(saved)}" autocomplete="off" spellcheck="false"></label>`).join("") +
  (form.rights ? `<span class="small">${esc(form.rights)}</span>` : "") +
  `<div class="btns"><button class="btn pri" data-keys="${id}">Сохранить</button>${form.btns.map(button).join("")}</div></div>`;

const page = $("page");
let dragging = false, waiting = null;
function render(p) {
  if (dragging) { waiting = p; return; }          // ползунок тянут — перерисуем, когда отпустят
  const same = p.tab === st.tab, top = same ? page.scrollTop : 0, f = document.activeElement;
  const fk = same && f && page.contains(f) ? ["key", "sel", "sw", "act", "arg", "v", "field", "keys"].filter(k => f.dataset[k] !== undefined).map(k => `[data-${k}="${CSS.escape(f.dataset[k])}"]`).join("") : "";
  const typed = fk && f.matches("input[type=text], input[type=password], textarea") ? [f.value, f.selectionStart, f.selectionEnd] : null;
  const fields = same ? [...page.querySelectorAll("[data-field]")].map(e => [e.dataset.field, e.value]) : [];    // ключ ещё набирают, а страница обновилась
  st.tab = p.tab; st.opened = new Set(p.opened);
  if (same && menuEl.classList.contains("on")) closeMenu();
  $("title").textContent = p.title;
  document.querySelectorAll("#tabs button").forEach(b => b.setAttribute("aria-current", b.dataset.tab === p.tab ? "page" : "false"));
  page.innerHTML = p.items.map(draw).join("");
  page.scrollTop = top;
  for (const [name, v] of fields) { const e = page.querySelector(`[data-field="${name}"]`); if (e) e.value = v; }
  const n = fk && (page.querySelector(fk) || /"svc_|data-keys/.test(fk) && (page.querySelector(".svc.open [data-field]") || page.querySelector(".svc.open .who")));       // «Добавить ключ» → сразу в поле
  if (n) { n.focus({ preventScroll: true }); if (typed) { n.value = typed[0]; n.setSelectionRange(typed[1], typed[2]); } }
}

$("tabs").onclick = e => { const b = e.target.closest("button"); if (b) api("tab", b.dataset.tab); };
$("bX").onclick = () => api("close");
page.addEventListener("click", e => {
  const t = e.target.closest("button"); if (!t) return;
  const d = t.dataset;
  if (d.key) api("set", d.key, d.v);
  else if (d.sel) pickList(t, JSON.parse(d.opts), d.v, v => api("set", d.sel, v));
  else if (d.sw) { const on = t.getAttribute("aria-checked") !== "true"; t.setAttribute("aria-checked", on); api("set", d.sw, d.arg ? [d.arg, on] : on); }
  else if (d.list) pickList(t, JSON.parse(d.opts), null, v => api("set", d.list, v));
  else if (d.keys) api("set", "_keys", [d.keys, Object.fromEntries([...t.closest(".keyform").querySelectorAll("input")].map(i => [i.dataset.field, i.value]))]);
  else if (d.save) { const i = page.querySelector(`[data-key="${d.save}"]`), v = i.value; if (i.type === "password") i.value = ""; i.blur(); api("set", d.save, v); }
  else if (d.act) { const go = () => d.arg !== undefined ? api("act", d.act, d.arg) : api("act", d.act), c = CONFIRM[d.act]; c ? ask(c[0], go, c[1]) : go(); }
});
page.addEventListener("input", e => {
  const t = e.target;
  if (t.type !== "range") return;
  t.style.setProperty("--p", (t.value - t.min) / (t.max - t.min) * 100 + "%");
  const box = t.closest(".wide, .rng");
  box.querySelector("output").textContent = t.dataset.fmt.replace("{}", fmtNum(t.value));
  const pv = box.querySelector("[data-size]"); if (pv) pv.style.fontSize = t.value + "px";
  if (t.dataset.live === "alpha") document.documentElement.style.setProperty("--alpha", t.value / 100);
});
page.addEventListener("pointerdown", e => { if (e.target.type === "range") dragging = true; });
addEventListener("pointerup", () => { dragging = false; setTimeout(() => { if (waiting && !dragging) { const p = waiting; waiting = null; render(p); } }, 30); });
page.addEventListener("change", e => { const t = e.target; if (t.dataset.key && !t.dataset.btn) api("set", t.dataset.key, t.type === "range" ? +t.value : t.value); });
page.addEventListener("keydown", e => { if (e.key === "Enter" && e.target.matches("input")) { const form = e.target.closest(".keyform"), s = (form || e.target.parentElement).querySelector("[data-save], [data-keys]"); s ? s.click() : e.target.blur(); } });
document.addEventListener("keydown", e => {
  if (e.key !== "Escape") return;
  if ($("modal").classList.contains("on")) $("modal").classList.remove("on"); else if (menuEl.classList.contains("on")) closeMenu(); else api("close");
});

startPage({
  init(p) {
    setI18n(p.i18n); applyTheme(p.theme); applyView(p);
    $("tabs").innerHTML = p.tabs.map(([k, t]) => `<button data-tab="${k}">${esc(t)}</button>`).join("");
    trTree(document.body);
  },
  page: render, theme: applyTheme, view: applyView,
  meters(p) { for (const [k, v] of Object.entries(p)) { const m = page.querySelector(`[data-m="${k}"]`); if (m) m.style.width = v * 100 + "%"; } },
  toast(p) { toast(p.icon, p.text); },
  text(p) { ask(p.title + "\n\n" + p.text); document.querySelector("#modal .box").classList.add("big"); },
});
