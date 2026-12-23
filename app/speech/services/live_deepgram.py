# -*- coding: utf-8 -*-
"""Deepgram Nova-3, потік: developers.deepgram.com/reference/speech-to-text/listen-streaming"""

import json
from urllib.parse import urlencode

from .base import RATE
from .live_base import LiveStream

TERMS = 40      # підказок термінів: межа сервісу - 500 токенів на всі


class DeepgramLive(LiveStream):
    MODEL = "nova-3"
    URL = "wss://api.deepgram.com/v1/listen"

    def address(self):
        q = [("model", self.MODEL), ("encoding", "linear16"), ("sample_rate", RATE), ("channels", 1), ("interim_results", "true"),
             ("punctuate", "true"), ("smart_format", "true"), ("endpointing", "false"),
             ("mip_opt_out", "true"), ("redact_usage", "true")]
        if len(self.langs) == 1:
            q.append(("language", self.langs[0]))
        else:
            q += [("language", "multi")] + [("language_hint", c) for c in self.langs]
        q += [("keyterm", t) for t in self.terms[:TERMS]]
        return self.URL + "?" + urlencode(q), {"Authorization": f"Token {self.key}"}

    def hello(self):
        self.set_ready()                # окремого «готово» сервіс не надсилає: з'єдналися - можна говорити
        return []

    def packet(self, pcm):
        return pcm

    def end(self):
        # Finalize лише дообробляє звук і про кінець каже не завжди; після CloseStream завжди приходить Metadata
        return [json.dumps({"type": "Finalize"}), json.dumps({"type": "CloseStream"})]

    def parse(self, msg):
        kind = msg.get("type")
        if kind == "Results":
            alt = ((msg.get("channel") or {}).get("alternatives") or [{}])[0]
            text = alt.get("transcript") or ""
            if msg.get("is_final"):
                self.parts.append(text)
                self.partial = ""
            else:
                self.partial = text
            if alt.get("languages"):
                self.lang = alt["languages"][0].split("-")[0]
            if msg.get("from_finalize"):
                self.done = True
        elif kind == "Metadata":
            self.done = True
        elif kind == "Error":
            text = str(msg.get("description") or msg.get("message") or kind)
            raise self.refusal(self.closed_status(0, text), text)
