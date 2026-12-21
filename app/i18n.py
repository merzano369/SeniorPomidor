# -*- coding: utf-8 -*-
"""Языки программы: русский (исходный), украинский, английский.

Как устроено: тексты в коде остаются русскими, а переводятся НА ВЫХОДЕ — перед тем как попасть на экран:
  * окна Tk (настройки, мастер, сообщения) — через перехват опций text/title/message (install_tk);
  * главное окно — словарь уходит в окно, app.js переводит текст на странице (кроме вопросов и ответов);
  * логика (голосовые команды, сравнения строк) не трогается — сломать её переводом нельзя.
Словари — app/locales/<язык>.json: {"русский текст": "перевод"}. «{}» в тексте — подставляемое значение
(«Ключ сохранён {}»). Новые тексты собирает tools/i18n_extract.py, проверка полноты — тест test_i18n."""

import json
import os
import re

from .config import S, HERE

LANGS = {"ru": "Русский", "uk": "Українська", "en": "English"}
LOCALE_DIR = os.path.join(HERE, "app", "locales")
CYR = re.compile("[А-Яа-яЁёІіЇїЄєҐґ]")
_PREFIX = re.compile(r"^([^\wА-Яа-яЁёІіЇїЄєҐґ«(\"']*)(.*?)([\s.:!?…,;]*)$", re.S)

_state = {"lang": None, "exact": {}, "tpl": [], "cache": {}}


def detect():
    """Язык Windows: украинский / русский / иначе английский."""
    try:
        import ctypes
        primary = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
        return {0x22: "uk", 0x19: "ru"}.get(primary, "en")
    except Exception:
        return "ru"


def lang():
    want = getattr(S, "ui_language", "auto") or "auto"
    return want if want in LANGS else detect()


def catalog(code):
    """{русский: перевод} для языка (пусто для русского и если файла нет)."""
    if code == "ru":
        return {}
    try:
        with open(os.path.join(LOCALE_DIR, code + ".json"), encoding="utf-8") as f:
            return {k: v for k, v in json.load(f).items() if v}
    except (OSError, ValueError):
        return {}


def _template_re(src):
    parts = [re.escape(p) for p in src.split("{}")]
    return re.compile("^" + "(.+?)".join(parts) + "$", re.S)


def load(code=None):
    code = code or lang()
    cat = catalog(code)
    _state.update(lang=code, exact={}, tpl=[], cache={})
    for src, dst in cat.items():
        if "{}" in src:
            _state["tpl"].append((_template_re(src), dst, src.count("{}")))
        else:
            _state["exact"][src] = dst
    _state["tpl"].sort(key=lambda t: -len(t[0].pattern))   # сначала самые длинные (точные) шаблоны
    return cat


def _one(text):
    ex = _state["exact"]
    if text in ex:
        return ex[text]
    for rx, dst, n in _state["tpl"]:
        m = rx.match(text)
        if m:
            vals = [ex.get(g, g) for g in m.groups()]
            out = dst
            for v in vals:
                out = out.replace("{}", v, 1)
            return out
    return None


def tr(text):
    """Перевести показываемый текст (если перевода нет — вернуть как есть)."""
    if not isinstance(text, str) or not text:
        return text
    if _state["lang"] is None:
        load()
    if _state["lang"] == "ru" or not CYR.search(text):
        return text
    cache = _state["cache"]
    if text in cache:
        return cache[text]
    out = _one(text)
    if out is None:
        m = _PREFIX.match(text)        # «⚠ Текст.» — значок и знаки по краям отдельно
        if m and m.group(2) and (m.group(1) or m.group(3)):
            core = _one(m.group(2))
            if core is not None:
                out = m.group(1) + core + m.group(3)
    if out is None and "\n" in text:   # несколько строк — по строкам
        out = "\n".join(tr(line) for line in text.split("\n"))
    if out is None and " · " in text:
        out = " · ".join(tr(part) for part in text.split(" · "))
    if out is None:
        out = text
    if len(cache) < 20000:
        cache[text] = out
    return out


_ = tr


def install_tk():
    """Переводить тексты всех окон Tk при показе: опции text/title/message/detail/label и заголовки окон."""
    import tkinter as tk
    if getattr(tk.Misc, "_i18n_installed", False):
        return
    orig_options = tk.Misc._options
    keys = ("text", "title", "message", "detail", "label")

    def _options(self, cnf, kw=None):
        def fix(d):
            if isinstance(d, dict) and any(k in d for k in keys):
                d = dict(d)
                for k in keys:
                    if isinstance(d.get(k), str):
                        d[k] = tr(d[k])
            return d
        return orig_options(self, fix(cnf), fix(kw))

    tk.Misc._options = _options
    orig_title = tk.Wm.wm_title

    def wm_title(self, string=None):
        return orig_title(self, tr(string) if isinstance(string, str) else string)

    tk.Wm.wm_title = tk.Wm.title = wm_title
    tk.Misc._i18n_installed = True


def answer_language_rule():
    """Строка для инструкции Claude: на каком языке отвечать."""
    return {"ru": "- Отвечай по-русски, если не попросили иначе.",
            "uk": "- Отвечай по-украински (українською), если не попросили иначе.",
            "en": "- Отвечай по-английски (in English), если не попросили иначе."}.get(lang(),
                                                                                 "- Отвечай на языке вопроса.")
