# -*- coding: utf-8 -*-
"""Общее для всех облачных сервисов распознавания: отправка запроса, виды отказов, разбор ответа.

Ключи, номера аккаунтов и ответы сервисов с ними в журнал и окно не попадают: весь чужой текст идёт через Service.clean."""

import http.client
import io
import json
import re
import ssl
import threading
import urllib.request
import wave

import numpy as np

from ...ai import providers
from ...phrase import phrase
from . import usage
from .usage import BAD, KEY, LIMIT, MONEY, NET

__all__ = ["BAD", "KEY", "LIMIT", "MONEY", "NET", "Refusal", "Service"]

RATE = 16000
TIMEOUT = 15            # + четверть длины звука
NET_PAUSE = 30          # нет связи или сервер сломался
LIMIT_PAUSE = 60        # лимит, а когда приходить снова — не сказали

# «try again in 1h2m3.5s», «retryDelay": "34s»
_WAIT = re.compile(r'(?:again in|retry in|retryDelay"?\s*:\s*"?)\s*((?:\d+(?:\.\d+)?\s*(?:ms|h|m|s)\s*)+)', re.I)
_UNIT = {"ms": 0.001, "s": 1, "m": 60, "h": 3600}
_PRIVATE = re.compile(r"\b(?:org|gsk|proj|AIza)[\w-]+|\w{20,}|\d{8,}")    # ключи и номера аккаунтов узнаём и по виду


class Refusal(Exception):
    """Сервис не распознал. kind — LIMIT, MONEY, KEY, NET, BAD; until — до какого времени пауза (LIMIT, NET)."""

    def __init__(self, kind, message="", until=0.0):
        super().__init__(message)
        self.kind = kind
        self.until = until or (usage.clock() + {LIMIT: LIMIT_PAUSE, NET: NET_PAUSE}[kind] if kind in (LIMIT, NET) else 0.0)


