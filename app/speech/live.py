# -*- coding: utf-8 -*-
"""F7 наживо: запитання розпізнається, поки людина ще говорить, тому текст готовий майже одразу після другого натискання.

Question - одне запитання: бере звук з пам'яті (SystemAudio або Listener, від t0) шматочками по 100 мс, віддає сервісу і
стежить за ним. Сервіс не відповів або обірвався - наступний за порядком отримує весь звук від початку. Не вийшло ні з ким
(failed) - запитання розпізнають звичайним способом: записаний шматок лишається у ui_main. З вікном модуль не працює:
про кінець каже on_end, проміжний текст - preview.

Поки F7 не натиснуто, тут нічого не існує: ні з'єднань, ні потоків."""

import importlib.util
import threading
import time

import numpy as np

from .audio import to_16k
from ..config import S
from ..phrase import phrase
from .services import router
from .services.base import NET, RATE, Refusal
from .services.live_base import OPEN_TIMEOUT

PACKET = RATE // 10                 # 100 мс
TICK = 0.05
TAIL = 0.06                         # останній шматочок звуку приходить трохи пізніше за свій кінець
WAIT_TEXT = 1.5                     # с від другого натискання без тексту - паралельно розпізнаємо записаний шматок
WAIT_AFTER_END = 0.5                # але не раніше, ніж через стільки після кінця звуку (listen_post_seconds може бути довгим)
COUNT_EVERY = 10.0                  # с надісланого звуку: так часто він записується в облік ліміту
GIVE_UP = 10.0                      # с після кінця звуку: сервіс уже не відповість
MAX_SECONDS = 540                   # довше сесія Google (10 хв) може не прожити: з'єднання закриваємо
MARGIN = 200                        # запас з обох боків для перерахунку частоти, семплів: інакше на стиках клацає
QUIET_LAG = 0.3                     # звуку немає стільки - Windows його не надсилає, замість нього йде тиша


def languages(language=None):
    """Мова з налаштувань - одна; «визначати автоматично» - ті, з яких вибирати."""
    chosen = language or S.listen_language
    return list(S.listen_languages) if chosen in ("", "auto", None) else [chosen]


def ask(source, t0, hotwords, on_end, clock=time.time):
    """Почати слухати запитання наживо. → Question або None, коли наживо нема з ким (наприклад, «Только на компьютере»)."""
    if router.live_next() is None:
        return None
    if importlib.util.find_spec("websockets") is None:
        print("[F7 наживо] немає бібліотеки websockets - запусти «Установить.bat»")
        return None
    terms, tried = [t.strip() for t in (hotwords or "").split(",") if t.strip()], set()

    def following():
        while (s := router.live_next(tried)) is not None:
            tried.add(s.id)
            try:
                return s.live(s, languages(), terms)
            except Refusal as e:        # ключ зі сміттям
                router.live_refused(s, e)
    return Question(source, t0, following, on_end, clock).start()


def play(service, audio, langs=(), terms=(), pace=1.0):
    """Програти запис одному сервісу, ніби він звучить зараз (pace=0 - без пауз). → (текст, мова, секунд від кінця запису до
    тексту). Відмова - Refusal."""
    stream = service.live(service, langs or languages(), terms)
    pcm = to_pcm(audio)
    try:
        stream.start()
        t0 = time.monotonic()
        for i in range(0, len(pcm), PACKET * 2):
            time.sleep(max(0.0, t0 + pace * (i + PACKET * 2) / 2 / RATE - time.monotonic()))
            if stream.error:
                raise stream.error
            stream.push(pcm[i:i + PACKET * 2])
        stream.finish()
        end = time.monotonic()
        while not stream.done:
            if stream.error:
                raise stream.error
            if time.monotonic() - end > GIVE_UP + (0 if pace else len(audio) / RATE):
                raise Refusal(NET, phrase("сервис не прислал текст"))
            time.sleep(0.01)
        return stream.text, stream.lang, time.monotonic() - end
    finally:
        stream.close()
        router.live_count(stream)


