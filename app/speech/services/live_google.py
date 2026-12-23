# -*- coding: utf-8 -*-
"""Google Gemini Transcribe Live: ai.google.dev/gemini-api/docs/live-api/live-transcribe"""

import base64
import json

from .live_base import LiveStream


class GoogleLive(LiveStream):
    MODEL = "gemini-transcribe-live-1"
    URL = "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
    LOCALES = {}                        # мова з країною - таблиця звичайного сервісу (google.py)

    def address(self):
        return self.URL, {"x-goog-api-key": self.key}       # у заголовку, а не в адресі: адреси потрапляють у журнали

    def hello(self):
        codes = [self.LOCALES[c] for c in self.langs if c in self.LOCALES]
        return [json.dumps({"setup": {
            "model": f"models/{self.MODEL}",
            "generationConfig": {"responseModalities": ["TEXT"]},
            # паузу викладача кінцем не вважати: початок і кінець запитання надсилаємо самі
            "realtimeInputConfig": {"automaticActivityDetection": {"disabled": True}},
            "inputAudioTranscription": {"languageCodes": codes if len(codes) == len(self.langs) else [],
                                        "customVocabulary": self.terms[:1000]}}}, ensure_ascii=False)]

    def packet(self, pcm):
        return json.dumps({"realtimeInput": {"audio": {"data": base64.b64encode(pcm).decode(), "mimeType": "audio/pcm;rate=16000"}}})

    def end(self):
        return json.dumps({"realtimeInput": {"activityEnd": {}}})

    def parse(self, msg):
        if "error" in msg:
            text = str((msg["error"] or {}).get("message") or msg["error"])
            raise self.refusal(self.closed_status(0, text), text)
        if "setupComplete" in msg:
            self.ws.send(json.dumps({"realtimeInput": {"activityStart": {}}}))
            self.set_ready()
        got = msg.get("serverContent") or {}
        interim, final = got.get("interimInputTranscription"), got.get("inputTranscription")
        if interim:
            self.partial = interim.get("text") or ""
        if final:
            self.partial = ""
            if final.get("text"):
                self.parts.append(final["text"])
        for x in (interim, final):
            if x and x.get("languageCode"):
                self.lang = x["languageCode"].split("-")[0]
        if got.get("turnComplete") or got.get("generationComplete") and self.parts:
            self.done = True
