# -*- coding: utf-8 -*-
"""ElevenLabs Scribe v3 Live, лише наживо: elevenlabs.io/docs/api-reference/speech-to-text/v-1-speech-to-text-realtime

Звук довший за ~36 с сервіс завершує сам, хоч посеред слова. Щоб цього не було, довге запитання ділимо самі: після
SPLIT_FROM секунд - на першому тихому місці. Скільки завершень надіслано, стільки фраз і чекаємо."""

import base64
import json
import urllib.request
from urllib.parse import urlencode

import numpy as np

from ...ai import providers
from . import usage
from .base import BAD, KEY, LIMIT, NET, RATE, Refusal, Service
from .live_base import LiveStream
from .usage import DAY, MONTH, Limit

SUBSCRIPTION = "https://api.elevenlabs.io/v1/user/subscription"
SPLIT_FROM, SPLIT_AT = 20.0, 33.0       # с: ділити на тихому місці; ділити вже де є
QUIET = 0.15                            # тихо - гучність менша за таку частку найгучнішого
KINDS = {"auth_error": KEY, "unaccepted_terms": KEY, "quota_exceeded": LIMIT, "rate_limited": LIMIT, "resource_exhausted": NET,
         "queue_overflow": NET, "commit_throttled": NET, "invalid_request": BAD, "input_error": BAD, "chunk_size_exceeded": BAD,
         "error": NET, "transcriber_error": NET, "session_time_limit_exceeded": NET, "insufficient_audio_activity": NET}


class ElevenLabsLive(LiveStream):
    MODEL = "scribe_v3_live"
    URL = "wss://api.elevenlabs.io/v1/speech-to-text/realtime"

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.commits = self.got = 0     # завершень надіслано і фраз отримано
        self.ending = False
        self.since, self.loud = 0.0, 0.0        # секунд від останнього завершення; найгучніше місце

    def address(self):
        # підказки термінів (keyterms) тут коштують +20% до витрати, а ліміт і так маленький - не передаємо
        q = [("model_id", self.MODEL), ("audio_format", f"pcm_{RATE}"), ("commit_strategy", "manual"),
             ("include_language_detection", "true")]
        if len(self.langs) == 1:
            q.append(("language_code", self.langs[0]))
        else:
            q += [("secondary_languages", c) for c in self.langs]
        return self.URL + "?" + urlencode(q), {"xi-api-key": self.key}

    @staticmethod
    def _chunk(pcm, commit=False):
        return json.dumps({"message_type": "input_audio_chunk", "audio_base_64": base64.b64encode(pcm).decode(),
                           "commit": commit, "sample_rate": RATE})

    def packet(self, pcm):
        a = np.frombuffer(pcm, "<i2").astype(np.float32)
        level = float(np.sqrt(np.mean(a * a))) if len(a) else 0.0
        self.loud = max(self.loud, level)
        self.since += len(a) / RATE
        split = self.since >= SPLIT_AT or self.since >= SPLIT_FROM and level < self.loud * QUIET
        if split:
            self.commits, self.since = self.commits + 1, 0.0
        return self._chunk(pcm, commit=split)

    def end(self):
        self.commits += 1
        self.ending = True
        return self._chunk(b"", commit=True)

    def parse(self, msg):
        kind = msg.get("message_type")
        if kind == "session_started":
            self.set_ready()
        elif kind == "partial_transcript":
            self.partial = msg.get("text") or ""
            self.lang = msg.get("language_code") or self.lang
        elif kind == "committed_transcript":
            self.partial = ""
            self.got += 1
            self.parts.append(msg.get("text") or "")
        elif kind == "commit_throttled" and self.ending and self.got == self.commits - 1:
            self.got += 1               # після попереднього завершення нового звуку майже не було - решта вже є
        elif kind in KINDS:
            until = 0
            if kind == "quota_exceeded":        # місячний ліміт: до дня поновлення, а невідомий - ще раз завтра
                until = usage.known(self.service).get("resets", 0)
                until = until if until > usage.clock() else usage.clock() + DAY
            raise Refusal(KINDS[kind], self.service.clean(f"{kind} {msg.get('error') or ''}"), until)
        if self.ending and self.got >= self.commits:
            self.done = True


class ElevenLabs(Service):
    id = "elevenlabs"
    title = "ElevenLabs"
    about = "Scribe v3 Live, только для вопросов, пока человек говорит"
    keys = (("elevenlabs", "Ключ ElevenLabs"),)
    url = "https://elevenlabs.io/app/settings/api-keys"
    live, live_only = ElevenLabsLive, True
    keep = 32 * DAY                     # ліміт місячний
    _asked = 0.0

    def model(self):
        return ElevenLabsLive.MODEL

    def limits(self, known):
        """2,5 години на місяць. Дня поновлення не знаємо - не рахуємо, віримо відмові сервісу."""
        return (Limit("seconds", 2.5 * 3600, MONTH, ends=known["resets"]),) if known.get("resets") else ()

    def learn(self):
        """Дізнатися в сервісу, коли поновиться ліміт (раз на місяць). Ключ може не мати на це дозволу - питаємо
        не частіше ніж раз на добу."""
        now = usage.clock()
        if usage.known(self).get("resets", 0) > now or abs(now - self._asked) < DAY:
            return
        self._asked = now
        req = urllib.request.Request(SUBSCRIPTION, headers={"User-Agent": "SeniorPomidor", "xi-api-key": self.checked_keys()[0]})
        try:
            with providers.open_url(req, 10) as resp:
                resets = json.loads(resp.read().decode("utf-8", "replace")).get("next_character_count_reset_unix")
            if resets:
                usage.learn(self, resets=float(resets))
        except (providers.ProviderError, OSError, ValueError, AttributeError, TypeError) as e:
            print("[распознавание] ElevenLabs не сказал, когда обновится лимит:", self.clean(str(e)))

    def transcribe(self, audio, language, terms):
        """Окремого розпізнавання запису цілком тут немає: запис програється у з'єднання наживо без пауз."""
        from ..live import play
        text, lang, _ = play(self, audio, [language] if language else [], terms, pace=0)
        self.learn()
        return [(0, len(audio) / RATE, text)], lang


service = ElevenLabs()
