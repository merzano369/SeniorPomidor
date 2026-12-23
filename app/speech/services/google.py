# -*- coding: utf-8 -*-
"""Google Gemini Transcribe 1 (Interactions API). https://aistudio.google.com/docs/transcribe

store=False: Google не хранит запрос и ответ для повторного чтения. На бесплатном уровне звук всё равно может пойти на
улучшение его продуктов — об этом постоянное предупреждение в настройках."""

import base64
import json
import re

from ...config import S
from .live_google import GoogleLive
from .base import BAD, KEY, LIMIT, MONEY, RATE, Refusal, Service, to_wav, words_to_segments
from . import usage
from .usage import MINUTE, PACIFIC, Limit

URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
MAX_TERMS = 100
TOKENS_PER_SECOND = 25
SPARE = 100                     # осталось столько запросов на сутки — дальше бережём: куски пары идут по три

# Google ждёт язык вместе со страной; остальные коды не передаём — определит сам
LOCALES = {x.split("-")[0]: x for x in (
    "af-ZA am-ET ar-EG hy-AM as-IN az-AZ be-BY bn-BD bs-BA bg-BG my-MM ca-ES hr-HR cs-CZ da-DK nl-NL en-US et-EE fa-IR "
    "fi-FI fr-FR gl-ES ka-GE de-DE el-GR gu-IN ha-NG he-IL hi-IN hu-HU is-IS id-ID it-IT ja-JP jv-ID kn-IN kk-KZ ko-KR "
    "lv-LV ln-CD lt-LT mk-MK ms-MY ml-IN mt-MT mr-IN mn-MN ne-NP pl-PL pt-BR pa-IN ro-RO ru-RU sr-RS sk-SK sl-SI es-US "
    "sw-KE sv-SE tg-TJ te-IN th-TH tr-TR uk-UA uz-UZ vi-VN").split()}


def seconds_of(offset):
    try:
        return float(str(offset).rstrip("s"))
    except ValueError:
        return None


class Google(Service):
    id = "google"
    title = "Google"
    keys = (("gemini", "Ключ"),)
    shared_key = True
    url = "https://aistudio.google.com/apikey"
    warning = ("На бесплатном плане Google может использовать звук для улучшения своих продуктов, его могут "
               "просматривать люди")

    live, live_own_limit = GoogleLive, True     # у моделі наживо свої 50 000 токенів на хвилину

    def __init__(self):
        self.terms_or_times = False     # сервис отказался давать время слов вместе с терминами — до перезапуска не просим

    def model(self):
        return "gemini-transcribe-1"

    def limits(self, known):
        return (Limit("requests", 30, MINUTE), Limit("requests", 300, PACIFIC),
                Limit("seconds", 100_000 / TOKENS_PER_SECOND, MINUTE))

    def chunks(self):
        return 1 if usage.left(self, "requests", PACIFIC) > SPARE else 3

    def refusal(self, status, body):
        low = body.lower()
        if status == 400 and re.search(r"api_key_invalid|api key not valid|api key expired|location is not supported", low):
            return KEY, 0                       # неверный ключ и чужой регион Google называет «плохим запросом»
        if status == 429 and re.search(r"credits? (?:are|is|have been) depleted|prepa(?:id|yment)", low):
            return MONEY, 0
        if status == 429 and re.search(r"per_?day", low):       # в retryDelay для суточного лимита бывают секунды — не верим
            return LIMIT, usage.day_bounds(PACIFIC, usage.clock())[1]
        return None

    def _ask(self, audio, codes, terms, times):
        key, = self.checked_keys()
        mode = {"type": "verbatim", **({"timestamp_granularities": ["word"]} if times else {})}
        config = {"mode": mode, "language_codes": codes, **({"custom_vocabulary": terms} if terms else {})}
        body = {"model": self.model(), "store": False, "generation_config": {"transcription_config": config},
                "input": [{"type": "audio", "mime_type": "audio/wav", "data": base64.b64encode(to_wav(audio)).decode("ascii")}]}
        return self.send(len(audio) / RATE, URL, json.dumps(body).encode("utf-8"),
                         {"Content-Type": "application/json", "x-goog-api-key": key})[0]

    def transcribe(self, audio, language, terms):
        codes = [LOCALES[c] for c in ([language] if language else S.listen_languages) if c in LOCALES]
        terms = list(terms)[:MAX_TERMS]
        if terms and self.terms_or_times:
            data = self._ask(audio, codes, terms, False)
        else:
            try:
                data = self._ask(audio, codes, terms, True)
            except Refusal as e:
                if e.kind != BAD or not terms:
                    raise
                data = self._ask(audio, codes, terms, False)    # термины важнее времени слов
                self.terms_or_times = True
        text, words, langs = "", [], []
        for step in data.get("steps") or []:
            for part in step.get("content") or []:
                text += part.get("text") or ""
                for w in part.get("annotations") or []:
                    if w.get("type") != "word_info":
                        continue
                    langs += [w["language_code"]] if w.get("language_code") else []
                    a, b = seconds_of(w.get("start_offset")), seconds_of(w.get("end_offset"))
                    if a is not None and b is not None and w.get("text"):
                        words.append((a, b, w["text"]))
        text = text or data.get("output_text") or ""
        lang = max(set(langs), key=langs.count).split("-")[0].lower() if langs else ""
        return words_to_segments(words, text) or [(0, len(audio) / RATE, text)], language or lang


GoogleLive.LOCALES = LOCALES
service = Google()
