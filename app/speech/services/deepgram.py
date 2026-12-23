# -*- coding: utf-8 -*-
"""Deepgram Nova-3 (запись целиком). https://developers.deepgram.com/reference/speech-to-text/listen-pre-recorded

mip_opt_out — звук не остаётся у Deepgram для обучения; redact_usage — термины не видны в его статистике."""

import urllib.parse

from ...config import S
from .live_deepgram import DeepgramLive
from .base import RATE, Service, cut_prompt, to_wav

URL = "https://api.deepgram.com/v1/listen"
MAX_TERMS, TERMS_TOKENS = 100, 400          # предел Deepgram — 500 токенов на все термины
DETECTS = set("bg ca cs da de el en es et fi fr hi hu id it ja ko lt lv ms nl no pl pt ro ru sk sv th tr uk vi zh".split())


class Deepgram(Service):
    id = "deepgram"
    title = "Deepgram"
    about = "Nova-3, разовый кредит $200 вместо лимита"
    keys = (("deepgram", "Ключ Deepgram"),)
    url = "https://console.deepgram.com"
    live = DeepgramLive

    def model(self):
        return "nova-3"

    def transcribe(self, audio, language, terms):
        key, = self.checked_keys()
        query = [("model", self.model()), ("mip_opt_out", "true"), ("redact_usage", "true"), ("punctuate", "true"),
                 ("utterances", "true")]
        if language:
            query.append(("language", language))
        else:
            query += [("detect_language", c) for c in S.listen_languages if c in DETECTS] or [("detect_language", "true")]
        some = cut_prompt(", ".join(t.replace(",", " ") for t in terms[:MAX_TERMS]), TERMS_TOKENS)
        query += [("keyterm", t) for t in some.split(", ") if t]
        data, _ = self.send(len(audio) / RATE, URL + "?" + urllib.parse.urlencode(query), to_wav(audio),
                            {"Content-Type": "audio/wav", "Authorization": f"Token {key}"})
        got = data.get("results") or {}
        channel = (got.get("channels") or [{}])[0]
        whole = (channel.get("alternatives") or [{}])[0].get("transcript") or ""
        segs = [(u.get("start") or 0, u.get("end") or 0, u["transcript"]) for u in got.get("utterances") or [] if u.get("transcript")]
        return segs or [(0, len(audio) / RATE, whole)], language or (channel.get("detected_language") or "").split("-")[0]


service = Deepgram()
