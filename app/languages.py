# -*- coding: utf-8 -*-
"""Языки программы: всё о языке — в одном файле app/locales/<код>.json. Новый язык = новый файл, код менять не нужно.

  name      — название на самом языке (так оно стоит в списках);
  ai_name   — название по-английски (для инструкций ИИ);
  order     — место в списках;
  commands  — голосовые команды (что значит каждая группа — app/commands.py);
  texts     — {"русский текст": "перевод"}; у русского пусто: тексты в коде русские."""

import json
import os
import subprocess
import sys

SOURCE = "ru"               # на этом языке тексты написаны в коде
FALLBACK = "en"             # язык системы программе незнаком
LOCALE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locales")


def read_all(folder=LOCALE_DIR):
    """{код: содержимое файла} по порядку order. Испорченный файл пропускается — программа без него работает."""
    out = {}
    for name in sorted(os.listdir(folder)):
        code, ext = os.path.splitext(name)
        if ext != ".json":
            continue
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                data = json.load(f)
            out[code] = {"name": data["name"], "ai_name": data["ai_name"], "order": data.get("order", 100),
                         "commands": data.get("commands", {}), "texts": data.get("texts", {})}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            print(f"[язык] файл {name} не читается: {e!r}")
    return dict(sorted(out.items(), key=lambda kv: kv[1]["order"]))


LANGUAGES = read_all()
CODES = tuple(LANGUAGES)
OPTIONS = [(code, d["name"]) for code, d in LANGUAGES.items()]      # для списков в настройках


# ---------------------------------------------------------------- язык системы (Windows, macOS, Linux)

def _windows_tags():
    import ctypes
    import locale
    return [locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "")]


def _mac_tags():
    out = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True, timeout=5).stdout
    return [line.strip(' ",()') for line in out.splitlines()]


def _unix_tags():
    env = os.environ
    return env.get("LANGUAGE", "").split(":") + [env.get("LC_ALL") or env.get("LC_MESSAGES") or env.get("LANG") or ""]


def pick(tags, known=CODES):
    """["uk_UA.UTF-8", "en-US"] → первый язык, который знает программа."""
    for tag in tags:
        code = tag.replace("-", "_").split("_")[0].split(".")[0].lower()
        if code in known:
            return code
    return FALLBACK


def system_language():
    tags = {"win32": _windows_tags, "darwin": _mac_tags}.get(sys.platform, _unix_tags)
    try:
        return pick(tags())
    except Exception as e:
        print("[язык] не удалось узнать язык системы:", e)
        return FALLBACK
