# -*- coding: utf-8 -*-
"""Розшифровка пари: шматки запису -> текст у пам'яті лекцій. Один потік-працівник на всю програму.

Черга - це шматки без тексту в базі (memory.pending_chunks), тому вона переживає вихід і збій. Спершу пара, яка записується,
далі старіші. Розпізнає хмара (services/router.py, purpose="lecture"); коли вона не може - модель F7 на цьому комп'ютері,
порціями між запитаннями F7. Другої копії моделі тут немає, і сама вона не завантажується з інтернету.

  load, speech       файл шматка -> звук -> уривки мови в ньому
  Joined             уривки кількох шматків в одному запиті; пам'ятає, звідки кожен
  LectureTranscriber черга, вибір «хмара - комп'ютер - чекати», мова пари, прибирання старого звуку

Шматки й пари тут розрізняються за файлом і текою: номери видалених база віддає новим.
Час бере з now, паузи - через sleep, тому тести женуть step() самі."""

import collections
import os
import threading
import time
import wave

import numpy as np

from ..config import S
from ..db import memory
from ..phrase import phrase
from ..textfmt import is_junk, strip_tail_junk
from . import stt
from .recorder import HEADER, SR, repair_wav, to_ms
from .services import router

VAD = {"min_silence_duration_ms": 700, "speech_pad_ms": 300}
GAP, CHUNK_GAP = 0.2, 0.5       # тиша між уривками мови і між шматками, с
GROUP = 3                       # стільки сусідніх шматків склеюється в один запит до хмари
PORTION = 28.0                  # стільки секунд мови за раз розпізнає комп'ютер: довше F7 не чекає
VOTES = 3                       # за стількома першими запитами визначається мова пари
SHORT = 180                     # інтернету немає менше, або ліміт на хвилину оновиться раніше, - чекаємо, модель не вантажимо, с
RECHECK = 60                    # хмара не ввімкнена: як часто питати, чи не змінилося це
UNTIMED = 30                    # один сегмент на довший за це запит із кількох шматків - сервіс не дав часу слів
TRIES = 3                       # стільки разів шматок може не вдатися, далі - до наступного запуску
IDLE, WAIT = 5.0, 30.0          # черга порожня; чекаємо на хмару - не довше, ніж стільки за раз, с
CLEAN_EVERY = 3600
NO_MODEL = "none"               # у transcript.model: мови не було, нічого не розпізнавали


# ---------------------------------------------------------------- звук шматка

