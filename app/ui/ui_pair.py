# -*- coding: utf-8 -*-
"""Розділ «Пара» в головному вікні: кнопки запису й те, що вікно про нього показує (поля й дії - на початку web/pair.js).
Сам запис - app/speech/recorder.py. Усе тут працює в потоці логіки; Recorder повідомляє про себе через ui_q."""

from ..config import S
from ..db import memory
from ..phrase import phrase
from ..speech import recorder, stt
from ..speech.audio import clean_loopback_name

NOT_YET = "Чтобы ответить, о чём речь, нужна расшифровка записи, а делать её программа пока не умеет. Сам звук записывается."
STOP_WAIT = 12                  # скільки чекати на виході, поки допишеться останній шматок, с


class PairControl:
    def __init__(self, app):
        self.app = app
        self.rec = None                         # Recorder; None - пари зараз немає
        self.state = None                       # останнє, що він повідомив
        self.asked = 0                          # про яку зупинку вже показано вікно
        self.subject = ""
        self.names = []
        self.checked = False                    # чи питали про пару, яку обірвав збій

    @property
    def live(self):
        return self.rec is not None

    def moment(self):
        """(номер пари, мить) для запитання, поставленого під час запису; інакше (None, None)."""
        rec = self.rec
        return (rec.lecture_id, rec.at_ms()) if rec and rec.recording else (None, None)

    def act(self, action, value=None):
        """Натиснута кнопка -> чи вона звідси."""
        if action in ("pause", "resume", "finish", "silence_ok"):
            if self.rec:
                self.rec.command(action)
        elif action == "start":
            self.start(force=value == "force")
        elif action == "subject":
            self.set_subject(value)
        elif action == "about":
            self.app.web.send("notice", {"text": phrase(NOT_YET)})
        elif action == "quit":
            self.stop("finish")
            self.app.leave(value)
        else:
            return False
        return True

    # ------------------------------------------------------------ початок і кінець
    def start(self, force=False):
        app = self.app
        if self.rec:
            return
        if app.sysaudio.state == "error":
            app.toast(phrase("Звук компьютера: {err}", err=app.sysaudio.error), "warn")
            app.sysaudio.refresh_if_stale()
            return
        try:
            free = recorder.free_space()
            if free < recorder.WARN_FREE and not force:
                app.web.send("ask_space", {"text": phrase("На диске осталось мало места: {size}. Одна пара занимает примерно 180 МБ.",
                                                          size=stt.fmt_size(free))})
                return
            rec = self._recorder(memory.start_lecture(memory.add_subject(self.subject) if self.subject else None))
        except (memory.LectureError, OSError) as e:
            app.toast(phrase("Запись не началась: {err}", err=e), "warn")
            return
        if app.sys_paused:
            app.listen_toggle()
        self._run(rec)
        rec.command("resume")
        print("[запис пари] почато, пара", rec.lecture_id)

    def _recorder(self, lecture_id):
        def told(state):
            self.app.ui_q.put(("call", lambda: self._on_state(rec, state)))
        rec = recorder.Recorder(self.app.sysaudio, lecture_id, told)
        return rec

    def _run(self, rec):
        self.rec, self.state, self.asked = rec, rec.state(), 0
        self.show()
        rec.start()

    def stop(self, how):
        """Дочекатися, поки запис закриється: finish - пару завершено, leave - продовжимо після запуску. З будь-якого потоку."""
        rec, self.rec = self.rec, None
        if rec:
            rec.command(how)
            rec.join(STOP_WAIT)

    def _on_state(self, rec, state):
        if rec is not self.rec:
            return
        self.state = state
        if state["over"]:
            self.rec, self.subject = None, ""
            if self.app.sys_paused:             # пристрої були відкриті лише заради запису
                self.app.close_sound()
            self.show()
            self.app._send_past()
            if state["note"]:
                self.app.toast(state["note"], "warn")
            return
        self.show()
        if state["ask"] and state["ask"] != self.asked:
            self.asked = state["ask"]
            self._ask()

    def _ask(self):
        """Запис став сам: окреме вікно з «Продолжить» і «Завершить пару»."""
        self.app.show()
        self.app._expand_for_answer()
        self.app.web.send("pair_ask", {"text": self.state["note"]})

    # ------------------------------------------------------------ вікно
    def page_ready(self):
        """Сторінка завантажилася; уперше - ще й перевірити, чи не обірвав попередній запис збій."""
        self._load_names()
        if not self.checked:
            self.checked = True
            self._offer_unfinished()
        self.show()
        if self.rec and self.asked:
            self._ask()

    def show(self):
        if not self.rec:
            data = {"stage": "before", "secs": 0, "paused": False, "silent": 0, "note": "", "doc": None}
        else:
            st = self.state
            data = {"stage": "live", "done": 0, "about": [], "lines": [], **{k: st[k] for k in ("secs", "paused", "silent", "note")},
                    "device": st["device"] or S.listen_device or clean_loopback_name(self.app.sysaudio.default_name)}
        self.app.web.send("pair", {**data, "subject": self.subject, "subjects": self.names})

    def _load_names(self):
        try:
            self.names = [s["name"] for s in memory.subjects()]
        except memory.LectureError as e:
            print("[память лекций]", e)

    def set_subject(self, name):
        """Вибраний або щойно вписаний предмет. У базу новий потрапляє лише разом із парою: описка не лишиться у списку."""
        name = " ".join(str(name or "").split())
        if not name:
            return
        self.subject = next((n for n in self.names if n.casefold() == name.casefold()), name)
        if self.subject not in self.names:
            self.names = sorted([*self.names, self.subject], key=str.casefold)
        if self.rec:
            try:
                memory.set_subject(self.rec.lecture_id, memory.add_subject(self.subject))
            except memory.LectureError as e:
                self.app.toast(e.args[0], "warn")
        self.show()

    def _offer_unfinished(self):
        """Програму закрив збій (або вихід без завершення): записане на місці, пара чекає на «Продолжить» чи «Завершить»."""
        try:
            lost = memory.unfinished_lectures()
            for x in lost:
                recorder.recover(x["id"])
            for x in lost[1:]:                  # продовжити можна лише останню
                memory.finish_lecture(x["id"])
            if not lost:
                return
            rec = self._recorder(lost[0]["id"])
        except (memory.LectureError, OSError) as e:
            print("[запис пари] незавершена пара:", e)
            return
        self.subject = lost[0]["subject"] or ""
        rec.stopped(phrase("Программа закрылась посреди записи пары. Всё записанное на месте."), ask=True)
        self._run(rec)
