# -*- coding: utf-8 -*-
"""Розділ «Пара» в головному вікні: кнопки запису й те, що вікно про нього показує (поля й дії - на початку web/pair.js).
Сам запис - app/speech/recorder.py, розшифровка - app/speech/lecture_stt.py, «Про що мова?» - ui_about.py, конспект - ui_note.py. Усе тут працює в потоці логіки; вони повідомляють про
себе через ui_q."""

import contextlib
import threading

from ..ai.prompts import lecture_context
from ..config import S
from ..db import memory
from ..phrase import phrase
from ..speech import lecture_stt, recorder, stt
from ..speech.audio import clean_loopback_name
from .ui_about import About, clock
from .ui_note import NoteControl

CONTEXT_MINUTES = 5             # скільки останніх хвилин пари отримує модель разом із запитанням F7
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
        self.stt = None                         # LectureTranscriber, з'являється разом із розпізнаванням F7
        self.about = About(app, self)
        self.note = NoteControl(app)            # черга конспектів
        self.text = None                        # розшифровка на екрані: {"id", "title", "lines"}
        self.draft = None                       # абзац, який саме виправляють: (пара, шматок, текст); на виході з програми зберігається
        self.all = False                        # список пар - увесь («Усі пари»), а не три останні

    @property
    def live(self):
        return self.rec is not None

    def moment(self):
        """(номер пари, мить) для запитання, поставленого під час запису; інакше (None, None)."""
        rec = self.rec
        return (rec.lecture_id, rec.at_ms()) if rec and rec.recording else (None, None)

    def hear(self, before=0.0):
        """Розпізнати поза чергою все сказане до цієї миті без останніх before секунд -> lecture_stt.Tail; пари немає - None."""
        if not self.rec or not self.stt:
            return None
        back = int(before * 1000) if self.rec.recording else 0
        return self.stt.tail(self.rec.lecture_id, max(0, self.rec.at_ms() - back))

    def context(self, tail):
        """Про що говорили перед запитанням F7 (tail - від hear) -> текст для моделі; нічого ще не розшифровано - "". Не чекає."""
        if not tail:
            return ""
        try:
            said = self.stt.recent(tail.lecture_id, tail.until_ms, CONTEXT_MINUTES).text
        except memory.LectureError as e:
            print("[память лекций]", e)
            return ""
        return lecture_context(self.subject, said) if said else ""

    def start_stt(self):
        """Розшифровка записаних пар - у тлі, від запуску програми."""
        app = self.app
        self.stt = lecture_stt.LectureTranscriber(
            app.listen_tr, app.listen_pause, live=lambda: self.moment()[0], ready=lambda: app.listen_model_state[0] in ("ready", "error"),
            tell=lambda what, lecture_id, value: app.ui_q.put(("call", lambda: self._on_text(what, lecture_id, value))))
        self.stt.start()

    def _on_text(self, what, lecture_id, value):
        if what == "notice":
            self.app.toast(value, "info")
        elif self.rec and self.rec.lecture_id == lecture_id:
            self._send_text()
        else:
            self.app._send_past()
            self.note.next()
            if self.text and self.text["id"] == lecture_id:
                self.show_transcript(lecture_id)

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
            self.about.start()
        elif action == "quit":
            if self.rec:
                self.note.add(self.rec.lecture_id, auto=True)
            self.stop("finish")
            self.app.leave(value)
        elif action == "model":
            self._download_model()
        elif action == "transcript":
            self.show_transcript(int(value or self.note.shown or self.app.note["lecture_id"]))
        elif action == "fix_text":
            self.fix_text(*value)
        elif action == "restore_text":
            self.fix_text(*value, None)
        elif action == "draft":
            self.draft = value and tuple(value)
        elif action == "text_note" and self.text:
            self.note.add(self.text["id"])
        elif action == "copy" and self.text:
            self._copy_text()
        elif action == "all":
            self.all = True
            self.show()
        elif action == "lecture_subject":
            self.change_subject(int(value[0]), value[1])
        elif action == "delete":
            self.delete(int(value))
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
        self._ask_model()

    def _recorder(self, lecture_id):
        def told(state):
            self.app.ui_q.put(("call", lambda: self._on_state(rec, state)))
        rec = recorder.Recorder(self.app.sysaudio, lecture_id, told)
        return rec

    def _run(self, rec):
        self.rec, self.state, self.asked, self.text, self.note.shown, self.all = rec, rec.state(), 0, None, None, False
        self.show()
        self._send_text()
        rec.start()
        self.note.add(rec.lecture_id, auto=True)        # уже тепер: збій програми після «Завершити» конспекту не загубить

    def stop(self, how):
        """Дочекатися, поки запис закриється: finish - пару завершено, leave - продовжимо після запуску. З будь-якого потоку."""
        rec, self.rec = self.rec, None
        draft, self.draft = self.draft, None
        if draft:
            try:
                memory.fix_transcript(int(draft[0]), int(draft[1]), str(draft[2]))
            except memory.LectureError as e:
                print("[память лекций] абзац не зберігся:", e)
        self.about.close()
        if rec:
            rec.command(how)
            rec.join(STOP_WAIT)

    def _on_state(self, rec, state):
        if rec is not self.rec:
            return
        self.state = state
        if state["over"]:
            self.rec, self.subject = None, ""
            self.about.close()
            if self.app.sys_paused:             # пристрої були відкриті лише заради запису
                self.app.close_sound()
            self.show()
            self.app._send_past()
            self.note.add(rec.lecture_id, auto=True)    # могли ввімкнути вже під час пари
            self.note.next()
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
        self.app.web.send("pair", self.about.view())
        self.note.shown = self.note.seen = None
        self.note.next()
        self.show()
        if self.rec and self.asked:
            self._ask()

    def show(self):
        if not self.rec:
            data = {"stage": "all" if self.all else "before", "secs": 0, "paused": False, "silent": 0, "note": "", "doc": None}
        else:
            st = self.state
            data = {"stage": "live", **{k: st[k] for k in ("secs", "paused", "silent", "note")},
                    "device": st["device"] or S.listen_device or clean_loopback_name(self.app.sysaudio.default_name)}
        self.app.web.send("pair", {**data, "subject": self.subject, "subjects": self.names})

    # ------------------------------------------------------------ розшифровка
    def _send_text(self):
        """Розшифровка пари, яка записується: абзаци й до якої секунди все розшифровано без пропусків."""
        try:
            lines, done = self._lines(self.rec.lecture_id)
        except memory.LectureError as e:
            print("[память лекций]", e)
            return
        self.app.web.send("pair", {"lines": lines, "done": done})

    @staticmethod
    def _lines(lecture_id):
        """-> (абзаци: один шматок - один абзац, секунда першого пропуску або кінця)."""
        chunks = memory.transcript(lecture_id)
        done = next((c["start_ms"] for c in chunks if c["text"] is None),
                    chunks[-1]["start_ms"] + chunks[-1]["duration_ms"] if chunks else 0)
        return [{"id": c["id"], "t": c["start_ms"] // 1000, "text": c["text"], "fixed": bool(c["fixed_by"])} for c in chunks if c["text"]], done // 1000

    def show_transcript(self, lecture_id):
        """Екран «Розшифровка» минулої пари; назад - ще раз «Пара»."""
        try:
            lecture, (lines, _) = memory.lecture(lecture_id), self._lines(lecture_id)
        except memory.LectureError as e:
            self.app.toast(e.args[0], "warn")
            return
        if not lecture or self.rec:
            return
        title = self.app.pair_title(lecture)
        self.text, self.app.note, self.note.shown = {"id": lecture_id, "title": title, "lines": lines}, None, None
        self.app.web.send("pair", {"stage": "text", "subject": lecture["subject"] or "", "secs": lecture["duration_ms"] // 1000,
                                   "doc": {"id": str(lecture_id), "title": title, "sections": []}, "lines": lines})

    def fix_text(self, lecture_id, chunk_id, text):
        """Зберегти виправлений абзац; text=None - повернути, як було. Сторінка тримає поле відкритим, поки не прийде edited."""
        lecture_id, chunk_id = int(lecture_id), int(chunk_id)
        try:
            if text is None:
                memory.restore_transcript(lecture_id, chunk_id)
            else:
                memory.fix_transcript(lecture_id, chunk_id, str(text))
        except memory.LectureError as e:
            self.app.toast(e.args[0], "warn")
            self.draft, ok = text and (lecture_id, chunk_id, text), False
        else:
            self.draft, ok = None, True
            if self.text and self.text["id"] == lecture_id:
                self.show_transcript(lecture_id)
        self.app.web.send("pair", {"edited": {"id": chunk_id, "ok": ok}})

    def back(self):
        """На крок назад: з конспекту чи розшифровки - до списку, з якого їх відкрили; зі списку всіх пар - до останніх."""
        if not (self.text or self.app.note or self.note.shown):
            self.all = False
        self.text = None
        self.app.note_close()

    # ------------------------------------------------------------ меню пари в «Усі пари»
    def change_subject(self, lecture_id, name):
        name = self._known(name)
        if not name:
            return
        try:
            memory.set_subject(lecture_id, memory.add_subject(name))
        except memory.LectureError as e:
            self.app.toast(e.args[0], "warn")
            return
        self._load_names()
        self.show()
        self.app._send_past()

    def delete(self, lecture_id):
        """Пару з усім, що про неї є; збережені файли лишаються. Її розшифровка й конспект спершу зупиняються."""
        self.note.forget(lecture_id)
        try:
            with self.stt.released(lecture_id) if self.stt else contextlib.nullcontext():
                memory.delete_lecture(lecture_id)
        except (memory.LectureError, OSError) as e:
            self.app.toast(e.args[0] if isinstance(e, memory.LectureError) else phrase("Пара не удалилась: {err}", err=e), "warn")
        else:
            self.app.toast("Пара удалена", "check")
        self.app._send_past()
        self.note.next()

    def _copy_text(self):
        text = "\n\n".join([self.text["title"], *(f"{clock(x['t'])}  {x['text']}" for x in self.text["lines"])])
        if self.app._to_clipboard(text):
            self.app.web.send("pair", {"copied": True})
        else:
            self.app.toast("Не получилось скопировать, попробуй ещё раз", "warn")

    # --- модель про запас: без інтернету або коли ліміти хмари закінчаться
    def _ask_model(self):
        """Один раз, під час першої пари. Запис уже йде й відповіді не чекає."""
        name = stt.listen_model_name(stt.whisper_device())
        if S.lecture_model_asked or stt.model_cached(name) or self.app.listen_tr.switching:
            return
        S.update(lecture_model_asked=True)
        self.app.web.send("ask_model", {"text": phrase(
            "Если интернет пропадёт или лимиты закончатся, пару распознает сам компьютер. Для этого нужно один раз скачать модель: {size}.",
            size=stt.fmt_size(stt.model_size_bytes(name)))})

    def _download_model(self):
        name = stt.listen_model_name(stt.whisper_device())

        def work():
            try:
                stt.download_with_progress(name, lambda p: None)
                said = ("Модель скачана: теперь пару может распознать и сам компьютер", "check")
            except Exception as e:
                said = (phrase("Модель не скачалась: {err}", err=stt.short_err(e)), "warn")
            self.app.ui_q.put(("call", lambda: self.app.toast(*said)))
        threading.Thread(target=work, daemon=True, name="lecture-model").start()
        self.app.toast("Модель скачивается, записи это не мешает", "info")

    def _load_names(self):
        try:
            self.names = [s["name"] for s in memory.subjects()]
        except memory.LectureError as e:
            print("[память лекций]", e)

    def _known(self, name):
        """Назва без зайвих пробілів; такий предмет уже є - так, як він записаний."""
        name = " ".join(str(name or "").split())
        return next((n for n in self.names if n.casefold() == name.casefold()), name)

    def set_subject(self, name):
        """Вибраний або щойно вписаний предмет. У базу новий потрапляє лише разом із парою: описка не лишиться у списку."""
        name = self._known(name)
        if not name:
            return
        self.subject = name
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