def load(chunk):
    """Звук шматка; файлу немає або він порожній - порожній масив; файл є, але не читається - None."""
    path = chunk["audio_path"]
    try:
        if not path or not os.path.exists(path):
            return np.zeros(0, np.float32)
        for _ in range(2):
            try:
                with wave.open(path, "rb") as w:
                    whole = w.getnframes() >= (os.path.getsize(path) - HEADER) // 2
                    if whole and (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, SR):
                        data = w.readframes(w.getnframes())
                        return np.frombuffer(data[:len(data) // 2 * 2], "<i2").astype(np.float32) / 32768
            except (wave.Error, EOFError):
                pass
            if not repair_wav(path):
                return np.zeros(0, np.float32)
    except OSError as e:
        print("[розшифровка] файл не читається:", e)
    return None


def folder(chunk):
    return os.path.dirname(chunk["audio_path"] or "")


def speech(audio):
    """[(початок, кінець)] уривків мови, семпли. Фільтр викидає чутний звук - шматок іде цілим."""
    if not len(audio):
        return []
    try:
        stt.import_whisper()
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        spans = [(t["start"], t["end"]) for t in get_speech_timestamps(audio, VadOptions(**VAD))]
    except Exception as e:
        print("[розшифровка] фільтр тиші не спрацював:", type(e).__name__)
        return [(0, len(audio))]
    return [(0, len(audio))] if stt.loses_sound(audio, spans) else spans


def glue(audio, spans):
    """Уривки одного шматка з короткою тишею між ними."""
    gap, parts = np.zeros(int(GAP * SR), np.float32), []
    for a, b in spans:
        parts += [gap, audio[a:b]]
    return np.concatenate(parts[1:]) if parts else np.zeros(0, np.float32)


def portions(spans):
    """Уривки мови -> групи до PORTION секунд; ріжемо лише на паузах, тому довгий уривок лишається цілим."""
    out, size = [], 0
    for a, b in spans:
        if out and size + b - a + GAP * SR <= PORTION * SR:
            out[-1].append((a, b))
            size += b - a + GAP * SR
        else:
            out.append([(a, b)])
            size = b - a
    return out


class Joined:
    """Кілька шматків в одному запиті: [(файл шматка, звук, уривки мови)]."""

    def __init__(self, pieces):
        self.marks, parts, at = [], [], 0       # marks: (початок, кінець, файл шматка), секунди у склеєному звуці
        for path, audio, spans in pieces:
            if parts:
                parts.append(np.zeros(int(CHUNK_GAP * SR), np.float32))
                at += len(parts[-1])
            parts.append(glue(audio, spans))
            self.marks.append((at / SR, (at + len(parts[-1])) / SR, path))
            at += len(parts[-1])
        self.audio = np.concatenate(parts)

    def untimed(self, segments):
        """Сервіс повернув увесь текст одним сегментом: на шматки його не поділити."""
        return (len(self.marks) > 1 and len(segments) == 1 and segments[0][1] - segments[0][0] > UNTIMED
                and sum(a < segments[0][1] and b > segments[0][0] for a, b, _ in self.marks) > 1)

    def texts(self, segments):
        """{файл шматка: текст}: сегмент належить шматку, у який потрапляє його середина (у тишу між ними - ближчому)."""
        out = {path: [] for _, _, path in self.marks}
        for start, end, text in segments:
            mid = (start + end) / 2
            out[min(self.marks, key=lambda m: max(m[0] - mid, mid - m[1], 0))[2]].append(text)
        return {k: clean(v) for k, v in out.items()}


def clean(parts):
    """Сегменти -> текст шматка без вигадок, які розпізнавання пише на тиші."""
    text = strip_tail_junk(" ".join(p for p in (" ".join(x.split()) for x in parts) if p and not is_junk(p)))
    return "" if is_junk(text) else text


# ---------------------------------------------------------------- працівник

class LectureTranscriber(threading.Thread):
    """listen_tr - розпізнавання F7 (його модель, lock і терміни); busy - F7 зараз працює; live() - номер пари, яка записується;
    ready() - розпізнавання F7 після запуску готове. tell(що, пара, значення): saved - з'явився текст, notice - повідомлення."""

    def __init__(self, listen_tr, busy, live, ready, tell, now=time.time, sleep=time.sleep):
        super().__init__(daemon=True, name="lecture-stt")
        self.listen_tr, self.busy, self.live, self.ready, self.tell = listen_tr, busy, live, ready, tell
        self.now, self.sleep = now, sleep
        self.retry_at, self.reason = 0.0, ""    # до цього часу хмару не питаємо, і чому
        self.away_since = None                  # відколи хмара не відповідає (немає інтернету або лімітів)
        self.service = ""                       # хто відповів останнім
        self.untimed = set()                    # сервіси, які не дають часу слів: їм - по одному шматку
        self.bad = set()                        # шматки, яких хмара не приймає
        self.fails = collections.Counter()
        self.unsaved = None                     # розпізнано, але база не записала: вдруге не розпізнаємо
        self.languages = {}                     # пара -> мови перших запитів
        self.said = set()                       # пари, про які вже сказано, що ліміти закінчилися
        self.cleaned = None

    def run(self):
        while True:
            try:
                wait = self.step()
            except Exception as e:              # помилка програми або бази: черга на місці, спробуємо ще
                print("[розшифровка] помилка:", e.args[0] if isinstance(e, memory.LectureError) else type(e).__name__)
                wait = WAIT
            if wait:
                self.sleep(wait)

    def settings_changed(self):
        """Увімкнули сервіс або додали ключ: питати хмару одразу."""
        self.retry_at = 0.0

    def step(self):
        """Одна дія -> через скільки секунд прийти знову (0 - одразу)."""
        if self.cleaned is None or self.now() - self.cleaned >= CLEAN_EVERY:
            self.clean_audio()
        if not self.ready():
            return 1.0
        if self.unsaved:
            return self._save(*self.unsaved)
        cloud = self.now() >= self.retry_at
        group = self._next(GROUP if cloud and self.service not in self.untimed else 1)
        if not group:
            return IDLE
        paths = [c["audio_path"] for c in group]
        if self.bad & set(paths):
            cloud = False
            if not self._load_model():
                self.fails.update({p: TRIES for p in paths})
                return 0
        elif not cloud and not self._may_go_local(group[0]):
            return max(1.0, min(WAIT, self.retry_at - self.now()))
        try:
            return self._transcribe(group, cloud)
        except router.Unavailable as e:
            self._refused(e, paths)
            return 0
        except memory.LectureError:
            raise
        except Exception as e:                  # назва помилки без тексту: у ньому міг би бути ключ
            print("[розшифровка] шматок не розпізнано:", type(e).__name__)
            self.fails.update(paths)
            return 1.0

    # ------------------------------------------------------------ черга
    def _next(self, limit):
        """Наступні сусідні шматки однієї пари. Поки пара записується, хмара чекає повної групи: так менше запитів."""
        live, lectures = self.live(), {}
        for c in memory.pending_chunks():
            lectures.setdefault(c["lecture_id"], []).append(c)
        for lecture_id in sorted(lectures, key=lambda i: (i != live, i)):
            run, whole = [], lecture_id != live
            for c in lectures[lecture_id]:
                writing = not c["duration_ms"] and c["status"] != "finished"
                if writing or self.fails[c["audio_path"]] >= TRIES or run and abs(run[-1]["start_ms"] + run[-1]["duration_ms"] - c["start_ms"]) > 1000:
                    if run:
                        whole = whole or not writing        # далі група вже не виросте
                        break
                    if writing or self.fails[c["audio_path"]] >= TRIES:
                        continue
                run.append(c)
                if len(run) == limit:
                    return run
            if run and whole:
                return run
        return []

    # ------------------------------------------------------------ розпізнавання
    def _transcribe(self, group, cloud):
        pair, texts, pieces = folder(group[0]), {}, []
        for c in group:
            audio = load(c)
            if audio is None:                   # лишається в черзі до наступного запуску, файл не чіпаємо
                self.fails[c["audio_path"]] = TRIES
                continue
            if len(audio) and not c["duration_ms"]:
                memory.set_chunk_duration(c["id"], to_ms(len(audio)))
            spans = speech(audio)
            if spans:
                pieces.append((c["audio_path"], audio, spans))
            else:
                texts[c["audio_path"]] = ""
        model = NO_MODEL
        if pieces and cloud:
            joined = Joined(pieces)
            got = router.transcribe(joined.audio, "lecture", language=self._language(pair), terms=(self.listen_tr.hotwords or "").split(","))
            self.away_since, self.reason, self.retry_at = None, "", 0.0
            if got.service != self.service:
                print(f"[розшифровка] розпізнає {got.service} {got.model}")
            self.service = got.service
            self._heard(pair, got.language)
            if joined.untimed(got.segments):    # надалі цьому сервісу - по одному; ці шматки він почує ще раз
                self.untimed.add(got.service)
                return self._save(group, texts, NO_MODEL) if texts else 0
            texts.update(joined.texts(got.segments))
            model = f"{got.service} {got.model}".strip()
        elif pieces:
            for path, audio, spans in pieces:
                texts[path] = self._on_computer(pair, audio, spans)
            model = f"local {self.listen_tr.model_name}"
        return self._save(group, texts, model) if texts else 0

    def _on_computer(self, pair, audio, spans):
        """Порції моделлю F7. Запитання F7 важливіші: доки одне з них у роботі, нова порція не починається."""
        out = []
        for part in portions(spans):
            sound = glue(audio, part)
            while True:
                while self.busy.is_set():
                    self.sleep(0.1)
                with self.listen_tr.lock:
                    if self.busy.is_set():      # натиснули, поки чекали на модель
                        continue
                    texts, language = self.listen_tr.recognize_part(sound, self._language(pair))
                    break
            if not out:
                self._heard(pair, language)
            out += texts
        return clean(out)

    def _language(self, pair):
        """Код мови; None - ще визначаємо за першими запитами."""
        if S.listen_language not in ("", "auto", None):
            return S.listen_language
        heard = self.languages.get(pair, [])
        known = [x for x in heard if x]
        return collections.Counter(known).most_common(1)[0][0] if known and len(heard) >= VOTES else None

    def _heard(self, pair, language):
        heard = self.languages.setdefault(pair, [])
        if self._language(pair) is None:
            allowed = S.listen_languages
            heard.append(language if language and (not allowed or language in allowed) else "")

    # ------------------------------------------------------------ хмара не може
    def _refused(self, e, paths):
        now, last = self.now(), self.reason
        if e.reason == "bad":
            self.bad.update(paths)               # спробує комп'ютер
            return
        self.away_since = (self.away_since or now) if e.reason in ("offline", "limit") else None
        self.reason, self.retry_at = e.reason, max(e.retry_at or now + RECHECK, now + 1)
        if e.reason != last:
            print("[розшифровка] хмара недоступна:", e.reason)

    def _model_here(self):
        """Модель F7 вже в пам'яті або на диску: завантажувати з інтернету нічого не доведеться."""
        return self.listen_tr.model is not None or stt.model_cached(stt.listen_model_name(stt.whisper_device()))

    def _may_go_local(self, chunk):
        """Хмара зараз не може: розпізнавати на комп'ютері чи чекати на неї."""
        if self.away_since and (self.retry_at if self.reason == "limit" else self.now()) - self.away_since < SHORT:
            return False
        local = self._model_here() and (S.lecture_limit == "local" or self.reason in ("none", "local"))
        if self.reason == "limit" and folder(chunk) not in self.said:
            self.said.add(folder(chunk))
            self.tell("notice", chunk["lecture_id"], "Лимиты закончились, дальше распознаю на компьютере" if local else
                      phrase("Лимиты закончились, продолжу примерно в {time}", time=time.strftime("%H:%M", time.localtime(self.retry_at))))
        return local and self._load_model()

    def _load_model(self):
        """Модель F7 у пам'яті? Немає, але вона на диску - завантажити."""
        if self.listen_tr.model is None and self._model_here():
            while self.busy.is_set():           # завантаження моделі сповільнило б запитання F7
                self.sleep(0.1)
            self.listen_tr.load_model()
        return self.listen_tr.model is not None

    # ------------------------------------------------------------ база і файли
    def _save(self, group, texts, model):
        self.unsaved = (group, texts, model)    # база зайнята або немає місця - запишемо пізніше
        try:
            memory.save_transcripts([(c["id"], c["audio_path"], texts[c["audio_path"]]) for c in group if c["audio_path"] in texts], model)
        except memory.LectureGone:
            self.unsaved = None
            return 0
        self.unsaved = None
        self.tell("saved", group[0]["lecture_id"], None)
        self.clean_audio()
        return 0

    def clean_audio(self):
        """Прибрати розшифрований звук, термін якого минув."""
        self.cleaned = self.now()
        if S.lecture_keep_audio == "always":
            return
        try:
            n = memory.drop_audio(int(S.lecture_keep_audio))
            if n:
                print("[розшифровка] видалено розшифрований звук, файлів:", n)
        except memory.LectureError as e:
            print("[розшифровка]", e)
