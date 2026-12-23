# -*- coding: utf-8 -*-
"""Голосовые команды через Groq (настройка mic_stt_engine): каждая фраза — запрос.

Сам запрос, ключ и лимиты — services/groq.py; здесь только то, чем команды отличаются от F7 и пары: вырезать тишину,
своя пауза после отказа (на паузе Groq не спрашиваем: каждая фраза ждала бы тайм-аута) и свои сообщения."""

import numpy as np

from ..phrase import phrase
from .services import usage
from .services.base import KEY, LIMIT, MONEY, NET, RATE, Refusal
from .services.groq import service as groq

NO_KEY = "Нет ключа Groq — распознаю на компьютере. Ключ: настройки → «Модели ИИ» → другой провайдер → Groq."
BAD_KEY = "Ключ Groq не подходит — распознаю на компьютере."
LIMITED = "Лимит запросов Groq исчерпан — пока распознаю на компьютере."
DOWN = "Groq недоступен — распознаю на компьютере."
NOTICES = {KEY: BAD_KEY, MONEY: LIMITED, LIMIT: LIMITED, NET: DOWN}


class GroqError(Exception):
    """notice — короткое сообщение для окна; paused — запроса не было, ждём конца паузы."""

    def __init__(self, message, notice=DOWN, paused=False):
        super().__init__(message)
        self.notice, self.paused = notice, paused


def cut_silence(audio, params=None):
    """Вырезать паузы на своём компьютере — отправлять меньше секунд. Речи нет — пустой массив."""
    try:
        from .stt import import_whisper
        import_whisper()     # импорт — под общей блокировкой (см. stt.py)
        from faster_whisper.vad import get_speech_timestamps, VadOptions
        ts = get_speech_timestamps(audio, VadOptions(**(params or {})))
    except Exception as e:
        print("[распознавание] фильтр тишины не сработал, отправляю запись целиком:", e)
        return audio
    return np.concatenate([audio[t["start"]:t["end"]] for t in ts]) if ts else audio[:0]


def command_text(audio, language, prompt, allowed):
    """Фраза с микрофона → текст. Без language язык определяет Groq; вышел не из разрешённых — второй запрос, уже с первым
    разрешённым. Отказ — GroqError."""
    audio = cut_silence(audio)
    if len(audio) < RATE // 10:     # говорить было нечего
        return ""
    if not groq.has_key():
        raise GroqError(phrase("нет ключа"), NO_KEY)
    stop = usage.blocked(groq, "mic")
    if stop:
        raise GroqError(phrase("пауза"), NOTICES[stop[0]], paused=True)
    try:
        segs, lang = groq.ask(audio, language, prompt)
        if not language and lang not in allowed:
            segs, _ = groq.ask(audio, allowed[0], prompt)
    except Refusal as e:
        usage.refused(groq, ("mic",), e)
        raise GroqError(str(e), NOTICES.get(e.kind, DOWN)) from None
    usage.answered(groq, "mic")
    return " ".join(text.strip() for _, _, text in segs).strip()
