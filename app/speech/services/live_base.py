# -*- coding: utf-8 -*-
"""Спільне для сервісів розпізнавання наживо: одне з'єднання WebSocket на одне запитання F7.

Сервіс описує лише свій формат (address, hello, packet, end, parse), а з'єднання, потоки й відмови - тут. Керує цим
app/speech/live.py: push(звук) поки людина говорить, finish() після другого натискання, close() - одразу закрити."""

import json
import queue
import ssl
import threading
import time

from ...phrase import phrase
from .base import BAD, KEY, LIMIT, MONEY, NET, Refusal

OPEN_TIMEOUT = 3.0          # з'єднання не готове за стільки секунд - відмова
AUDIO, END = "audio", "end"
STATUS = {401: KEY, 403: KEY, 402: MONEY, 429: LIMIT, 400: BAD, 404: BAD}

_ssl = None


class LiveStream:
    """Одне запитання. Сервіс заповнює parts (остаточні фрази за порядком), partial (фраза, яка ще міняється), lang, ready і done."""

    MODEL = URL = ""

    def __init__(self, service, langs=(), terms=()):
        self.service, self.key = service, service.checked_keys()[0]
        self.langs, self.terms = list(langs), list(terms)       # langs: одна - мова відома, кілька - вибрати з них
        self.changed = lambda: None
        self.ready = self.done = self.closed = False
        self.error = None
        self.parts, self.partial, self.lang = [], "", ""
        self.sent = self.counted = 0    # скільки семплів звуку надіслано; скільки з них уже враховано в ліміті
        self.started = time.monotonic()
        self.ws = None
        self._out = queue.Queue()
        self._ready_ev = threading.Event()

    # --- формат сервісу
    def address(self):
        """(адреса, заголовки)"""
        raise NotImplementedError

    def hello(self):
        """Повідомлення одразу після з'єднання."""
        return []

    def packet(self, pcm):
        """Повідомлення (одне або кілька) зі шматочком звуку: байти int16."""
        raise NotImplementedError

    def end(self):
        """Повідомлення, після яких сервіс віддає остаточний текст."""
        raise NotImplementedError

    def parse(self, msg):
        """Розібрати повідомлення сервісу. Відмова - Refusal."""
        raise NotImplementedError

    # --- з'єднання
    @property
    def text(self):
        return " ".join(p.strip() for p in self.parts if p.strip())

    @property
    def preview(self):
        """Усе почуте разом із фразою, яка ще міняється."""
        return " ".join(x for x in (self.text, self.partial.strip()) if x)

    def start(self):
        threading.Thread(target=self._run, daemon=True, name=f"live-{self.service.id}").start()

    def push(self, pcm):
        self._out.put((AUDIO, pcm))

    def finish(self):
        self._out.put((END, None))

    def close(self):
        """Закрити одразу, не чекаючи відповіді: далі нічого не надсилається."""
        if self.closed:
            return
        self.closed = True
        self._ready_ev.set()
        self._out.put((None, None))
        ws = self.ws
        if ws is not None:              # прощання із сервером може тривати секунду - не тримаємо того, хто закриває
            threading.Thread(target=self._close_ws, args=(ws,), daemon=True).start()

    @staticmethod
    def _close_ws(ws):
        try:
            ws.close()
        except Exception:
            pass

    def set_ready(self):
        self.ready = True
        self._ready_ev.set()

    def _fail(self, e):
        if self.closed or self.done or self.error:
            return
        self.error = e if isinstance(e, Refusal) else self._explain(e)
        self.changed()

    def refusal(self, status, said):
        """Відмова за кодом відповіді та словами сервісу; особливості розбирає сам сервіс (Service.refusal)."""
        kind, until = self.service.refusal(status, said) or (STATUS.get(status, NET), 0)
        return Refusal(kind, self.service.clean(f"{status} {said}"), until)

    def _explain(self, e):
        from websockets.exceptions import ConnectionClosed, InvalidStatus
        if isinstance(e, InvalidStatus):
            return self.refusal(e.response.status_code, (e.response.body or b"").decode("utf-8", "replace"))
        if isinstance(e, ConnectionClosed):
            code, said = (e.rcvd.code, e.rcvd.reason) if e.rcvd else (1006, "")
            return self.refusal(self.closed_status(code, said), f"{code} {said}")
        return Refusal(NET, phrase("нет связи"))

    @staticmethod
    def closed_status(code, said):
        """Код закриття WebSocket (один на різні причини) і слова сервісу → код, яким він відмовив би на звичайний запит."""
        low = said.lower()
        if any(w in low for w in ("quota", "resource_exhausted", "resource exhausted", "rate limit", "too many", "credit")):
            return 429
        if any(w in low for w in ("api key", "api_key", "unauthenticated", "permission")):
            return 401
        return 400 if code == 1007 else 503

    def _run(self):
        global _ssl
        sender = threading.Thread(target=self._send, daemon=True, name=f"live-{self.service.id}-send")
        try:
            if self.closed:
                return
            from websockets.sync.client import connect
            url, headers = self.address()
            if _ssl is None and url.startswith("wss:"):
                _ssl = ssl.create_default_context()
            with connect(url, additional_headers=headers, user_agent_header="SeniorPomidor", compression=None,
                         ssl=_ssl if url.startswith("wss:") else None, open_timeout=OPEN_TIMEOUT, close_timeout=1) as ws:
                self.ws = ws
                if self.closed:         # скасували, поки відкривалося
                    return
                for m in self.hello():
                    ws.send(m)
                sender.start()
                for raw in ws:
                    if self.closed:
                        break
                    msg = json.loads(raw)
                    if isinstance(msg, dict):
                        self.parse(msg)
                        self.changed()
                    if self.done:
                        break
            if not self.done:
                raise Refusal(NET, phrase("сервис закрыл соединение"))
        except Exception as e:
            self._fail(e)
        finally:
            self.close()

    def _send(self):
        self._ready_ev.wait()
        try:
            while not self.closed:
                kind, pcm = self._out.get()
                if self.closed or kind is None:
                    return
                messages = self.packet(pcm) if kind == AUDIO else self.end()
                for m in messages if isinstance(messages, list) else [messages]:
                    self.ws.send(m)
                if kind == AUDIO:
                    self.sent += len(pcm) // 2
        except Exception as e:
            time.sleep(0.2)             # причину обриву точніше знає потік приймання
            self._fail(e)