def to_pcm(a):
    return (np.clip(a, -1, 1) * 32767).astype("<i2").tobytes()


class Feed:
    """Звук одного пристрою від t0 без перерв, 16 кГц. Пристрій - найгучніший; поки всюди тихо, йде тиша, а вибір чекає."""

    def __init__(self, source, t0):
        self.source, self.t0 = source, t0
        self.device = None              # (ім'я, частота)
        self.last = self.first = t0     # час останнього взятого шматочка; звук до first не потрібен
        self.pos = t0                   # до якого моменту звук уже віддано (разом з raw)
        self.raw, self.ahead = np.zeros(0, np.float32), 0   # ще не перерахований звук; скільки спереду вже готового

    def read(self, now, final=False):
        """Новий звук до моменту now, float32."""
        out, lag = [], QUIET_LAG
        if self.device is None:
            lag = 0                     # перший шматочок пристрою стає точно на своє місце
            self.device = self.source.loudest(self.t0, now)
            if self.device is None:
                return self._silence(now - (0 if final else QUIET_LAG))
            self.last = self.first = self.pos       # до цього моменту вже віддано тишу
            g = np.gcd(self.device[1], RATE)
            self.step, self.out_step = self.device[1] // g, RATE // g   # стільки семплів пристрою - рівно стільки наших
            self.margin = -(-MARGIN // self.step) * self.step
        name, rate = self.device
        for t, a in self.source.since(name, rate, self.last):
            start = t - len(a) / rate
            if final and start >= now:
                break
            self.last = t
            if t > now and final:
                a = a[:len(a) - int((t - now) * rate)]
            if start < self.first:
                a = a[int((self.first - start) * rate):]
                start = self.first
            if start - self.pos > lag:
                out.append(self._quiet_raw(start - self.pos))
            out.append(self._convert(a))
            lag = QUIET_LAG
        gap = now - self.pos
        if gap > (0 if final else 2 * QUIET_LAG):
            out.append(self._quiet_raw(gap - (0 if final else QUIET_LAG)))
        if final:                       # решта, яка чекала сусіднього звуку
            pos = self.pos
            out.append(self._convert(np.zeros(self.margin + self.step, np.float32)))
            self.pos = pos
        return np.concatenate(out) if out else np.zeros(0, np.float32)

    def _silence(self, until):
        n = int(max(0.0, until - self.pos) * RATE)
        self.pos += n / RATE
        return np.zeros(n, np.float32)

    def _quiet_raw(self, seconds):
        return self._convert(np.zeros(int(seconds * self.device[1]), np.float32))

    def _convert(self, a):
        """Перерахувати у 16 кГц разом із сусіднім звуком, щоб на стиках не клацало."""
        rate = self.device[1]
        self.pos += len(a) / rate
        if rate == RATE:
            return a
        step, margin = self.step, self.margin
        self.raw = np.concatenate([self.raw, a])
        steps = (len(self.raw) - self.ahead - margin) // step
        if steps <= 0:
            return np.zeros(0, np.float32)
        end = self.ahead + steps * step
        skip = self.ahead // step * self.out_step
        y = to_16k(self.raw[:end + margin], rate)[skip:skip + steps * self.out_step]
        keep = min(end, margin)
        self.raw, self.ahead = self.raw[end - keep:], keep
        return y


class Question:
    """streams() - з'єднання з наступним ще не випробуваним сервісом (services/live_base.py) або None; on_end() - готово:
    text або failed."""

    def __init__(self, source, t0, streams, on_end=None, clock=time.time):
        self.feed = Feed(source, t0)
        self.streams, self.on_end, self.clock = streams, on_end, clock
        self.t0, self.t1 = t0, None
        self.packets = []               # увесь звук запитання: наступному сервісу він потрібен від початку
        self.rest = np.zeros(0, np.float32)
        self.current = None
        self.text = self.lang = ""
        self.service = None             # хто слухає (або слухав останнім)
        self.failed = self.over = False
        self._wake = threading.Event()
        self._stop = False
        self._lock = threading.Lock()

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="f7-live").start()
        return self

    def finish(self, t1):
        """Друге натискання: звук запитання закінчується в момент t1."""
        self.t1 = t1
        self._wake.set()

    def cancel(self):
        """Скасували, програма закривається або текст уже є: з'єднання закрити одразу."""
        self._stop = True
        with self._lock:
            cur = self.current
        if cur:
            cur.close()
        self._wake.set()

    @property
    def preview(self):
        cur = self.current
        return cur.preview if cur and not self.over else ""

    @property
    def device(self):
        return self.feed.device[0] if self.feed.device else ""

    # --- потік запитання
    def _run(self):
        try:
            self._work()
        except Exception as e:
            print("[F7 наживо] помилка:", repr(e))
            self.failed = True
        finally:
            with self._lock:
                cur, self._stop = self.current, True
            if cur:
                cur.close()
                self._report(cur)
            self.over = True
            if self.on_end:
                self.on_end()
            if self.text:
                self.service.learn()

    def _work(self):
        if not self._next():
            return
        ended = None                    # коли звук закінчився і про це сказано сервісу
        while not self._stop:
            now = self.clock()
            if ended is None:
                last = self.t1 is not None and now >= self.t1 + TAIL
                if self.t1 is None or now < self.t1 or last:
                    self._take(self.t1 if last else now, last)
                if last:
                    ended = time.monotonic()
                    self.current.finish()
                elif now - self.t0 > MAX_SECONDS:
                    print("[F7 наживо] запис надто довгий для з'єднання наживо - розпізнаю записане звичайним способом")
                    self.failed = True
                    return
            cur = self.current
            if cur.done:
                if ended is None:       # сервіс закінчив сам, раніше за людину: решти запитання він не почує
                    cur.error = Refusal(NET, phrase("сервис закрыл соединение"))
                else:
                    self.text, self.lang = cur.text, cur.lang
                    self.failed = not self.text
                    return
            if not cur.error and not cur.ready and time.monotonic() - cur.started > OPEN_TIMEOUT:
                cur.error = Refusal(NET, phrase("соединение не открылось за {n} с", n=f"{OPEN_TIMEOUT:.0f}"))
            if cur.error:
                # запитання вже закінчене - швидше розпізнати записаний шматок, ніж відкривати ще одне з'єднання
                if ended is not None or not self._next():
                    self.failed = True
                    return
                continue
            if ended is not None and time.monotonic() - ended > GIVE_UP:
                cur.error = Refusal(NET, phrase("сервис не прислал текст"))
                self.failed = True
                return
            if cur.sent - cur.counted > COUNT_EVERY * RATE:
                router.live_count(cur)
            self._wake.wait(TICK)
            self._wake.clear()

    def _next(self):
        """Перейти до наступного сервісу. Весь звук від початку він отримає, щойно відкриється."""
        old, new = self.current, self.streams()
        if new is None and old is None:
            self.failed = True
            return False
        if old:
            old.close()
            self._report(old)
        with self._lock:
            self.current = new
            if new is None or self._stop:
                self.current, self.failed = None, not self._stop
                return False
        self.service = new.service
        new.changed = self._wake.set
        for p in self.packets:
            new.push(p)
        new.start()
        return True

    def _take(self, now, final):
        self.rest = np.concatenate([self.rest, self.feed.read(now, final)])
        while len(self.rest) >= PACKET or final and len(self.rest):
            a, self.rest = self.rest[:PACKET], self.rest[PACKET:]
            pcm = to_pcm(a)
            self.packets.append(pcm)
            self.current.push(pcm)

    @staticmethod
    def _report(stream):
        """З'єднання закінчилося: врахувати надісланий звук, а відмову - паузою чи вимкненням сервісу."""
        router.live_count(stream)
        if stream.error:
            router.live_refused(stream.service, stream.error)
