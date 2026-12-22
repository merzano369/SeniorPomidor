# -*- coding: utf-8 -*-
"""Перевод интерфейса. Сами языки — app/languages.py и app/locales, фразы со значениями — app/phrase.py.

Тексты в коде русские и переводятся НА ВЫХОДЕ, в одном месте для каждого вида окон:
  * окна на движке Edge: фразы переводит PageWindow.send (translate), постоянные надписи — страница по словарю (base.js);
  * окна Tk: перехват опций text/title/message (install_tk).
Логика (сравнения строк, журнал) всегда видит русский текст — сломать её переводом нельзя.
Новые тексты собирает tools/i18n_extract.py, полноту проверяет тест test_i18n."""

from .config import S
from .languages import LANGUAGES, SOURCE, system_language
from .phrase import Phrase

_state = {"lang": None, "texts": {}}


def lang():
    """Язык программы: выбранный в настройках или язык системы."""
    return S.ui_language if S.ui_language in LANGUAGES else system_language()


def command_language():
    """Язык голосовых команд; None — любой («Определять автоматически»)."""
    return lang() if S.language == "program" else S.language if S.language in LANGUAGES else None


def load(code=None):
    code = code or lang()
    _state.update(lang=code, texts={k: v for k, v in LANGUAGES[code]["texts"].items() if v})


def tr(text):
    """Перевести показываемый текст (перевода нет — вернуть как есть)."""
    if not isinstance(text, str):
        return text
    if _state["lang"] is None:
        load()
    texts = _state["texts"]
    if not isinstance(text, Phrase):
        core = text.strip()             # отступы вокруг текста в словарь не попадают
        return text.replace(core, texts[core], 1) if core in texts else text
    src = texts.get(text.src, text.src)
    return src.format(**{k: tr(v) if isinstance(v, Phrase) else v for k, v in text.vals.items()}) if text.vals else src


def translate(data):
    """Данные для страницы: переводятся только фразы, обычные строки (вопросы, ответы, имена файлов) не трогаются."""
    if isinstance(data, Phrase):
        return tr(data)
    if isinstance(data, dict):
        return {k: translate(v) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return [translate(v) for v in data]
    return data


def page_payload():
    """Язык и словарь постоянных надписей для страницы (setI18n в base.js)."""
    code = lang()
    return {"lang": code, "source": SOURCE, "dict": LANGUAGES[code]["texts"]}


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
