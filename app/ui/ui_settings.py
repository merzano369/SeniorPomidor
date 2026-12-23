# -*- coding: utf-8 -*-
"""Окно настроек (движок Edge, страница app/web/settings.html, макет design/mockups/03-settings).

Содержимое вкладок описывается здесь списками элементов (page_…), страница только рисует их. Всё сохраняется сразу
(S.update → workspace/settings.json) и применяется на ходу. Методы окна вызываются в потоке логики; долгая работа —
в рабочих потоках, результат — через later()."""

import os
import threading
import time
import webbrowser

from ..ai import ai_models, providers
from .. import notes
from ..db import memory
from ..speech import stt
from ..speech.services import ORDER, router, usage
from ..speech.services.base import Refusal
from ..system import winsys
from ..speech.audio import list_input_devices, level_fraction, load_wav
from ..ai.claude import find_claude, claude_version, check_login, explain_error
from ..config import S, DEFAULTS, LOG_PATH, HERE, LAST_F7_WAV, RANGES, load_api_key, save_api_key
from ..system.hotkeys import (ACTIONS as HK_ACTIONS, ACTION_TITLES, MOVE_TITLE, ARROWS, current_binds, display as key_display,
                      make_spec, move_binds, move_display, parse_spec, problems as key_problems)
from ..ai.prompts import default_system_prompt, default_listen_prompt, ANALYZE_PROMPT
from ..system.setup_tools import autostart_enabled, set_autostart
from .ui_theme import THEME_NAMES
from .webwin import PageBridge, PageWindow, SETTINGS_TITLE
from .. import i18n
from ..languages import OPTIONS
from ..phrase import join, phrase
from ..textfmt import thousands

TABS = [("tone", "Тон ответа"), ("speech", "Распознавание речи"), ("models", "Модели ИИ"), ("look", "Вид"),
        ("keys", "Комбинации клавиш"), ("materials", "Материалы"),
        ("notes", "Конспект"), ("system", "Система")]

LANG_OPTS = [("auto", "Определять автоматически")] + OPTIONS
MIC_ENGINES = [("local", "На компьютере"), ("groq", "Groq (через интернет)")]
STT_ENGINES = [("cloud", "Облачные сервисы"), ("local", "Только на компьютере")]
REFUSED = {usage.LIMIT: "Ключ работает, но лимит {name} закончился: {err}", usage.MONEY: "Кредит {name} закончился: {err}",
           usage.KEY: "Ключ {name} не подходит: {err}", usage.NET: "{name} не отвечает: {err}",
           usage.BAD: "{name} не принял пробный звук: {err}"}
CMP_LECTURES = 10       # из скольких последних пар можно взять кусок для «Сравнить»
GROQ_MODELS = [("whisper-large-v3-turbo", "large-v3-turbo, быстрее"), ("whisper-large-v3", "large-v3, точнее")]
EFFORTS = [("low", "Мало, отвечать сразу"), ("medium", "Средне"), ("high", "Много, тщательнее"),
           ("", "По умолчанию")]
MAIN_CARDS = ("sub", "gemini", "groq", "ollama")      # как в макете; остальные — под «Показать все»
LIST_KEYS = {"wake_words", "listen_languages"}
PROMPTS = {"prompt_system": default_system_prompt, "prompt_listen": default_listen_prompt,
           "prompt_analyze": lambda: ANALYZE_PROMPT}


# ---------------------------------------------------------------- элементы страницы
def row(t, key, label, hint="", **kw):
    return {"t": t, "key": key, "label": label, "hint": hint, "value": kw.pop("value", S.get(key)), **kw}


def opts(pairs):
    return [[v, t] for v, t in pairs]


def seg(key, label, pairs, hint=""):
    return row("seg", key, label, hint, opts=opts(pairs))


def select(key, label, pairs, hint=""):
    return row("select", key, label, hint, opts=opts(pairs))


def toggle(key, label, hint="", **kw):
    return row("toggle", key, label, hint, **kw)


def slider(key, label, lo, hi, step, fmt="{}", hint="", **kw):
    return row("range", key, label, hint, min=lo, max=hi, step=step, fmt=fmt, **kw)


def text(key, label, hint="", **kw):
    v = S.get(key)
    return row("text", key, label, hint, value=kw.pop("value", ", ".join(v) if key in LIST_KEYS else v or ""), **kw)


def head(title, note=""):
    return {"t": "h", "text": title, "note": note}


def note(msg, id="", cls=""):
    return {"t": "note", "text": msg, "id": id, "cls": cls}


def btns(*items):
    """(действие, подпись[, вид])"""
    return {"t": "btns", "items": [list(i) for i in items]}


def more(id, title, *items):
    return {"t": "more", "id": id, "label": title, "items": list(items)}


class SettingsBridge(PageBridge):
    def set(self, key, value):
        self._post(self._window.set_value, str(key), value)

    def act(self, name, arg=None):
        self._post(self._window.act, str(name), arg)

    def tab(self, key):
        self._post(self._window.open_tab, str(key))

    def close(self):
        self._post(self._window.close)


