# -*- coding: utf-8 -*-
"""Облачные сервисы распознавания речи: по файлу на сервис, выбирает router.py, лимиты считает usage.py.

Новый сервис: файл <id>.py с классом от base.Service и строкой service = Класс() в конце — и его id в ORDER ниже.
Строка в настройках, «Сравнить», паузы и учёт лимита появляются сами."""

import importlib

LOCAL = "local"     # распознаёт сам компьютер (stt.py)

# Кого спрашивать и в каком порядке. Cloudflare перед Groq: модель та же, лимит на сутки больше, а Groq остаётся для F7
ORDER = {
    "live": ("google", "elevenlabs", "deepgram"),       # F7, пока человек говорит (app/speech/live.py); не вышло — строка "f7"
    "lecture": ("google", "cloudflare", "groq", "deepgram"),    # дальше — компьютер, но порциями: это делает расшифровка пары
    "f7": ("groq", "google", "cloudflare", "deepgram", LOCAL),
    "mic": ("groq", "cloudflare", LOCAL),               # голосовые команды; Google и Deepgram не примут подсказку со словом-обращением
    "tail": ("google", "groq", "cloudflare", "deepgram"),   # последние секунды пары для F7 и «О чём речь?»; компьютер слишком медленный
}


def service(sid):
    return importlib.import_module("." + sid, __name__).service


def services():
    """Все сервисы, каждый один раз."""
    return [service(sid) for sid in dict.fromkeys(s for row in ORDER.values() for s in row) if sid != LOCAL]
