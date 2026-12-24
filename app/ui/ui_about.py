# -*- coding: utf-8 -*-
"""«Про що мова?»: пояснення останніх хвилин пари простими словами. Працює в потоці логіки, вікно отримує події "pair" (about…).

Натиснули - хвіст пари розпізнається поза чергою (lecture_stt.tail), далі та сама модель, що й для F7, але своїм процесом: F7 ні на
що не чекає і нічого не перериває. Процес живе від першого натискання до кінця пари; після кожної відповіді стартує заново, щоб
старі пояснення не потрапляли в нові - попереднє, якщо воно свіже, йде в самому запиті."""

import os
import threading
import time

from ..ai import antigravity, providers
from ..ai.claude import ClaudeSession, api_ask, explain_error
from ..ai.prompts import about_prompt, about_request
from ..config import S, WORKDIR
from ..db import memory
from ..phrase import Phrase, phrase

MINUTES = 3                     # за скільки останніх хвилин пояснення
TAIL_WAIT = 6.0                 # довше на хвіст не чекаємо, с
FRESH = 15_000                  # бракує не більше - текст свіжий, мс
OLD_MINUTES = 5                 # старішого тексту не пояснюємо
REMEMBER = 15 * 60              # попереднє пояснення додається, якщо воно не старіше, с
SEND_EVERY = 0.1                # як часто відповідь, яка друкується, йде у вікно, с

NOT_YET = "Ещё не расшифровано, попробуй через минуту"
SILENCE = "Последние 3 минуты никто не говорил"


def clock(secs):
    """12:05, 1:02:05 - як у вікні."""
    h, m, s = secs // 3600, secs // 60 % 60, secs % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


