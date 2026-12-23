# -*- coding: utf-8 -*-
"""Запис пари: звук комп'ютера -> шматки WAV (16 кГц, моно, 16 біт) у теці пари, рядки - у пам'яті лекцій.

SystemAudio віддає сюди копії шматочків звуку (feed, лише в чергу); уся робота - в одному потоці Recorder, який живе від
старту до завершення пари, разом із паузами. Головне правило - час рахує годинник, а не кількість отриманого звуку: коли нічого
не грає, Windows не надсилає нічого, тому бракуюче дописується нулями. Мікрофон сюди не потрапляє.

  Source    один потік пристрою -> безперервний звук 16 кГц, розставлений за годинником запису
  Chunks    файли пари: розрізання на паузах мовлення, запис на диск щосекунди, рядки в базі
  Recorder  обирає, який пристрій писати; пауза, тиша, сон, місце на диску, повторне відкриття пристроїв

Усе залежить від годинника clock, тому тести женуть step() з підставним часом і підставним звуком."""

import errno
import math
import os
import queue
import shutil
import struct
import threading
import time

import numpy as np

from ..config import LECTURES_DIR
from ..db import memory
from ..phrase import phrase
from ..system import winsys
from ..textfmt import plural
from .audio import clean_loopback_name, to_16k

SR = 16000
FRAME = SR // 50                # 20 мс: крок, з яким вимірюється гучність; довжина шматка завжди кратна йому
SOUND = 3e-4                    # тихіше - це тиша (приблизно -70 дБ)

TICK = 0.2                      # як часто прокидається потік запису, с
HOLD = 0.6                      # на скільки запис відстає від «зараз»: за цей час надходять запізнілі шматочки
AHEAD = 0.15                    # скільки звуку після межі взяти із запасом
WRITE_EVERY = 1.0               # пишемо на диск щосекунди: разом із HOLD і TICK збій забирає менше 2 с

GAP = 0.1                       # звук відстав від годинника на стільки - це перерва, вона заповнюється тишею
SLACK = 0.03                    # менші розбіжності не чіпаємо, більші (годинник пристрою трохи бреше) виправляємо
STRETCH = 0.005                 # не більше ніж на стільки розтягуємо або стискаємо звук (на слух непомітно)
OVERRUN = 0.5                   # пристрій надіслав зайвого більше ніж на стільки - зайве відкидається
MARGIN = 200                    # запас з обох боків для перерахунку частоти, семплів: інакше на стиках клацає

SWITCH = 2.0                    # поточний пристрій мовчить стільки, а на іншому є звук - переходимо
CUT_FROM, CUT_AT = 45.0, 75.0   # шматок ріжеться на першій паузі мовлення після CUT_FROM, але не пізніше CUT_AT
PAUSE = 0.4                     # пауза мовлення, с

SILENCE_WARN = 2                # хвилин тиші до попередження
SILENCE_STOP = 20               # хвилин тиші, після яких запис сам стає на паузу
REOPEN_LOST, REOPEN_EVERY = 3.0, 30.0       # шматочки звуку не надходять: відкрити пристрої заново через 3 с, далі - раз на 30 с
REOPEN_QUIET = 30.0             # шматочки надходять, але в них тиша (викладач мовчить): перевідкриття з'їло б початок фрази
SLEEP = 15.0                    # між тактами минуло стільки - комп'ютер спав

WARN_FREE = 1 << 30             # менше 1 ГБ - попередити перед стартом
MIN_FREE = 100 << 20            # менше 100 МБ - зупинити запис: база теж має куди писати
CHECK_FREE_EVERY = 10.0


def no_space():
    return phrase("На диске закончилось место. Всё записанное сохранено. Освободи место и продолжи или заверши пару.")


def free_space():
    os.makedirs(LECTURES_DIR, exist_ok=True)
    return shutil.disk_usage(LECTURES_DIR).free


# ---------------------------------------------------------------- файли WAV і відновлення після збою

def wav_header(samples):
    size = samples * 2
    return struct.pack("<4sL4s4sLHHLLHH4sL", b"RIFF", 36 + size, b"WAVE", b"fmt ", 16, 1, 1, SR, SR * 2, 2, 16, b"data", size)


HEADER = len(wav_header(0))


def repair_wav(path):
    """Файл міг обірватися на будь-якому байті: заголовок пишеться заново за розміром файлу -> скільки семплів."""
    samples = max(0, os.path.getsize(path) - HEADER) // 2
    if samples:
        with open(path, "r+b") as f:
            f.write(wav_header(samples))
    return samples