def wait_seconds(text):
    m = _WAIT.search(text or "")
    return sum(float(n) * _UNIT[u.lower()] for n, u in re.findall(r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)", m[1], re.I)) if m else 0.0


class Service:
    id = title = ""
    keys = ()               # (имя в api_keys.json, подпись поля)
    url = ""                # где взять ключ
    rights = ""             # какие права нужны ключу
    warning = ""            # постоянное предупреждение в настройках
    shared_key = False      # этот же ключ бывает введён для ответов ИИ: само по себе это не разрешение отправлять звук
    min_seconds = 0         # короче этого сервис всё равно считает столько
    keep = usage.KEEP       # сколько помнить отправленное: лимит может быть и месячным
    live = None             # распознавание, пока человек говорит (live_base.LiveStream) — для строки "live" в ORDER
    live_only = False       # записанный кусок целиком сервис не распознаёт
    live_own_limit = False  # у распознавания наживо свой лимит, в обычный его секунды не входят
    _ssl = None
    _ssl_lock = threading.Lock()

    def model(self):
        raise NotImplementedError

    def limits(self, known):
        """→ [usage.Limit]; known — что сервис сообщил о себе раньше (usage.learn)."""
        return ()

    def chunks(self):
        """Сколько соседних кусков пары слать одним запросом, пока она записывается: чем меньше, тем свежее текст."""
        return 1

    def transcribe(self, audio, language, terms):
        """audio — float32 16 кГц; language — код или None; terms — список. → ([(start, end, текст)], код языка или "").
        Не вышло — Refusal."""
        raise NotImplementedError

    def learn(self):
        """Узнать о себе то, что сервис рассказывает отдельным запросом (день обновления лимита). Не из потока окна."""

    def refusal(self, status, body):
        """Особенности сервиса: (вид, время конца паузы или 0) либо None — обычный разбор по коду ответа."""
        return None

    # ------------------------------------------------------------ ключи
    def secrets(self):
        return [providers.load_key(name) for name, _ in self.keys]

    def has_key(self):
        return all(self.secrets())

    def checked_keys(self):
        """Ключи для запроса. Лишние знаки ловим сами: стандартная библиотека показала бы такой ключ в тексте ошибки."""
        keys = self.secrets()
        if not all(keys):
            raise Refusal(KEY, phrase("нет ключа"))
        if not all(k.isascii() and k.isprintable() and " " not in k for k in keys):
            raise Refusal(KEY, phrase("в ключе лишние знаки, скопируй его заново"))
        return keys

    def clean(self, text):
        for k in self.secrets():
            text = text.replace(k, "•••") if k else text
        return _PRIVATE.sub("•••", " ".join(text.split()))[:200]

    # ------------------------------------------------------------ запрос
    def send(self, seconds, url, body, headers):
        """Один запрос → (разобранный JSON, заголовки ответа). Считается в лимит до отправки."""
        req = urllib.request.Request(url, data=body, method="POST", headers={"User-Agent": "SeniorPomidor", **headers})
        with Service._ssl_lock:
            Service._ssl = Service._ssl or ssl.create_default_context()
        usage.record(self, seconds)
        try:
            with providers.open_url(req, TIMEOUT + seconds / 4, Service._ssl) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            if not isinstance(data, dict):
                raise ValueError
            return data, resp.headers
        except providers.ProviderError as e:
            raise self._refusal(e) from None
        except (OSError, ValueError, http.client.HTTPException):       # связь оборвалась посреди ответа
            raise Refusal(NET, phrase("ответ не разобрать")) from None

    def _refusal(self, e):
        own = self.refusal(e.status, e.body)
        if own:
            kind, until = own
        else:
            s, until = e.status, 0
            kind = (NET if s in (0, 408, 425) or s >= 498 else LIMIT if s == 429 else MONEY if s == 402 else
                    KEY if s in (401, 403, 451) else BAD)
        if kind == LIMIT and not until:
            until = usage.clock() + (e.retry_after or wait_seconds(e.body) or LIMIT_PAUSE)
        return Refusal(kind, self.clean(str(e)) if e.status else phrase("нет связи"), until)


# ---------------------------------------------------------------- звук, термины, фразы

def to_wav(audio):
    """float32 −1…1, 16 кГц, моно → WAV int16 в памяти."""
    a = np.clip(np.nan_to_num(np.asarray(audio, dtype=np.float32)), -1, 1)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((a * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def cut_prompt(text, max_tokens, max_chars=10_000):
    """Не длиннее max_tokens (русский/украинский — ~2 буквы на токен, латиница — ~3, цифры и знаки — по одному).
    Лишнее отрезаем с конца по словам: свои подсказки пользователя стоят первыми."""
    tokens = 0.0
    for i, ch in enumerate(text):
        tokens += 0 if ch == " " else 1 if not ch.isalpha() else 0.34 if ch.isascii() else 0.5
        if tokens > max_tokens or i >= max_chars:
            return text[:i].rsplit(" ", 1)[0].rstrip(" ,")
    return text


def plain_segments(items):
    """[{start, end, text}] из ответа Whisper → [(start, end, текст)]."""
    return [(s.get("start") or 0, s.get("end") or 0, s["text"]) for s in items or [] if isinstance(s, dict) and s.get("text")]


def words_to_segments(words, text="", gap=0.8, longest=15.0):
    """[(start, end, слово)] → фразы: граница — пауза, конец предложения или слишком длинный кусок.
    text — полный текст ответа: в нём слова со знаками препинания, даже если у самих слов их нет."""
    cuts, pos, first = [], 0, None
    for i, (start, end, word) in enumerate(words):
        at = text.find(word, pos)
        if at < 0:
            text = ""               # слова и текст не совпали — собираем из слов
        else:
            pos = at + len(word)
        prev = words[i - 1] if i else None
        ended = prev and (text[:max(at, 0)].rstrip() if text else prev[2]).endswith((".", "?", "!", "…"))
        if first is None or start - prev[1] > gap or end - first > longest or (ended and prev[1] - first > 1):
            cuts.append((i, at))
            first = start
    out = []
    for n, (i, at) in enumerate(cuts):
        j, stop = cuts[n + 1] if n + 1 < len(cuts) else (len(words), len(text))
        part = text[at if n else 0:stop] if text else " ".join(w[2].strip() for w in words[i:j])
        out.append((words[i][0], words[j - 1][1], part))
    return out