class About:
    def __init__(self, app, pair):
        self.app, self.pair = app, pair
        self.session = self.config = None       # постійний Claude Code; з якими налаштуваннями його запущено
        self.cancel = threading.Event()         # для відповідей через ключ: зупинити
        self.rid = 0                            # номер пояснення: відповіді на попередні зайві
        self.busy = False
        self.last = None                        # (коли, текст) - попереднє пояснення цієї пари
        self.text, self.note, self.span = "", "", None

    def view(self):
        span = self.span and [x // 1000 for x in self.span]
        return {"about": [p for p in self.text.split("\n\n") if p.strip()], "aboutNote": self.note, "aboutSpan": span,
                "aboutFull": bool(span) and span[1] - span[0] >= MINUTES * 60 - 10}

    def _show(self):
        self.shown = time.monotonic()
        self.app.web.send("pair", self.view(), key="about")

    # ------------------------------------------------------------ натиснули
    def start(self):
        app = self.app
        if self.busy:
            return
        if not app.connected:
            app.toast("Не настроено подключение к ИИ: настройки → «Модели ИИ»", "warn")
            return
        tail = self.pair.hear()
        if tail is None:
            return
        self.busy, self.pressed = True, time.monotonic()
        self.rid += 1
        self.text, self.note, self.span = "", phrase("Дослушиваю последние секунды…"), None
        self._show()
        if app.remembers:
            self._warm()                        # запускається, поки розпізнається хвіст
        rid = self.rid

        def wait():
            tail.ready.wait(TAIL_WAIT)
            app.ui_q.put(("call", lambda: self._have_tail(rid, tail)))
        threading.Thread(target=wait, daemon=True, name="about-tail").start()

    def _have_tail(self, rid, tail):
        if rid != self.rid:
            return
        lecture_id, until = tail.lecture_id, tail.until_ms
        self.waited = time.monotonic() - self.pressed
        try:
            late = until - self.pair.stt.recent(lecture_id, until, OLD_MINUTES).to_ms
            if late == until:                   # нічого не розшифровано або воно застаре
                return self._stop(phrase(NOT_YET))
            got = self.pair.stt.recent(lecture_id, until, MINUTES + late / 60_000)
        except memory.LectureError as e:
            return self._stop(e.args[0])
        if not got.text:
            return self._stop(phrase(SILENCE if late <= FRESH and not got.holes else NOT_YET))
        self.lecture_id, self.range = lecture_id, (got.from_ms, got.to_ms)
        self.late = phrase("Расшифровано до {time}", time=clock(got.to_ms // 1000)) if late > FRESH else ""
        self.note = phrase("Думаю…")
        self._show()
        old = self.last[1] if self.last and time.time() - self.last[0] < REMEMBER else ""
        self._ask(about_request(self.pair.subject, got.text, old))

    # ------------------------------------------------------------ модель
    def put(self, msg):
        """Відповідь ІІ - з його потоку, тими самими повідомленнями, що й для вікна (ui_q)."""
        self.app.ui_q.put(("call", lambda: self._on(*msg)))

    def _ask(self, request):
        app, content = self.app, [{"type": "text", "text": request}]
        if app.remembers:
            self._warm()
            self.session.send(self.rid, content)
            return
        self.cancel, messages = threading.Event(), [{"role": "user", "content": content}]
        if app.provider:
            job = providers.provider_ask, (self, app.provider, self.rid, app.provider["listen_model"], about_prompt(), messages, self.cancel)
        else:
            job = api_ask, (self, app.client, self.rid, about_prompt(), messages, self.cancel)
        threading.Thread(target=job[0], args=job[1], daemon=True, name="about-ask").start()

    def _warm(self):
        """Запущений Claude Code або Antigravity з теперішніми налаштуваннями."""
        prompt = about_prompt()
        if self.app.agy:
            self.session = antigravity.session(self.session, self, self.app.agy, "about", prompt, S.agy_listen_model, S.agy_listen_effort,
                                               float("inf"))
            self.config = None
            return
        config = self.app.cli, S.listen_model, S.listen_effort, prompt
        if self.session and config != self.config:
            self.session.stop()
            self.session = None
        if self.session is None:
            path = os.path.join(WORKDIR, "about_prompt.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write(prompt)
            self.config = config
            self.session = ClaudeSession(self, self.app.cli, path, S.listen_model, S.listen_effort, float("inf"))
        if not self.session.alive():
            self.session.start()

    def _on(self, kind, rid, value=None):
        if rid != self.rid or not self.busy:
            return
        if kind == "delta":
            if not self.text:
                self.first = time.monotonic() - self.pressed
                self.span, self.note = self.range, self.late
            self.text += value
            if time.monotonic() - self.shown > SEND_EVERY:
                self._show()
        elif kind == "done" and self.text.strip():
            self._done()
        else:
            print("[о чём речь] не вышло:", kind, value or "")
            why = value if self.app.agy else (providers.explain(str(value)) if self.app.provider else "") or explain_error(value) or value
            self._stop(phrase("Не получилось объяснить: {err}", err=why if isinstance(why, Phrase) else phrase(why)) if value else
                       phrase("Не получилось объяснить, попробуй ещё раз"))

    def _done(self):
        self.busy, self.text = False, self.text.strip()
        self.last = time.time(), self.text
        self._show()
        print(f"[о чём речь] хвост {self.waited:.1f} с, первое слово {self.first:.1f} с, всё {time.monotonic() - self.pressed:.1f} с, "
              f"{len(self.text)} знаков")
        try:
            memory.save_explanation(self.lecture_id, *self.range, self.text)
        except memory.LectureError as e:
            print("[память лекций]", e)
        if self.session:
            self.session.restart()

    def _stop(self, why):
        """Пояснення не буде; why - що сказати (phrase)."""
        self.busy, self.text, self.note, self.span = False, "", why, None
        self._show()

    def close(self):
        """Пара завершена або програма закривається: з екрана - геть, процес - закрити. Збережене лишається в базі."""
        self.rid += 1
        self.busy, self.last = False, None
        self.cancel.set()
        if self.session:
            self.session.stop()
            self.session = None
        self.text, self.note, self.span = "", "", None
        self._show()
