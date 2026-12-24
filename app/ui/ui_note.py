# -*- coding: utf-8 -*-
"""Черга конспектів: кому робити, коли починати й що про це показує вікно. Сам конспект робить app/ai/note_maker.py у своєму потоці,
усе інше тут працює в потоці логіки.

Черга - S.notes_queue, тому вона переживає вихід: {номер пари: {"auto": поставила програма, а не людина, "note": який конспект був
останнім, "again": повтор після обриву зв'язку вже чекає}}. Пара потрапляє туди ще на початку запису, тому збій у будь-яку мить її не
губить. Конспект з'явився в базі, а запис у черзі лишився (програму закрили саме тоді) - "note" вже інший, вдруге не робимо."""

import threading

from ..ai import note_maker
from ..config import S
from ..db import memory
from ..notes import section_title
from ..phrase import join, phrase

TICK = 3000                     # як часто перевіряти, чи дочекалася пара розшифровки, мс
NET_EVERY = 20                  # немає інтернету: як часто пробувати, с
SHORT_MS, FEW_WORDS = 5 * 60_000, 100       # коротшу або майже порожню пару сама програма не конспектує


class Job:
    """Конспект, який робиться зараз."""

    def __init__(self, lecture_id, talk):
        self.lecture_id, self.talk = lecture_id, talk
        self.progress, self.now, self.offline = 0.0, note_maker.TOPICS, False