def to_ms(samples):
    """Скільки це мілісекунд; неповна вважається повною, щоб наступний шматок не наліз на попередній."""
    return -(-samples * 1000 // SR)


def recover(lecture_id):
    """Шматки, які не встигли закрити: заголовок файлу й тривалість у базі - за розміром файлу."""
    for c in memory.pending_chunks(lecture_id):
        if c["duration_ms"] or not c["audio_path"]:
            continue
        try:
            samples = repair_wav(c["audio_path"])
        except OSError as e:
            print("[запис пари] шматок не відновився:", e)
            continue
        if samples:
            memory.set_chunk_duration(c["id"], to_ms(samples))


def next_start(lecture_id):
    """З якого семпла продовжувати пару. Порожній шматок (його файл зник) теж займає свій початок."""
    ms = memory.lecture(lecture_id)["duration_ms"]
    taken = {c["start_ms"] for c in memory.pending_chunks(lecture_id)}
    while ms in taken:
        ms += 1
    return ms * SR // 1000


# ---------------------------------------------------------------- один пристрій

class Source:
    """Потік одного пристрою -> безперервний звук 16 кГц. Позиції - у семплах 16 кГц від початку запису (або від «Продовжити»)."""

    def __init__(self, dev, pos):
        self.dev, self.rate = dev, dev["rate"]
        g = math.gcd(self.rate, SR)
        self.step, self.out_step = self.rate // g, SR // g      # стільки семплів пристрою - рівно стільки наших
        self.margin = -(-MARGIN // self.step) * self.step
        self.blocks = []                        # (час приходу, звук), ще не розставлені
        self.raw = None                         # звук пристрою без перерв, ще не перерахований; спереду - margin уже готового
        self.out = np.zeros(0, np.float32)      # готовий звук; закінчується на позиції end
        self.end = pos
        self.lag = 0.0                          # на скільки семплів звук відстає від годинника
        self.closed = False                     # пристрій закрито: нового звуку не буде

    def advance(self, until, final=False):
        """Розставити шматочки, які починаються до until (с), і перерахувати їх у 16 кГц."""
        final = final or self.closed
        # Шматочок міг запізнитися (комп'ютер був зайнятий), але не міг прийти раніше, ніж прозвучав: якщо наступні прийшли
        # впритул, він закінчився не пізніше, ніж вони почалися. Тому справжній час рахується з кінця.
        starts, start = [], math.inf
        for t, a in reversed(self.blocks):
            start = min(t, start) - len(a) / self.rate
            starts.append(start)
        starts.reverse()
        n = len(starts) if final else sum(s < until for s in starts)
        parts = []
        for s, (_, a) in zip(starts[:n], self.blocks):
            self._place(s * SR, a, parts)
        del self.blocks[:n]
        self._join(parts)
        self._convert(final)

    def _place(self, start, a, parts):
        size = SR / self.rate
        if self.raw is not None:
            head = self.end + (len(self.raw) - self.margin + sum(map(len, parts))) * size
            self.lag = start - head
            if self.lag < -OVERRUN * SR:
                return
            if self.lag > GAP * SR:             # тут звуку не було
                self._join(parts)
                self._convert(True)
        if self.raw is None:
            self._silence(round(start) - self.end)
            self.raw, self.lag = np.zeros(self.margin, np.float32), 0.0
        parts.append(a)

    def _join(self, parts):
        if parts:
            self.raw = np.concatenate([self.raw, *parts])
            parts.clear()

    def _silence(self, n):
        if n > 0:
            self.out = np.concatenate([self.out, np.zeros(n, np.float32)])
            self.end += n

    def _convert(self, final):
        """raw -> out. Кожна порція рахується із сусіднім звуком з обох боків, тому стиків не чути."""
        if self.raw is None:
            return
        ready = len(self.raw) - self.margin
        steps = -(-ready // self.step) if final else (ready - self.margin) // self.step
        if steps > 0:
            size = steps * self.step
            piece = self.raw[:size + 2 * self.margin]
            piece = np.concatenate([piece, np.zeros(size + 2 * self.margin - len(piece), np.float32)])
            skip = self.margin // self.step * self.out_step
            y = to_16k(piece, self.rate)[skip:skip + steps * self.out_step]
            y = self._keep_time(y)
            self.out = np.concatenate([self.out, y])
            self.end += len(y)
            self.raw = self.raw[size:]
        if final:
            self.raw = None

    def _keep_time(self, y):
        """Годинник пристрою трохи поспішає або відстає; за пару набігли б секунди, тому розбіжність потроху вибирається."""
        limit = STRETCH * len(y)
        k = round(max(-limit, min(limit, self.lag * 0.05))) if abs(self.lag) > SLACK * SR else 0
        if not k:
            return y
        n = len(y) + k
        return np.interp(np.arange(n) * (len(y) / n), np.arange(len(y)), y).astype(np.float32)

    def take(self, n):
        """Наступні n семплів; де звуку немає - нулі."""
        if len(self.out) < n:
            self._convert(True)                 # пристрій замовк: віддати й останні мілісекунди
            self._silence(n - len(self.out))
        y, self.out = self.out[:n], self.out[n:]
        return y


# ---------------------------------------------------------------- файли пари

class Chunks:
    """Пише звук пари у файли й рядки chunk у базі. pos - скільки семплів записано від початку пари."""

    def __init__(self, lecture_id, pos):
        self.lecture_id, self.pos = lecture_id, pos
        self.folder = memory.audio_dir(lecture_id)
        self.file, self.path = None, ""         # path лишається й після закриття: раптом не вдалося записати в базу

    def write(self, frames, levels):
        """frames - кадри по 20 мс, levels - їхня гучність."""
        a = 0
        for i, level in enumerate(levels):
            if self.file is None:
                self._open()
            self.levels.append(level)
            if len(self.levels) % 50 == 1:      # пауза - це тихо порівняно з мовленням у цьому ж шматку
                self.quiet = max(SOUND, 0.15 * float(np.percentile(self.levels, 90)))
            self.hush = self.hush + 1 if level < self.quiet else 0
            secs = len(self.levels) * FRAME / SR
            if secs >= CUT_AT or secs >= CUT_FROM and self.hush * FRAME / SR >= PAUSE:
                self._append(frames[a:i + 1])
                self.close()
                a = i + 1
        if a < len(frames):
            self._append(frames[a:])

    def _open(self):
        ms = to_ms(self.pos)
        path, n = os.path.join(self.folder, f"{ms:09d}.wav"), 1
        while os.path.exists(path):             # обірвався ще до рядка в базі; чужого звуку не затираємо
            n += 1
            path = os.path.join(self.folder, f"{ms:09d}_{n}.wav")
        self.path, self.start, self.id = path, self.pos, None
        self.levels, self.hush, self.quiet = [], 0, SOUND
        self.file = open(path, "xb")

    def _append(self, frames):
        data = (np.clip(frames, -1, 1) * 32767).round().astype("<i2")
        self.file.seek(0, os.SEEK_END)
        if not self.file.tell():
            self.file.write(wav_header(0))
        self.file.write(data.tobytes())
        self.pos += data.size
        self.file.seek(0)
        self.file.write(wav_header(self.pos - self.start))
        self.file.flush()
        os.fsync(self.file.fileno())            # щоб пережило й вимкнення комп'ютера
        self._register()

    def _register(self):
        if self.id is None:
            self.id = memory.add_chunk(self.lecture_id, to_ms(self.start), self.path)

    def close(self):
        if self.file is None:
            return
        self.file.close()
        self.file = None
        self._register()
        memory.set_chunk_duration(self.id, to_ms(self.pos - self.start))

    def salvage(self):
        """Запис на диск або в базу не вдався: лишити все, що вже у файлі."""
        f, self.file = self.file, None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass
        if not self.path:
            return
        try:
            samples = repair_wav(self.path)
            self.pos = self.start + -(-samples // 16) * 16      # наступний шматок - з цілої мілісекунди
            if samples:
                self._register()
                memory.set_chunk_duration(self.id, to_ms(samples))
        except (OSError, memory.LectureError) as e:
            print("[запис пари] шматок закриється під час наступного запуску:", e)


# ---------------------------------------------------------------- запис

class Recorder(threading.Thread):
    """Запис однієї пари. Створюється на паузі; команди - resume, pause, finish, silence_ok, leave (вихід без завершення)."""

    def __init__(self, audio, lecture_id, on_state, clock=time.monotonic, keep_awake=winsys.keep_awake,
                 outputs=winsys.audio_outputs, free=free_space):
        super().__init__(daemon=True, name="lecture-recorder")
        self.audio, self.lecture_id, self.on_state = audio, lecture_id, on_state
        self.clock, self.keep_awake, self.outputs, self.free = clock, keep_awake, outputs, free
        self.cmds = queue.Queue()
        self.heard = queue.SimpleQueue()
        self.chunks = Chunks(lecture_id, next_start(lecture_id))
        self.mark = (None, self.chunks.pos)     # (коли натиснуто «Продовжити», скільки вже було записано); None - пауза
        self.sources = {}
        self.current = None                     # пристрій, який пишемо
        self.device = ""
        self.mute = 0                           # скільки кадрів поточний пристрій мовчить
        self.silent = 0                         # скільки кадрів у записі тиша
        self.silence_ok = False
        self.note, self.ask, self.stops = "", 0, 0      # чому запис став сам; ask - номер зупинки, про яку сказати окремим вікном
        self.over = False
        self.told = None
        self.ticked = self.reopened = self.checked = clock()
        self.arrived = self.ticked              # коли прийшов останній шматочок звуку, хай і з нулями, з будь-якого пристрою
        self.outs, self.outs_changed = None, False

    # --- з інших потоків
    def feed(self, dev, a):
        """З обробника звуку: лише в чергу. dev=None - пристрої щойно закрито."""
        self.heard.put((self.clock(), dev, a))

    def command(self, name):
        self.cmds.put((name, self.clock()))

    def at_ms(self):
        """Поточний момент пари, без пауз."""
        t0, base = self.mark
        return to_ms(base) + (0 if t0 is None else max(0, int((self.clock() - t0) * 1000)))

    # --- потік запису
    def run(self):
        while not self.over:
            try:
                cmd = self.cmds.get(timeout=TICK)
            except queue.Empty:
                cmd = None
            self.step(cmd)

    @property
    def recording(self):
        return self.mark[0] is not None

    def step(self, cmd=None):
        now = self.clock()
        name, at = cmd or ("", now)
        try:
            if self.recording and now - self.ticked > SLEEP:
                n = max(1, round((now - self.ticked) / 60))
                self._pause(self.ticked, phrase(plural(n, "Ноутбук спал {n} минуту. Это время в запись не вошло.",
                                                       "Ноутбук спал {n} минуты. Это время в запись не вошло.",
                                                       "Ноутбук спал {n} минут. Это время в запись не вошло."), n=n), ask=True)
            if name == "resume" and not self.recording:
                self._resume(now)
            elif name in ("pause", "leave", "finish") and self.recording:
                self._pause(at)
            elif name == "silence_ok":
                self.silence_ok = True
            if self.recording:
                self._record(now)
        except Exception as e:                  # диск, база або помилка в програмі: записане лишається, запис - на паузі
            self._broken(e)
        if name in ("leave", "finish"):
            self.over = True
            if name == "finish":
                self._finish()
        self.ticked = now
        state = self.state()
        if state != self.told:
            self.told = state
            self.on_state(state)

    def state(self):
        minutes = self.silent * FRAME // (SR * 60)
        warn = self.recording and minutes >= SILENCE_WARN and not self.silence_ok
        return {"secs": self.at_ms() // 1000, "paused": not self.recording, "silent": minutes if warn else 0,
                "device": self.device, "note": self.note, "ask": self.ask, "over": self.over}

    def _resume(self, now):
        if self.free() < MIN_FREE:
            raise OSError(errno.ENOSPC, "no space")
        memory.resume_lecture(self.lecture_id)
        self.heard = queue.SimpleQueue()
        self.mute = self.silent = 0
        self.silence_ok = False
        self.note, self.ask = "", 0
        self.reopened = self.checked = self.arrived = now
        self.mark = (now, self.chunks.pos)
        self.audio.tap = self.feed
        self.audio.refresh_if_stale()           # поки стояли на паузі, могли перемкнути навушники
        self.keep_awake(True)

    def _halt(self, note="", ask=False):
        self.audio.tap = None
        self.mark = (None, self.chunks.pos)
        self.sources.clear()
        self.current = None
        self.stopped(note, ask)
        self.keep_awake(False)

    def stopped(self, note, ask):
        self.stops += 1                         # та сама причина вдруге - теж нова зупинка
        self.note, self.ask = note, self.stops if ask else 0

    def _pause(self, at, note="", ask=False):
        self._drain()
        self._render(at, final=True)
        self.chunks.close()
        self._halt(note, ask)
        memory.pause_lecture(self.lecture_id)

    def _broken(self, e):
        print("[запис пари] зупинився:", repr(e))
        self.chunks.salvage()
        if getattr(e, "errno", None) == errno.ENOSPC or self._space() < MIN_FREE:
            note = no_space()
        else:
            note = phrase("Всё записанное сохранено. Причина остановки: {err}", err=e)
        self._halt(note, ask=True)
        try:
            memory.pause_lecture(self.lecture_id)
        except memory.LectureError as err:
            print("[запис пари]", err)

    def _finish(self):
        try:
            recover(self.lecture_id)
            memory.finish_lecture(self.lecture_id)
        except memory.LectureError as e:        # звук на місці; під час наступного запуску програма запропонує завершити ще раз
            print("[запис пари] не завершилася:", e)
            self.note = e.args[0]

    def _space(self):
        try:
            return self.free()
        except OSError:
            return MIN_FREE

    def _record(self, now):
        self._drain()
        t0, base = self.mark
        if now - HOLD - t0 - (self.chunks.pos - base) / SR >= WRITE_EVERY:
            self._render(now - HOLD)
        self._check_devices(now)
        if self.silent * FRAME >= SILENCE_STOP * 60 * SR:
            self._pause(now, phrase("Звука не было {n} минут, поэтому запись сама встала на паузу", n=SILENCE_STOP))
        elif now - self.checked >= CHECK_FREE_EVERY:
            self.checked = now
            if self._space() < MIN_FREE:        # ще є куди дописати останні секунди
                self._pause(now, no_space(), ask=True)

    def _drain(self):
        t0, base = self.mark
        while True:
            try:
                t, dev, a = self.heard.get_nowait()
            except queue.Empty:
                return
            if dev is None:
                self.reopened = t
                for s in self.sources.values():
                    s.closed = True
                continue
            self.arrived = max(self.arrived, t)
            early = t0 - (t - len(a) / dev["rate"])
            if early > 0:                       # початок шматочка прозвучав ще до «Записати»
                a = a[math.ceil(early * dev["rate"]):]
            if len(a):
                s = self.sources.get(id(dev))
                if s is None:
                    s = self.sources[id(dev)] = Source(dev, self.chunks.pos - base)
                s.blocks.append((t - t0, a))

    def _render(self, at, final=False):
        """Дописати пару до моменту at. Скільки писати, вирішує годинник."""
        t0, base = self.mark
        n = (int((at - t0) * SR) - (self.chunks.pos - base)) // FRAME * FRAME
        if n <= 0:
            return
        sounds = []
        for key, s in list(self.sources.items()):
            s.advance(at - t0 + AHEAD, final)
            y = s.take(n).reshape(-1, FRAME)
            sounds.append((s, y, np.sqrt(np.mean(y * y, axis=1))))
        frames, levels = self._pick(sounds, n // FRAME)
        for key, s in list(self.sources.items()):
            if s.closed and not len(s.out):
                del self.sources[key]
                if s is self.current:
                    self.current = None         # на новий пристрій - одразу, без 2 секунд очікування
        self.chunks.write(frames, levels)

    def _pick(self, sounds, count):
        """У кожну мить - один пристрій: поточний, доки він не мовчить SWITCH секунд, а на іншому є звук."""
        frames, levels = np.zeros((count, FRAME), np.float32), np.zeros(count)
        by = {id(s): (y, loud) for s, y, loud in sounds}
        for i in range(count):
            now = by.get(id(self.current))
            fade = False
            if now and now[1][i] > SOUND:
                self.mute = 0
            else:
                self.mute += 1
                if sounds and (now is None or self.mute * FRAME > SWITCH * SR):
                    best = max(sounds, key=lambda x: x[2][i])
                    if best[2][i] > SOUND:
                        self.current, now, fade = best[0], best[1:], True
                        self.mute = 0
                        self.device = clean_loopback_name(best[0].dev["name"])
            if now:
                frames[i], levels[i] = now[0][i], now[1][i]
                if fade:                        # увімкнулися посеред звуку - без клацання
                    frames[i] *= np.linspace(0, 1, FRAME, dtype=np.float32)
            if levels[i] > SOUND:
                self.silent, self.silence_ok = 0, False
            else:
                self.silent += 1
        return frames, levels

    def _check_devices(self, now):
        """Звук зник - можливо, перемкнули навушники: нового пристрою не видно, доки не відкрити все заново."""
        outs = self.outputs()
        if outs != self.outs:
            self.outs, self.outs_changed = outs, self.outs is not None
        quiet = self.silent * FRAME / SR
        wait = REOPEN_LOST if now - self.arrived >= REOPEN_LOST else REOPEN_QUIET
        if quiet >= 1 and self.outs_changed or quiet >= wait and now - self.reopened >= REOPEN_EVERY:
            self.outs_changed, self.reopened = False, now
            self.audio.start()
