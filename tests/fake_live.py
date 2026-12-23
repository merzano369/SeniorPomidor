# -*- coding: utf-8 -*-
"""Підставні сервіси розпізнавання наживо для test_overlay.py: сервер WebSocket, який говорить форматами Google, ElevenLabs і
Deepgram, та «звук комп'ютера», який грає за (прискореним) годинником."""

import base64
import json
import threading
import time
from urllib.parse import parse_qs, urlsplit

import numpy as np

RATE = 16000


class FakeLive:
    """say[сервіс] - фрази, які сервіс «чує»; plan[сервіс] - як поводиться: "" - добре, "status:401", "slow" (не готовий),
    "drop:start" / "drop:middle" / "drop:commit", "quota", "late:5" (відповідь через 5 с), "early" (фрази готові до кінця)."""

    def __init__(self):
        from websockets.sync.server import serve
        self.say = {"google": ["Що таке", "нормалізація?"], "elevenlabs": ["Що таке індекс?"], "deepgram": ["Що таке", "ключ?"]}
        self.plan, self.calls = {}, []
        self.resets = 0             # коли поновиться місячний ліміт ElevenLabs; 0 - ключ не має дозволу питати
        self.srv = serve(self._talk, "127.0.0.1", 0, process_request=self._door)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"ws://127.0.0.1:{self.srv.socket.getsockname()[1]}/"

    def used(self):
        return [c["id"] for c in self.calls]

    def close(self):
        self.srv.shutdown()

    def _door(self, ws, request):
        sid, plan = self._who(request.path)
        if sid == "subscription":
            return ws.respond(200, json.dumps({"next_character_count_reset_unix": self.resets})) if self.resets else ws.respond(401, "")
        if plan.startswith("status:"):
            self.calls.append({"id": sid, "audio": b"", "open": False, "path": request.path})
            return ws.respond(int(plan[7:]), "refused")

    def _who(self, path):
        sid = urlsplit(path).path.strip("/")
        return sid, self.plan.get(sid, "")

    def _talk(self, ws):
        sid, plan = self._who(ws.request.path)
        call = {"id": sid, "audio": b"", "open": True, "path": ws.request.path, "headers": dict(ws.request.headers.raw_items()),
                "commits": 0, "query": parse_qs(urlsplit(ws.request.path).query)}
        self.calls.append(call)
        try:
            getattr(self, "_" + sid)(ws, plan, call)
        except Exception as e:
            call["error"] = repr(e)
        finally:
            call["open"] = False

    def _script(self, ws, plan, call, final):
        """Спільна поведінка на кожен шматочок звуку. → True - обірвати."""
        secs = len(call["audio"]) / 2 / RATE
        if plan == "drop:start" or plan == "drop:middle" and secs >= 1.0:
            ws.close(1011, "internal error")
            return True
        if plan == "early" and not call.get("said") and secs >= 0.5:
            call["said"] = True
            for t in self.say[call["id"]]:
                final(t)
        return False

    @staticmethod
    def _late(plan):
        if plan.startswith("late:"):
            time.sleep(float(plan[5:]))

    def _google(self, ws, plan, call):
        call["setup"] = json.loads(ws.recv())["setup"]
        if plan == "slow":
            time.sleep(8)
        if plan == "quota":
            return ws.close(1011, "You exceeded your current quota")
        ws.send(json.dumps({"setupComplete": {}}).encode())     # Google шле JSON двійковими повідомленнями

        def out(**k):
            ws.send(json.dumps({"serverContent": k}).encode())

        def final(t):
            out(inputTranscription={"text": t, "languageCode": "uk-UA"})
        for raw in ws:
            m = json.loads(raw)["realtimeInput"]
            if "activityStart" in m:
                call["started"] = True
            elif "audio" in m:
                call["audio"] += base64.b64decode(m["audio"]["data"])
                if self._script(ws, plan, call, final):
                    return
                if self.say["google"] and not call.get("said"):
                    out(interimInputTranscription={"text": self.say["google"][0]})
            elif "activityEnd" in m:
                if plan == "drop:commit":
                    return ws.close(1011, "internal error")
                self._late(plan)
                if not call.get("said"):
                    for t in self.say["google"]:
                        final(t)
                out(turnComplete=True)

    def _elevenlabs(self, ws, plan, call):
        if plan == "quota":
            ws.send(json.dumps({"message_type": "quota_exceeded", "error": "You have exceeded your usage quota"}))
            return
        if plan == "slow":
            time.sleep(8)
        ws.send(json.dumps({"message_type": "session_started", "session_id": "x", "config": {}}))
        for raw in ws:
            m = json.loads(raw)
            call["audio"] += base64.b64decode(m["audio_base_64"])
            if self._script(ws, plan, call, lambda t: None):
                return
            if m["commit"]:
                if plan == "drop:commit":
                    return ws.close(1011, "")
                self._late(plan)
                call["commits"] += 1
                text = self.say["elevenlabs"][min(call["commits"], len(self.say["elevenlabs"])) - 1] if self.say["elevenlabs"] else ""
                ws.send(json.dumps({"message_type": "committed_transcript", "text": text}))
            else:
                ws.send(json.dumps({"message_type": "partial_transcript", "text": "Що…", "language_code": "uk"}))

    def _deepgram(self, ws, plan, call):
        def result(t, final=True, end=False):
            ws.send(json.dumps({"type": "Results", "is_final": final, "from_finalize": end,
                                "channel": {"alternatives": [{"transcript": t, "languages": ["uk"]}]}}))
        for raw in ws:
            if isinstance(raw, bytes):
                call["audio"] += raw
                if self._script(ws, plan, call, result):
                    return
            elif json.loads(raw)["type"] == "CloseStream":
                if plan == "drop:commit":
                    return ws.close(1011, "")
                self._late(plan)
                if not call.get("said"):
                    for t in self.say["deepgram"]:
                        result(t)
                ws.send(json.dumps({"type": "Metadata", "duration": 1.0}))
                return


class FakePlayer:
    """Замість SystemAudio: пристрої devices {ім'я: функція(масив часу) -> звук} грають за годинником self.now(), який іде у
    speed разів швидше. Де функція повертає None, Windows не надсилає нічого."""

    CHUNK = 0.05

    def __init__(self, devices, speed=1.0, rate=48000):
        self.devices_, self.speed, self.rate = devices, speed, rate
        self.t0 = time.time()

    def now(self):
        return self.t0 + (time.time() - self.t0) * self.speed

    def _chunks(self, name, after, until):
        n = max(0, int((after - self.t0) / self.CHUNK) - 1)
        while True:
            start = self.t0 + n * self.CHUNK
            end = start + self.CHUNK
            if end > until:
                return
            if end > after:
                t = start - self.t0 + np.arange(int(self.CHUNK * self.rate)) / self.rate
                a = self.devices_[name](t)
                if a is not None:
                    yield end, a.astype(np.float32)
            n += 1

    def loudest(self, t0, t1, level=1e-3):
        best, out = level, None
        for name in self.devices_:
            loud = max((float(np.sqrt(np.mean(a * a))) for _, a in self._chunks(name, t0, min(t1, self.now()))), default=0.0)
            if loud > best:
                best, out = loud, (name, self.rate)
        return out

    def since(self, name, rate, after):
        return list(self._chunks(name, after, self.now()))