class NoteControl:
    def __init__(self, app):
        self.app = app
        self.job = self.timer = None
        self.shown = None                       # пара, чий екран «Роблю конспект» відкрито
        self.failed = {}                        # номер пари -> чому конспект не вийшов
        self.seen = None                        # поступ, який уже у вікні

    # ------------------------------------------------------------ черга
    def _change(self, lecture_id, entry):
        """entry=None - прибрати з черги."""
        queue, key = dict(S.notes_queue), str(lecture_id)
        if entry is None:
            queue.pop(key, None)
        else:
            queue[key] = entry
        S.update(notes_queue=queue)

    def add(self, lecture_id, auto=False):
        """Поставити пару в чергу. auto - пара щойно записується: робити, коли закінчиться й розшифрується."""
        if auto and not S.notes_auto or str(lecture_id) in S.notes_queue:
            return
        try:
            entry = {"auto": auto, "note": self._last_note(lecture_id)}
        except memory.LectureError as e:
            self.app.toast(e.args[0], "warn")
            return
        self.failed.pop(lecture_id, None)
        self._change(lecture_id, entry)
        self.next()

    @staticmethod
    def _last_note(lecture_id):
        return (memory.last_note(lecture_id) or {"id": 0})["id"]

    def _wanted(self, lecture_id, entry):
        """Чи час робити цей конспект: True, False - ще чекаємо, None - не треба зовсім."""
        lecture = memory.lecture(lecture_id)
        if not lecture or self._last_note(lecture_id) != entry.get("note", 0):
            return None
        if lecture["status"] != "finished" or self.app.pair.stt.expects(lecture_id):
            return False
        if entry.get("auto") and (not S.notes_auto or lecture["duration_ms"] < SHORT_MS or
                                  note_maker.spoken_words(memory.transcript(lecture_id)) < FEW_WORDS):
            return None
        return True

    def next(self):
        """Почати наступний конспект, якщо зараз жоден не робиться. Ще рано - перевірити згодом."""
        if self.timer:
            self.app.root.after_cancel(self.timer)
            self.timer = None
        try:
            for key, entry in list(S.notes_queue.items()):
                if self.job or not self.app.pair.stt:
                    break
                ready = self._wanted(int(key), entry)
                if ready:
                    self._start(int(key), entry)
                elif ready is None:
                    self._change(key, None)
        except memory.LectureError as e:
            print("[память лекций]", e)
        self.show()
        if S.notes_queue and not self.job:
            self.timer = self.app.root.after(TICK, self.next)

    def _start(self, lecture_id, entry):
        app = self.app
        try:
            if not (app.cli or app.client or app.provider):
                raise note_maker.NoteError(phrase("Не настроено подключение к ИИ: настройки → «Модели ИИ»"))
            self.job = Job(lecture_id, note_maker.Talk(app.cli, app.client, app.provider))
        except (note_maker.NoteError, OSError) as e:
            self.failed[lecture_id] = e.args[0] if isinstance(e, note_maker.NoteError) else phrase("Файл не записался: {err}", err=e)
            self._change(lecture_id, None)
            return
        print("[конспект] починаю, пара", lecture_id)
        threading.Thread(target=self._work, args=(self.job, bool(entry.get("again"))), daemon=True, name="lecture-note").start()

    # ------------------------------------------------------------ потік конспекту
    def _work(self, job, again):
        """again - зв'язок уже обривався: дочекатися його й спробувати ще раз, востаннє."""
        def tell(fn, *args):
            self.app.ui_q.put(("call", lambda: fn(job, *args)))
        why = None
        try:
            while True:
                if again:
                    tell(self._on_offline)
                    while not note_maker.online(job.talk.host):
                        if job.talk.closed.wait(NET_EVERY):
                            raise note_maker.Cancelled
                try:
                    note_maker.make(job.lecture_id, job.talk, lambda *at: tell(self._on_progress, *at))
                    break
                except note_maker.NoteError as e:
                    if again or not e.offline:
                        raise
                    again = True
                    job.talk.restart()
        except note_maker.Cancelled:
            return
        except (note_maker.NoteError, memory.LectureError) as e:
            why = e.args[0]
        except Exception as e:                  # назва помилки без тексту: у ньому могли б бути ключ або сказане на парі
            print("[конспект] помилка:", type(e).__name__)
            why = phrase("Конспект не получился, попробуй ещё раз")
        finally:
            job.talk.close()
        tell(self._on_end, why)

    def _on_progress(self, job, progress, now):
        if job is self.job:
            job.progress, job.now, job.offline = max(job.progress, progress), now, False
            self.show()

    def _on_offline(self, job):
        if job is self.job:
            self._change(job.lecture_id, {**S.notes_queue.get(str(job.lecture_id), {}), "again": True})
            job.progress, job.offline = 0.0, True
            self.show()

    def _on_end(self, job, why):
        if job is not self.job:
            return
        self.job, lecture_id = None, job.lecture_id
        self._change(lecture_id, None)
        if why:
            print("[конспект] не вийшов, пара", lecture_id)
            self.failed[lecture_id] = why
            if self.shown == lecture_id:
                self.app.toast(why, "warn")
                self.app.note_close()
        else:
            print(f"[конспект] готовий, пара {lecture_id}: {job.talk.model}, токенів {job.talk.tokens[0]} + {job.talk.tokens[1]}")
            S.update(notes_new=[*(x for x in S.notes_new if x != str(lecture_id)), str(lecture_id)])
            self.app.toast("Конспект готов", "check")
            here = self.shown == lecture_id or self.app.note and self.app.note.get("lecture_id") == lecture_id
            if here and not self.app.pair.live:
                self.app.note_open(lecture_id)          # цифра зникне, коли сторінка скаже, що конспект видно
            elif self.app.pair.text and self.app.pair.text["id"] == lecture_id:
                self.app.pair.show_transcript(lecture_id)       # терміни в ній щойно виправлено; відкрите поле абзацу лишається
        self.app._send_past()
        self.next()

    # ------------------------------------------------------------ людина
    def cancel(self, lecture_id):
        """Не робити конспект цієї пари: зупинити або прибрати з черги."""
        if self.job and self.job.lecture_id == lecture_id:
            self.job.talk.close()
            self.job = None
        self._change(lecture_id, None)
        self.next()

    def forget(self, lecture_id):
        """Пару видаляють."""
        self.cancel(lecture_id)
        self.failed.pop(lecture_id, None)
        self.opened(lecture_id)

    def opened(self, lecture_id):
        """Конспект побачили: цифри біля «Пара» він більше не додає."""
        if str(lecture_id) in S.notes_new:
            S.update(notes_new=[x for x in S.notes_new if x != str(lecture_id)])
            self.show()

    def close(self):
        """Програма закривається: пара лишається в черзі, після запуску почнемо її спочатку."""
        if self.job:
            self.job.talk.close()
            self.job = None

    # ------------------------------------------------------------ вікно
    def show(self):
        """Стан черги для списку пар і екрана «Роблю конспект» (поля - на початку web/pair.js)."""
        job = self.job
        data = {"job": str(job.lecture_id) if job else "", "progress": round(job.progress, 2) if job else 0,
                "now": job.now if job else "", "offline": bool(job and job.offline),
                "queue": [k for k in S.notes_queue if not job or k != str(job.lecture_id)],
                "fails": {str(k): v for k, v in self.failed.items()}, "badge": len(S.notes_new)}
        if data != self.seen:
            self.seen = data
            self.app.web.send("pair", data)

    def open(self, lecture_id):
        """Екран «Роблю конспект»."""
        lecture = memory.lecture(lecture_id)
        if not lecture:
            return
        self.shown, self.seen = lecture_id, None
        parts = [note_maker.TOPICS, *(section_title(s["name"]) for s in note_maker.sections())]
        self.app.web.send("pair", {"stage": "writing", "subject": lecture["subject"] or "", "secs": lecture["duration_ms"] // 1000,
                                   "parts": join(", ", parts), "doc": {"id": str(lecture_id), "title": lecture["title"] or "", "sections": []}})
        self.show()