class SettingsWindow(PageWindow):
    page, title, size = "settings.html", SETTINGS_TITLE, (960, 708)
    min_w, min_h = 720, 480
    bridge = SettingsBridge

    def __init__(self, app, tab=None):
        self.app = app
        self.cur = tab if tab in dict(TABS) else "tone"
        self.msg = {}            # id подписи → (текст, вид): результаты проверок, живут до закрытия окна
        self.opened = set()      # раскрытые «Дополнительно»
        self.downloading = {}    # модель → {"pct", "text"}
        self.capture = None      # ждём нажатия клавиши для этой настройки
        self.model_ids = []      # список моделей провайдера
        self.diag_text = ""
        self.cmp = {}
        self.cmp_on = None
        self.cmp_src = ("f7", "")   # что сравнивать: последний вопрос F7 или (пара, файл куска)
        self.cmp_chunks = []
        self.hw = None
        self.mics = None
        self._sent = None
        super().__init__(app)
        threading.Thread(target=self._load_info, daemon=True).start()
        threading.Thread(target=self._meters, daemon=True, name="settings-meters").start()

    # ------------------------------------------------------------ каркас
    def later(self, fn):
        self.app.ui_q.put(("call", lambda: None if self.closed else fn()))

    def on_ready(self):
        self.send("init", {"i18n": i18n.page_payload(),
                           "theme": self.app._theme_payload(), "alpha": float(S.alpha), "protect": bool(S.protect),
                           "tabs": opts(TABS)})
        self._sent = None
        self.later(self.refresh)
        self.mark_ready()

    def open_tab(self, key):
        self.cur = key
        self._stop_capture()
        self.refresh()
        if key == "system" and not self.diag_text:
            self._diag()

    def focus(self, tab=None):
        if tab in dict(TABS):
            self.open_tab(tab)
        h = self.hwnd
        if h:
            winsys.force_foreground(h)

    def close(self):
        self._stop_capture()
        self.closed = True
        threading.Thread(target=self.destroy, daemon=True).start()

    def refresh(self):
        """Собрать текущую вкладку и послать странице, если что-то поменялось."""
        items = getattr(self, "page_" + self.cur)()
        payload = {"tab": self.cur, "title": dict(TABS)[self.cur], "items": items, "opened": sorted(self.opened)}
        if payload != self._sent:
            self._sent = payload
            self.send("page", payload, key="page")

    def on_settings(self, changed):
        if "theme" in changed:
            self.send("theme", self.app._theme_payload(), key="theme")
        if "alpha" in changed or "protect" in changed:
            self.send("view", {"alpha": float(S.alpha), "protect": bool(S.protect)}, key="view")
        self.refresh()

    def say(self, id, msg, cls=""):
        self.msg[id] = (msg, cls)
        self.refresh()

    def said(self, id, default="", cls=""):
        t, c = self.msg.get(id, (default, cls))
        return note(t, id, c)

    def _load_info(self):
        self.mics = list_input_devices()
        self.hw = stt.hardware_info()
        self.later(self.refresh)
        stt.remote_sizes()
        self.later(self.refresh)

    def _meters(self):
        """Полоски громкости на вкладке «Распознавание речи»."""
        while not self.closed:
            time.sleep(0.1)
            if self.cur != "speech" or not self.ready:
                continue
            try:
                a = self.app
                sa = a.sysaudio
                lv = {"mic": level_fraction(a.listener.level) if a.listener else 0.0}
                for i, (_n, v) in enumerate(sa.device_levels() if sa else []):
                    lv[f"dev{i}"] = level_fraction(v)
                self.send("meters", lv, key="meters")
            except Exception:
                pass

    # ------------------------------------------------------------ изменение значений
    def set_value(self, key, value):
        """Поле на странице поменялось. Особые имена (с «_») — не настройки, а состояние программы."""
        fn = getattr(self, "_set" + key, None) if key.startswith("_") else None
        if fn is not None:
            fn(value)
        elif key.startswith("_key:"):
            self._save_service_key(key[5:], str(value).strip())
        elif key in PROMPTS:
            txt = str(value).strip()
            S.update(**{key: "" if txt == PROMPTS[key]().strip() else txt})
        elif key in LIST_KEYS:
            words = [w.strip().lower() for w in str(value).split(",") if w.strip()]
            S.update(**{key: words or list(DEFAULTS[key])})
        elif key == "mic_sensitivity":
            S.update(mic_threshold_mult=round(7.5 - float(value), 1))
        elif key == "provider_base_url":
            v = str(value).strip()
            S.update(provider_base_url="" if v == providers.BY_ID[S.provider].base_url else v)
        elif key == "provider_model":
            v = str(value).strip()
            S.update(provider_model="" if v == providers.BY_ID[S.provider].model else v)
        elif key == "alpha":
            S.update(alpha=float(value) / 100)
        elif key == "ghost_fade":
            S.update(ghost_fade=float(value) / 100)
        elif key in DEFAULTS:
            if isinstance(DEFAULTS[key], int) and not isinstance(DEFAULTS[key], bool):
                value = int(round(float(value)))
            elif isinstance(DEFAULTS[key], str):
                value = str(value).strip()
            S.update(**{key: value})
        self._sent = None       # значение могло не подойти — страница получает то, что на самом деле сохранено
        self.refresh()

    def _set_click_through(self, v):
        self.app.set_click_through(bool(v))

    def _set_autostart(self, v):
        try:
            set_autostart(bool(v))
            self.msg.pop("autostart", None)
        except Exception as e:
            self.say("autostart", phrase("Не получилось: {err}", err=e), "err")

    def _set_cmp(self, v):
        name, on = v
        (self.cmp_on.add if on else self.cmp_on.discard)(name)

    def act(self, name, arg=None):
        if name == "more":
            self.opened ^= {arg}
            self._sent = None
            self.refresh()
            return
        getattr(self, "do_" + name)(*([] if arg is None else [arg]))
        self.refresh()

    # ------------------------------------------------------------ 1. тон ответа
    def page_tone(self):
        k = key_display(S.hotkey_listen)
        own = any(S.get(key).strip() for key in ("prompt_system", "prompt_listen"))
        editors = []
        for key, title in (("prompt_system", "Инструкции для вопросов"),
                           ("prompt_listen", phrase("Инструкции для {key}", key=k)),
                           ("prompt_analyze", "Когда добавлены материалы")):
            editors += [row("area", key, title, value=(S.get(key) or "").strip() or PROMPTS[key](), rows=8, mono=True,
                            save=True)]
            if S.get(key).strip():
                editors.append(btns(("prompt_reset", "Вернуть как было", "", key)))
        return [
            seg("answer_length", "Длина", [("short", "Коротко"), ("normal", "Обычно"), ("long", "Подробно")]),
            seg("answer_tone", "Тон", [("friendly", "Дружеский"), ("neutral", "Нейтральный"), ("formal", "Официальный")]),
            select("answer_language", "Язык ответа", [("question", "Как в вопросе"), ("program", "Как язык программы")]
                   + OPTIONS),
            row("area", "answer_wishes", "Свои пожелания", rows=3,
                placeholder="Например: сначала главная мысль, потом пример"),
            {"t": "sample", "len": S.answer_length, "tone": S.answer_tone},
            more("tone", "Дополнительно",
                 select("listen_style", phrase("Подсказка по {key}", key=k), [("short", "Одна-две фразы"), ("detailed", "Подробнее")]),
                 toggle("student_style", "Решения «как в тетради»", "Дано, найти, решение, ответ"),
                 toggle("math_render", "Формулы как в учебнике", "Дроби, корни, степени"),
                 head("Свои инструкции для ИИ", "Сейчас работают свои" if own else "Сейчас стандартные"),
                 *editors)]

    def do_prompt_reset(self, key):
        S.update(**{key: ""})

    # ------------------------------------------------------------ 2. распознавание речи
    def page_speech(self):
        k, a = key_display(S.hotkey_listen), self.app
        rec = stt.recommend(self.hw) if self.hw else {}
        best = rec.get("listen") or stt.listen_model_name(stt.whisper_device())
        names = [best] + [n for n in stt.MODEL_NAMES if n != best]
        sa = a.sysaudio
        outs = sa.all_names if sa else []
        out_opts = [("", "Все устройства")] + [(n, n) for n in outs]
        if S.listen_device and S.listen_device not in outs:
            out_opts.append((S.listen_device, S.listen_device))
        mics = self.mics or []
        mic_opts = [("", "Как в Windows")] + [(n, n) for n in mics]
        if S.mic_device and S.mic_device not in mics:
            mic_opts.append((S.mic_device, S.mic_device))
        local = [(n, n) for n in stt.MODEL_NAMES]
        levels = sa.device_levels() if sa else []
        return [
            select("listen_source", "Что слушать", [("system", "Звук компьютера"), ("mic", "Микрофон")]),
            select("listen_language", "Язык речи", LANG_OPTS),
            seg("listen_stt_engine", "Чем распознавать", STT_ENGINES),
            *self._service_items(),
            head("Модель на этом компьютере", self._hw_text()),
            self._model_card(best, best),
            {"t": "fold", "id": "models", "labels": ["Показать все", "Скрыть остальные"],
             "items": [self._model_card(n, best) for n in names[1:]]},
            more("mic", "Голосовые команды и микрофон",
                 seg("mic_stt_engine", "Чем распознавать команды", MIC_ENGINES,
                     "С Groq каждая фраза с микрофона уходит в интернет, можно упереться в лимит запросов"),
                 select("whisper_model", "Модель для команд", local),
                 select("language", "Язык команд", [("program", "Как язык программы")] + LANG_OPTS,
                        "На нём же ждём команды: «стоп», «новая задача», «скопируй код»"),
                 select("mic_device", "Микрофон", mic_opts),
                 {"t": "meter", "id": "mic", "label": "Громкость сейчас"},
                 row("range", "mic_sensitivity", "Чувствительность", "Правее — слышит тише и дальше, но чаще "
                     "срабатывает от шума", value=round(7.5 - S.mic_threshold_mult, 1), min=1.5, max=6, step=0.1, fmt="{}"),
                 slider("end_silence", "Пауза в конце фразы", 0.4, 2, 0.1, "{} с"),
                 slider("mic_min_level", "Самый тихий голос", 0.002, 0.05, 0.001, "{}", "Меньше — чувствительнее"),
                 slider("max_utterance", "Самая длинная фраза", 10, 90, 5, "{} с"),
                 slider("followup_seconds", "Дополнять без слова «Клод»", 0, 60, 1, "{} с", "Столько секунд после ответа"),
                 text("wake_words", "Слова-обращения", "Как распознавание слышит «Клод», через запятую"),
                 text("mic_hint", "Подсказки распознаванию", "Термины и имена через запятую")),
            more("listen", phrase("Запись вопроса, {key}", key=k),
                 select("listen_device", "Откуда брать звук", out_opts),
                 *[{"t": "meter", "id": f"dev{i}", "label": n} for i, (n, _) in enumerate(levels)],
                 slider("listen_pre_seconds", "Секунд до нажатия", 0, 6, 0.5, "{} с", "Сколько звука до первого нажатия "
                                                                                 "попадёт в запись"),
                 slider("listen_post_seconds", "Секунд после нажатия", 0, 3, 0.5, "{} с"),
                 slider("listen_max_seconds", "Самая длинная запись", 30, 300, 10, "{} с"),
                 text("listen_hint", "Подсказки распознаванию", "Термины предмета и фамилии через запятую"),
                 text("listen_languages", "Языки для автоопределения", "Коды через запятую: ru, uk, en")),
            more("lecture", "Запись пары",
                 seg("lecture_limit", "Когда все лимиты закончились", [("local", "Распознавать на компьютере"), ("wait", "Ждать")]),
                 select("lecture_keep_audio", "Хранить звук после расшифровки",
                        [("0", "Не хранить"), ("3", "3 дня"), ("7", "7 дней"), ("always", "Всегда")],
                        "Звук, который ещё не расшифрован, программа сама не удаляет никогда")),
            more("stt", "Сравнение моделей и видеокарта",
                 select("groq_stt_model", "Модель Groq", GROQ_MODELS),
                 seg("whisper_device", "Где распознавать", [("auto", "Видеокарта"), ("cpu", "Процессор")],
                     "Меняется после перезапуска программы"),
                 *self._compare_items())]

    def _hw_text(self):
        hw = self.hw
        if not hw:
            return "Смотрю, что за компьютер…"
        if hw.get("gpu"):
            return (phrase("Видеокарта {gpu}, распознавание работает на ней", gpu=hw['gpu']) if stt.whisper_device() == "cuda" else
                    phrase("Видеокарта {gpu} ещё не подготовлена, работает процессор", gpu=hw['gpu']))
        return "Видеокарты NVIDIA нет, распознаёт процессор"

    def _in_use(self):
        a = self.app
        names = {a.models.mic_name}
        if a.listen_tr:
            names |= {a.listen_tr.model_name, a.listen_tr.switching}
        return {n for n in names if n}

    def _model_card(self, name, best):
        meta = stt.model_meta(name)
        chosen = (stt.listen_model_name(stt.whisper_device()) if S.listen_whisper_model == "auto" else
                  S.listen_whisper_model) == name
        d = self.downloading.get(name)
        card = {"t": "card", "id": "m_" + name, "title": "Whisper " + name, "tag": "Советуем" if name == best else "",
                "on": chosen, "note": join(" · ", [meta["accuracy"], meta["speed"]]), "btns": []}
        if d is not None:
            card.update(pct=d["pct"], note=d["text"] or "начинаю скачивание…")
        elif stt.model_cached(name):
            card["btns"] = [["model_use", "Выбрано" if chosen else "Выбрать", "pri" if chosen else "", name]]
            if name not in self._in_use():
                card["btns"].insert(0, ["model_delete", "Удалить", "quiet", name])
        else:
            card["note"] = join(" · ", [card["note"], stt.fmt_size(stt.model_size_bytes(name))])
            card["btns"] = [["model_download", "Скачать", "pri" if name == best else "", name]]
        if name in self.msg:
            card["err"] = self.msg[name][0]
        return card

    def do_model_use(self, name):
        S.update(listen_whisper_model=name)

    def do_model_delete(self, name):
        try:
            stt.delete_model(name, self._in_use())
        except Exception as e:
            self.say(name, phrase("Модель не удалилась: {err}", err=e))

    def do_model_download(self, name):
        if name in self.downloading:
            return
        self.downloading[name] = {"pct": 0, "text": ""}
        self.msg.pop(name, None)

        def report(p):
            def ui():
                if name in self.downloading:
                    self.downloading[name] = {"pct": p.get("pct", 0), "text": p.get("text", "")}
                    self.refresh()
            self.later(ui)

        def work():
            err = None
            try:
                stt.download_with_progress(name, report)
            except Exception as e:
                err = stt.short_err(e)

            def done():
                self.downloading.pop(name, None)
                if err:
                    self.msg[name] = (phrase("Не скачалась: {err}. Проверь интернет и место на диске, потом "
                                             "«Скачать» ещё раз: продолжит с того же места.",
                                             err=err), "err")
                self.refresh()
            self.later(done)
        threading.Thread(target=work, daemon=True, name=f"download-{name}").start()

    # --- облачные сервисы
    def _service_items(self):
        if S.listen_stt_engine != "cloud":
            return []
        on, now = router.connected("f7"), router.connected("live")
        able = on or [s for s in router.services() if s.id in ORDER["f7"]]
        hint = phrase("{key} распознаёт первый свободный: {names}. Закончился лимит — следующий, последним — компьютер." if on else
                      "Вопросы {key} пока распознаёт компьютер. Чтобы распознавало облако, добавь "
                      "ключ и включи «Отправлять сюда звук» хотя бы у одного: {names}.",
                      key=key_display(S.hotkey_listen), names=", ".join(s.title for s in able))
        if now:     # два шага: пока говорят и, если не вышло, по записи
            hint = join(" ", [phrase("Пока человек говорит, вопрос сразу распознаёт {names}.", names=" → ".join(s.title for s in now)),
                              phrase("Не получилось — распознаётся запись: {names}.",
                                     names=" → ".join([*(s.title for s in on), phrase("компьютер")]))])
        return [note(hint, cls="" if on or now else "warn")] + [self._service_card(s) for s in router.services()]

    def _service_card(self, s):
        ready, box, opened = s.has_key(), "svc_" + s.id, "key_" + s.id in self.opened
        items = [note(s.warning, cls="warn")] if s.warning else []
        if ready:
            items.append({"t": "toggle", "key": "_svc", "arg": s.id, "label": "Отправлять сюда звук", "hint": "",
                          "value": router.enabled(s)})
        if opened:
            items += [row("text", "_key:" + name, label, "Хранится только на этом компьютере и нигде не показывается", value="",
                          secret=True, btn="Сохранить", placeholder="Сохранено" if providers.load_key(name) else "")
                      for name, label in s.keys]
            items.append(btns(("open", "Где взять ключ", "quiet", s.url)))
        items += [self.said(box)] if box in self.msg else []
        return {"t": "card", "id": box, "title": s.title, "on": ready and router.enabled(s), "note": join(" · ", [x for x in (s.about, self._service_left(s), self._live_time(s)) if x]),
                "btns": ([["svc_check", "Проверить", "", s.id]] if ready else []) +
                [["svc_key", "Сменить ключ" if ready else "Добавить ключ", "", s.id]], "items": items}

    @staticmethod
    def _live_time(s):
        """За сколько после второго нажатия F7 приходил текст (последние вопросы)."""
        secs = router.live_time(s) if s.live and s.has_key() else None
        return phrase("Текст готов в среднем за {n} с", n=stt.comma(round(secs, 1))) if secs is not None else ""

    @staticmethod
    def _service_left(s):
        """Сколько лимита осталось и когда он обновится."""
        if not s.has_key():
            return ""
        st = usage.status(s)
        if st["off"]:
            return ("Ключ не подошёл, сервис выключен. Вставь другой ключ" if st["off"] == usage.KEY else
                    "Кредит закончился, сервис выключен. Пополни счёт и нажми «Проверить»")
        t, now = time.localtime(st["until"]), time.localtime()
        if st["until"] - time.time() > 2 * usage.DAY:
            when = time.strftime("%d.%m", t)
        else:
            when = phrase("в {time}" if t.tm_yday == now.tm_yday else "завтра в {time}", time=time.strftime("%H:%M", t))
        if st["blocked"]:
            return phrase("Лимит закончился, обновится {when}", when=when)
        lim = st["limit"]
        if lim is None:
            return phrase("Распознано через программу: {n} мин", n=stt.comma(st["minutes"]))
        if lim.window == usage.MONTH:
            return phrase("Осталось {left} из {total} мин на месяц, обновится {when}", left=int(st["left"] / 60), total=int(lim.amount / 60),
                          when=when)
        k = 60 if lim.what == "seconds" else 1
        left = phrase({("requests", False): "Осталось {left} из {total} запросов на сутки",
                       ("seconds", False): "Осталось {left} из {total} мин на сутки",
                       ("seconds", True): "Осталось {left} из {total} мин на час",
                       ("requests", True): "Осталось {left} из {total} запросов на час"}[lim.what, lim.window == usage.HOUR],
                      left=int(st["left"] / k), total=int(lim.amount / k))
        if not st["until"]:
            return left
        return join(", ", [left, phrase("обновится {when}" if isinstance(lim.window, str) else "начнёт обновляться {when}", when=when)])

    def _set_svc(self, v):
        sid, on = v
        S.update(stt_services={**S.stt_services, sid: bool(on)})

    def do_svc_key(self, sid):
        self.opened ^= {"key_" + sid}

    def _save_service_key(self, name, value):
        s = next(s for s in router.services() if name in dict(s.keys))
        providers.save_key(name, value)
        if s.has_key():
            self.opened.discard("key_" + s.id)
        mine = S.backend == "provider" and S.provider == name       # этим же ключом отвечает ИИ
        self.app.ui_q.put(("settings_changed", {"api_key_saved" if mine else "stt_key_saved"}))
        self.say("svc_" + s.id, "Ключ сохранён." if value else "Ключ убран.", "ok")

    def do_svc_check(self, sid):
        s, box = router.service(sid), "svc_" + sid
        self.say(box, "Отправляю 2 секунды тестового звука…")

        def work():
            try:
                res = phrase("{name} ответил за {n} с.", name=s.title, n=stt.comma(router.check(s))), "ok"
            except Refusal as e:
                res = phrase(REFUSED[e.kind], name=s.title, err=str(e)), "err"
            except Exception as e:
                res = phrase(REFUSED[usage.BAD], name=s.title, err=type(e).__name__), "err"
            self.later(lambda: self.say(box, *res))
        threading.Thread(target=work, daemon=True, name=f"check-{sid}").start()

    # --- сравнение моделей
    def _cmp_names(self):
        """→ [(имя для compare, подпись)]: подключённые сервисы и скачанные модели."""
        return [(stt.LIVE + s.id, phrase("{name} (пока звучит)", name=s.title)) for s in router.connected("live")] + \
               [(s.id, phrase("{name} (облако)", name=s.title)) for s in router.connected() if not s.live_only] + \
               [(n, n) for n in stt.MODEL_NAMES if stt.model_cached(n)]

    def _compare_items(self):
        names = self._cmp_names()
        if self.cmp_on is None:
            self.cmp_on = {n for n, _ in names if n in self._in_use()} | {s.id for s in router.connected()} | {stt.LIVE + s.id for s in router.connected("live")}
        try:
            lectures = [r for r in memory.past_lectures() if r["duration_ms"]][:CMP_LECTURES]
        except memory.LectureError as e:
            print("[настройки] пары для сравнения:", e)
            lectures = []
        what, part = self.cmp_src
        have = self.app.last_f7_audio is not None or os.path.isfile(LAST_F7_WAV) if what == "f7" else bool(part)
        k = key_display(S.hotkey_listen)
        out = [head("Сравнить модели", "Одну и ту же запись распознают выбранные модели, и видно, какая лучше")]
        if lectures or what != "f7":
            out.append(row("select", "_cmp_src", "Что распознать", value=what, opts=[["f7", phrase("Последний вопрос {key}", key=k)]] + [
                [str(r["id"]), phrase("{date}, {name}", date=".".join(reversed(r["started_at"][5:10].split("-"))),
                                      name=r["title"] or r["subject"] or phrase("пара"))] for r in lectures]))
        if what != "f7":
            out.append(row("select", "_cmp_part", "Какой кусок", value=part, opts=self.cmp_chunks))
        if not have:
            out.append(note(phrase("Записей пока нет. Задай вопрос клавишей {key} и возвращайся сюда", key=k) if what == "f7" else
                            "Звука этой пары нет"))
        out += [{"t": "toggle", "key": "_cmp", "arg": n, "label": t, "hint": "", "value": n in self.cmp_on} for n, t in names]
        out += [btns(("compare", "Сравнить", "pri" if have else "off"))]
        titles = dict(names)
        return out + [{"t": "card", "title": titles.get(n, n), "note": st, "quote": tx, "btns": []} for n, (st, tx) in self.cmp.items()]

    def _set_cmp_src(self, v):
        """Пара → её куски; сразу выбран средний: в начале пары обычно ещё собираются."""
        self.cmp, self.cmp_chunks = {}, []
        if v != "f7":
            try:
                self.cmp_chunks = [[c["audio_path"], f"{c['start_ms'] // 60000}:{c['start_ms'] // 1000 % 60:02}"]
                                   for c in memory.recorded_chunks(int(v))]
            except memory.LectureError as e:
                print("[настройки] куски пары:", e)
        self.cmp_src = (v, self.cmp_chunks[len(self.cmp_chunks) // 2][0] if self.cmp_chunks else "")

    def _set_cmp_part(self, v):
        self.cmp, self.cmp_src = {}, (self.cmp_src[0], v)

    def do_compare(self):
        names = [n for n, _ in self._cmp_names() if n in (self.cmp_on or ())]
        what, part = self.cmp_src
        audio, path = (self.app.last_f7_audio, LAST_F7_WAV) if what == "f7" else (None, part)
        if audio is None and os.path.isfile(path):
            try:
                audio = load_wav(path)
            except Exception as e:
                print("[настройки] запись для сравнения:", e)
        if audio is None or not names:
            return
        cmp = self.cmp = {n: ("жду очереди…", "") for n in names}       # выбрали другую запись — старые ответы не покажутся

        def report(name, txt, secs, err, _total):
            res = ("ошибка", err) if err else (phrase("распознано за {n} с", n=stt.comma(secs)), txt or phrase("(пусто)"))
            self.later(lambda: (cmp.__setitem__(name, res), self.refresh()))

        def work():
            for n in names:
                self.app.listen_tr.compare(audio, [n], report)
        threading.Thread(target=work, daemon=True, name="compare").start()

    # ------------------------------------------------------------ 3. модели ИИ
    def _choice_id(self):
        return ai_models.service()

    def page_models(self):
        cur, k = self._choice_id(), key_display(S.hotkey_listen)

        def card(cid, name, about, best=False):
            on = cid == cur
            return {"t": "card", "title": name, "note": about, "tag": "Советуем" if best else "", "on": on,
                    "btns": [["use_ai", "Выбрано" if on else "Выбрать", "pri" if on else "", cid]]}
        cards = {"sub": card("sub", "Claude", "Через Claude Code, по подписке", True),
                 "gemini": card("gemini", "Gemini", "Нужен ключ API, есть бесплатный уровень"),
                 "groq": card("groq", "Groq", "Нужен ключ API, есть бесплатный уровень"),
                 "ollama": card("ollama", "Локальная модель", "Работает на этом компьютере через Ollama")}
        rest = {"api": card("api", "Claude по ключу", "Ключ API Anthropic, оплата за каждый запрос")}
        for p in providers.PROVIDERS:
            if p.id not in cards:
                t = p.title.split(" —")[0]
                rest[p.id] = card(p.id, t, p.note or ("Нужен ключ API" if p.needs_key else "Ключ не нужен"))
        shown = list(cards.values()) + ([rest.pop(cur)] if cur in rest else [])
        return [{"t": "p", "text": "Выбери, кто отвечает на вопросы."}, *shown,
                {"t": "fold", "id": "ai", "labels": ["Показать все", "Скрыть остальные"], "items": list(rest.values())},
                *getattr(self, "_conn_" + (S.backend if S.backend in ("subscription", "api") else "provider"))(k),
                more("shot", "Снимок экрана вместе с вопросом",
                     toggle("screen_question", "Снимок к голосовым и текстовым вопросам"),
                     toggle("listen_screen", phrase("Снимок к вопросу по {key}", key=k), "Видно слайд, задание или код на экране"),
                     select("monitor", "Какой монитор снимать", [("mouse", "Тот, где курсор"), ("primary", "Основной"),
                                                                 ("all", "Все сразу")]),
                     slider("max_image_side", "Размер снимка для вопросов", 800, 2560, 32, "{} пикс.",
                            "Больше — лучше виден мелкий текст, но ответ чуть медленнее"),
                     slider("listen_image_side", phrase("Размер снимка для {key}", key=k), 640, 2048, 32, "{} пикс.")),
                more("ai_fine", "Тонкая настройка",
                     text("claude_cmd", "Путь к Claude Code", "Пусто — найти самому"),
                     select("cli_image_mode", "Как передавать снимок", [("inline", "Картинкой в сообщении"),
                                                                        ("file", "Файлом")]),
                     slider("max_tokens", "Длина ответа по ключу", 512, 16000, 512, "{} токенов"),
                     slider("keep_last_images", "Снимков в памяти чата", 0, 6, 1),
                     slider("max_history_messages", "Сообщений в памяти чата", 6, 100, 2),
                     slider("listen_max_turns", phrase("Ответов {key} до новой сессии", key=k), 5, 60, 1))]

    def do_use_ai(self, cid):
        self.msg.pop("ai", None)
        self.model_ids = []
        ai_models.choose(cid)

    def _conn_subscription(self, k):
        ok = bool(self.app.cli)
        return [head("Claude", "Claude Code найден" if ok else "Claude Code не найден. Открой «Проверить и починить»"),
                select("cli_model", "Модель для вопросов", ai_models.CLAUDE_MODELS),
                select("cli_effort", "Сколько думать", EFFORTS),
                select("listen_model", phrase("Модель для {key}", key=k), ai_models.CLAUDE_MODELS),
                select("listen_effort", phrase("Сколько думать для {key}", key=k), EFFORTS),
                btns(("login_check", "Проверить вход в Claude"), ("login", "Войти в Claude"),
                     ("wizard", "Проверить и починить")), self.said("ai")]

    def _conn_api(self, k):
        return [head("Claude по ключу"),
                row("text", "_api_key", "Ключ API", "Хранится только на этом компьютере и нигде не показывается", value="",
                    secret=True, btn="Сохранить", placeholder="Ключ сохранён" if load_api_key() else ""),
                select("api_model", "Модель", ai_models.API_MODELS), self.said("ai")]

    def _conn_provider(self, k):
        cfg = providers.current()
        p = providers.BY_ID[cfg["id"]]
        ids = [[m, m] for m in dict.fromkeys([m for m in (cfg["model"], p.model) if m] + self.model_ids)]
        return [head(cfg["title"], p.note),
                row("text", "_prov_key", "Ключ API", "Хранится только на этом компьютере и нигде не показывается", value="",
                    secret=True, btn="Сохранить", placeholder="Ключ сохранён" if cfg["key"] else ""),
                *([btns(("open", "Где взять ключ" if p.needs_key else "Сайт сервиса", "quiet", p.key_url))]
                  if p.key_url else []),
                text("provider_model", "Модель для вопросов", value=S.provider_model or p.model, list=ids),
                text("provider_listen_model", phrase("Модель для {key}", key=k), "Пусто — та же", list=ids),
                select("provider_vision", "Модель видит картинки", [("auto", "Как обычно у сервиса"), ("yes", "Да"),
                                                                    ("no", "Нет")]),
                text("provider_base_url", "Адрес сервиса", "Обычно менять не нужно" if p.base_url else
                     "Адрес, где есть /chat/completions", value=S.provider_base_url or p.base_url),
                btns(("prov_check", "Проверить", "pri"), ("prov_list", "Загрузить список моделей")), self.said("ai")]

    def do_open(self, url):
        if str(url).startswith("https://"):
            webbrowser.open(url)

    def _save_key(self, save, v):
        save(str(v).strip())
        self.app.ui_q.put(("settings_changed", {"api_key_saved"}))
        self.say("ai", "Ключ сохранён." if str(v).strip() else "Ключ убран.", "ok")

    def _set_api_key(self, v):
        self._save_key(save_api_key, v)

    def _set_prov_key(self, v):
        self._save_key(lambda key: providers.save_key(S.provider, key), v)

    def do_prov_list(self):
        self.say("ai", "Загружаю список моделей…")

        def work():
            try:
                ids = providers.list_models(providers.current())
                res = (phrase("Моделей: {n}. Выбери в поле «Модель».", n=len(ids)), "ok")
            except Exception as e:
                ids, res = [], (join("\n", [phrase("Не получилось: {err}", err=e), providers.explain(str(e))]), "err")
            self.later(lambda: (setattr(self, "model_ids", ids), self.say("ai", *res)))
        threading.Thread(target=work, daemon=True).start()

    def do_prov_check(self):
        self.say("ai", "Отправляю пробный вопрос…")

        def work():
            cfg = providers.current()
            bad = providers.problem(cfg)
            ok, msg = (False, bad) if bad else providers.check(cfg)
            res = phrase("Работает: «{text}»", text=msg[:40]) if ok else join("\n", [msg[:300], providers.explain(msg)])
            self.later(lambda: self.say("ai", res, "ok" if ok else "err"))
        threading.Thread(target=work, daemon=True).start()

    def do_login(self):
        self.app.login()

    def do_login_check(self):
        cli = find_claude()
        if not cli:
            return self.say("ai", "Claude Code не найден. Открой «Проверить и починить».", "err")
        self.say("ai", "Проверяю…")

        def work():
            ok, msg = check_login(cli)
            hint = "" if ok else explain_error(msg)
            res = "Вход в порядке, Claude отвечает." if ok else join("\n", [phrase("Не работает: {err}", err=msg[:300]), hint])
            self.later(lambda: self.say("ai", res, "ok" if ok else "err"))
        threading.Thread(target=work, daemon=True, name="login-check").start()

    def do_wizard(self):
        self.app.open_wizard()

    # ------------------------------------------------------------ 4. вид
    def page_look(self):
        a = self.app
        return [
            row("range", "alpha", "Непрозрачность фона", "Прозрачным становится только фон, текст остаётся чётким.",
                value=round(S.alpha * 100), min=60, max=100, step=1, fmt="{}%", wide=True, live="alpha"),
            row("range", "text_px", "Размер текста", min=13, max=20, step=1, fmt="{}", wide=True,
                preview="Так будет выглядеть ответ."),
            {"t": "toggle", "key": "_click_through", "label": "Клики сквозь окно", "value": a.click_through,
             "hint": phrase("Мышка действует на программу под окном. На окне появляется пометка. Вернуть: {key}",
                            key=key_display(S.hotkey_click))},
            toggle("remember_geometry", "Помнить место и размер окна"),
            select("theme", "Цвета", list(THEME_NAMES.items())),
            select("ui_language", "Язык программы", [("auto", "Как в системе")] + OPTIONS,
                   "Меняется после перезапуска"),
            btns(("restart", "Перезапустить программу"), ("reset_place", "Вернуть окно на место")),
            more("look", "Дополнительно",
                 toggle("text_input", "Поле для вопроса", "Внизу окна"),
                 toggle("compact", "Держать окно свёрнутым", "Видна только шапка, для ответа окно разворачивается само"),
                 toggle("ghost", "Призрачный режим", "Окно бледнеет, когда мышка не над ним и ничего не происходит"),
                 row("range", "ghost_fade", "Насколько бледнеет", value=round(S.ghost_fade * 100), min=10, max=95, step=5,
                     fmt="{}%"))]

    def do_restart(self):
        self.app.leave("settings")

    def do_reset_place(self):
        S.update(pos_x=None, pos_y=None, width=0, height=0)
        self.app._place_window()

    # ------------------------------------------------------------ 5. клавиши
    def page_keys(self):
        def key(skey, title, shown):
            return {"t": "key", "key": skey, "label": title, "value": shown, "wait": self.capture == skey,
                    "changed": S.get(skey) != DEFAULTS[skey]}
        keys = [key(skey, ACTION_TITLES[a], key_display(S.get(skey))) for a, skey in HK_ACTIONS]
        keys.insert(4, key("hotkey_move", MOVE_TITLE, move_display(S.hotkey_move)))
        warn = key_problems({**current_binds(S), **move_binds(S)})
        bad = self.msg.get("keys")
        return [*keys, note(bad[0], "keys", "err") if bad else note("\n".join(warn), "keys", "warn"),
                note("Пока программа запущена, эти клавиши не доходят до других программ. Esc во время записи вопроса "
                     "отменяет её.")]

    def _stop_capture(self):
        if self.capture:
            self.capture = None
            self.app.hk.capture = None

    def do_key_change(self, skey):
        self.msg.pop("keys", None)
        self.capture = skey

        def got(spec):      # из потока хука клавиатуры
            def ui():
                self.capture = None
                if spec:
                    self.set_key(skey, spec)
                self.refresh()
            self.later(ui)
        self.app.hk.capture_next(got)

    def do_key_reset(self, skey):
        self.set_key(skey, DEFAULTS[skey])

    def set_key(self, skey, spec):
        self.msg.pop("keys", None)
        if skey == "hotkey_move":       # назначают нажатием стрелки вместе с Ctrl/Alt/Shift
            p = parse_spec(spec)
            if p and p[1] in ARROWS and p[0]:
                spec = "+".join(f"<{m}>" for m in p[0])
            elif spec != DEFAULTS[skey]:
                self.msg["keys"] = ("Нажми стрелку вместе с Ctrl, Alt или Shift.", "err")
                return
            S.update(hotkey_move=spec)
            return
        trial = {**current_binds(S), **move_binds(S)}
        trial[{k: a for a, k in HK_ACTIONS}[skey]] = spec
        bad = [w for w in key_problems(trial) if "нельзя" in w or "дважды" in w]
        if not parse_spec(spec) or bad:
            self.msg["keys"] = (join("\n", ["Не назначено."] + (bad or ["Такую клавишу нельзя."])), "err")
            return
        S.update(**{skey: make_spec(*parse_spec(spec))})

    # ------------------------------------------------------------ 6. материалы
    def page_materials(self):
        items = self.app.materials.items
        return [{"t": "p", "text": "Лекции, конспекты, списки вопросов. Ответы опираются на них. Хранится только текст."},
                btns(("mat_files", "Прикрепить файлы", "pri"), ("mat_paste", "Текст из буфера"),
                     *([("mat_clear", "Убрать все", "danger")] if items else [])),
                *([{"t": "card", "title": it["title"], "raw": True,
                    "note": phrase("{n} знаков", n=thousands(it["chars"])),
                    "btns": [["mat_view", "Посмотреть", "", it["id"]], ["mat_remove", "Убрать", "", it["id"]]]}
                   for it in items] or [note("Материалов пока нет. Файл можно просто перетащить в главное окно.")]),
                more("mats", "Дополнительно",
                     slider("materials_max_chars", "Сколько текста давать ИИ", 20_000, 400_000, 10_000, "{} знаков",
                            "Больше — ответы медленнее и быстрее тратится лимит"),
                     slider("materials_hotwords", "Терминов в подсказку распознаванию", 0, 60, 5))]

    def do_mat_files(self):
        self.app.pick_files()

    def do_mat_paste(self):
        self.app.paste_material()

    def do_mat_clear(self):
        self.app.clear_materials()

    def do_mat_remove(self, mid):
        self.app.remove_material(mid)

    def do_mat_view(self, mid):
        it = next((x for x in self.app.materials.items if x["id"] == mid), None)
        if it:
            self.send("text", {"title": it["title"], "text": self.app.materials.text(mid)[:300_000]})

    # ------------------------------------------------------------ 7. конспект
    def page_notes(self):
        return [{"t": "card", "key": "notes_folder", "title": "Папка для конспектов", "note": notes.folder(),
                 "btns": ([["notes_default", "Вернуть «Загрузки»", ""]] if S.notes_folder else []) +
                         [["notes_folder", "Выбрать папку", ""]]},
                toggle("notes_properties", "Добавлять свойства в начало файла",
                       "Предмет, дата и тема в формате YAML. Нужно для баз в Obsidian")]

    def do_notes_folder(self):
        self.app.pick_notes_folder(self.win)

    def do_notes_default(self):
        self.app.set_notes_folder(notes.default_folder())

    # ------------------------------------------------------------ 8. система
    def page_system(self):
        level, _ = self.app.guard.status()
        return [
            toggle("protect", "Невидимость для показа и записи экрана",
                   "Собеседники в Zoom, Teams, Discord и Meet окон программы не видят"),
            note(self.app.guard.status_line(), "shield", {"ok": "ok", "partial": "warn"}.get(level, "err")),
            btns(("check_hidden", "Проверить невидимость")),
            {"t": "toggle", "key": "_autostart", "label": "Запускать вместе с Windows", "hint": "",
             "value": autostart_enabled()}, self.said("autostart"),
            toggle("tray", "Значок возле часов", "Панель задач видна всем на показе экрана, поэтому обычно выключен"),
            toggle("history_save", "Сохранять чаты", "Только текст и только на этом компьютере"),
            btns(("export", "Сохранить все чаты в файл"), ("clear_history", "Удалить все чаты", "danger")),
            head("Если что-то не работает"),
            btns(("wizard", "Проверить и починить"), ("log", "Открыть журнал"), ("folder", "Папка программы"),
                 ("welcome", "Показать знакомство")),
            more("diag", "Сведения для диагностики",
                 {"t": "pre", "text": self.diag_text or "Собираю сведения…"},
                 btns(("diag", "Обновить"), ("diag_copy", "Скопировать")))]

    def do_check_hidden(self):
        self.app.show_capture_check()

    def do_export(self):
        self.app.export_history()

    def do_clear_history(self):
        from ..db.memory import LectureError
        try:
            self.app.clear_history()
        except LectureError as e:
            print("[история]", e)
            self.send("toast", {"text": e.args[0], "icon": "warn"})
            return
        self.send("toast", {"text": phrase("Чаты удалены"), "icon": "trash"})

    def do_log(self):
        winsys.open_path(LOG_PATH)

    def do_folder(self):
        winsys.open_path(HERE)

    def do_welcome(self):
        self.app.open_welcome()

    def do_diag_copy(self):
        self.app._copy_text(i18n.tr(self.diag_text), "диагностика")

    def do_diag(self):
        self._diag()

    def _diag(self):
        app = self.app

        def work():
            lines = []
            cli = find_claude()
            lines.append(phrase("Claude Code: {path}", path=cli or phrase("не найден")))
            if cli:
                lines.append(phrase("версия: {version}", version=claude_version(cli)))
            lines.append(phrase("Отвечает: {name}", name=phrase(app._mode_name())))
            hw = stt.hardware_info(refresh=True)
            lines.append(phrase("Видеокарта: {gpu}, {n} МБ", gpu=hw["gpu"], n=hw["vram_mb"]) if hw["gpu"] else
                         "Видеокарты NVIDIA нет")
            gpu = phrase("пройдена" if os.path.isfile(stt.GPU_OK) else "не пройдена" if os.path.isfile(stt.GPU_FAIL) else
                         "не делалась")
            where = phrase("видеокарта" if stt.whisper_device() == "cuda" else "процессор")
            lines.append(phrase("Распознаёт: {where} (ctranslate2 {version}, проверка видеокарты {gpu})",
                                where=where, version=stt.ctranslate2_version(), gpu=gpu))
            lines.append(phrase("Процессор: {n} потоков, память {gb} ГБ", n=hw['cores'], gb=hw['ram_gb']))
            mic = S.groq_stt_model if S.mic_stt_engine == stt.GROQ else app.models.mic_name
            lines.append(phrase("Модель команд: {name} ({where})",
                                name=mic or '—', where=app.transcriber.where if app.transcriber else ''))
            if app.listen_tr:
                f7 = ", ".join(s.title for s in router.connected("f7")) or app.listen_tr.model_name
                lines.append(phrase("Модель {key}: {name} ({where})",
                                    key=key_display(S.hotkey_listen), name=f7 or '—', where=app.listen_tr.where))
            cached = [phrase("{name} ({size})", name=n, size=stt.fmt_size(stt.model_disk_size(n))) for n in stt.MODEL_NAMES if stt.model_cached(n)]
            lines.append(phrase("Скачанные модели: {names}", names=join(", ", cached) if cached else phrase("нет")))
            lines.append(phrase("Микрофон: {name}", name=app.listener.device_name if app.listener else '—'))
            sa = app.sysaudio
            if sa:
                lines.append(join(", ", [phrase("Звук компьютера: {state}", state=sa.state), sa.error,
                                         phrase("устройств: {n}", n=len(sa.devices))]))
            lines.append(phrase("Невидимость: {status} (Windows сборка {build})",
                                status=app.guard.status_line(), build=winsys.windows_build()))
            lines.append(phrase("Клавиши: режим {mode}", mode=app.hk.mode or phrase("нет")))
            txt = join("\n", lines)
            self.later(lambda: (setattr(self, "diag_text", txt), self.refresh()))
        threading.Thread(target=work, daemon=True, name="diag").start()


assert all(k in DEFAULTS for k in RANGES)
