# -*- coding: utf-8 -*-
"""Кто распознаёт: по порядку ORDER, первый подключённый сервис, который может. Решение — здесь, счёт лимитов — usage.py.

transcribe(audio, purpose) — единственный вход для остальной программы. purpose — "lecture" (пара), "tail" (её последние секунды),
"f7" или "mic" (голосовые команды). Когда облако не может: "f7" и "mic" распознаёт компьютер, остальные получают Unavailable — чем
заняться дальше, решает тот, кто расшифровывает.

Паузы у каждой задачи свои; ключ не подошёл или кредит кончился — сервис выключен для всех. Два разных сервиса подряд без связи —
значит, нет интернета: остальных не спрашиваем."""

import time
from typing import NamedTuple

import numpy as np

from ...config import S
from ...phrase import phrase
from . import LOCAL, ORDER, service, services, usage
from .base import KEY, LIMIT, MONEY, NET, NET_PAUSE, RATE, Refusal

__all__ = ["transcribe", "Unavailable", "Result", "connect", "connected", "enabled", "line", "ask", "check", "service", "services"]

SAME_BREAK = 120        # отказы связи дальше друг от друга — уже не «подряд»


class Result(NamedTuple):
    segments: list          # [(start, end, текст)], секунды от начала звука; тишина — пустой список
    language: str
    service: str            # id сервиса или "local"
    model: str


class Unavailable(Exception):
    """Облако сейчас не распознает. retry_at — время (time.time()), когда пробовать снова; None — само не пройдёт.
    reason: "limit", "offline" — подождать; "none" — нет работающего сервиса; "bad" — этот звук не принял никто;
    "local" — в настройках «Только на компьютере»."""

    def __init__(self, reason, retry_at=None):
        super().__init__(WHY[reason])
        self.reason, self.retry_at = reason, retry_at


WHY = {
    "limit": "Лимиты облачных сервисов закончились",
    "offline": "Нет связи с облачными сервисами",
    "none": "Ни один облачный сервис сейчас не работает",
    "bad": "Облачные сервисы не приняли эту запись",
    "local": "Облачные сервисы выключены в настройках",
}
ON_COMPUTER = {
    "limit": "Лимиты облачных сервисов закончились — пока распознаю на компьютере.",
    "offline": "Нет связи с облачными сервисами — распознаю на компьютере.",
    "none": "Ни один облачный сервис сейчас не работает — распознаю на компьютере. Проверь их в настройках → "
            "«Распознавание речи».",
    "bad": "Облачные сервисы не приняли эту запись — распознаю на компьютере.",
}

_local = None               # распознавание на компьютере: (audio, язык, термины) → (сегменты, язык, модель)
_notice = lambda text: None     # noqa: E731 — сообщение для окна
_net = {}                   # задача → (id сервиса, который не ответил последним, когда, до какого времени считаем, что интернета нет)
_said = {}                  # задача → о чём уже предупредили (снова — только после удачного ответа облака)


def connect(local, notice):
    global _local, _notice
    _local, _notice = local, notice


def enabled(s):
    return S.stt_services.get(s.id) is True


def _cloud_on(purpose=None):
    """У команд есть и свой выключатель; «Компьютер» наверху страницы выключает облако для всего."""
    return S.listen_stt_engine == "cloud" and (purpose != "mic" or S.mic_stt_engine == "cloud")


def connected(purpose=None):
    """Сервисы, которым можно отправлять звук: облако включено, есть ключ и разрешение. Паузы здесь не важны."""
    if not _cloud_on(purpose):
        return []
    row = services() if purpose is None else [service(sid) for sid in ORDER[purpose] if sid != LOCAL]
    return [s for s in row if enabled(s) and s.has_key()]


def next_service(purpose, tried=()):
    """Кого спросят следующим: первый по порядку подключённый сервис, которого ещё не пробовали и который не на паузе."""
    return next((s for s in connected(purpose) if s.id not in tried and not usage.blocked(s, purpose)), None)


def _offline(purpose):
    """До какого времени считаем, что интернета нет; 0 — есть."""
    until, now = _net.get(purpose, ("", 0, 0))[2], usage.clock()
    return until if now < until <= now + NET_PAUSE else 0


def line(task):
    """Для настроек: кто распознаёт "f7", "lecture" или "mic", по порядку → [(id, распознаёт ли сейчас, пауза)]. Пауза — (вид отказа,
    до какого времени) или None. Выключенных (ключ не подошёл, кредит кончился) здесь нет."""
    first = {}                                      # сервис → задача, с которой до него доходит очередь: F7 — сначала наживо
    for purpose in ("live", "f7") if task == "f7" else (task,):
        for s in connected(purpose):
            first.setdefault(s, purpose)

    def stop(s, purpose):
        return usage.blocked(s, purpose) or (_offline(purpose) and (NET, _offline(purpose))) or None
    stops = {s: stop(s, purpose) for s, purpose in first.items()}
    working = [s for s in first if not stops[s] or stops[s][1]]
    now = live_next() if task == "f7" else None
    now = now or next((s for s in connected(task) if not stop(s, task)), None)
    out = [(s.id, s is now, None if s is now else stops[s]) for s in working]
    if task != "lecture" or S.lecture_limit == "local" or not working:      # «ждать» некого — пару распознаёт компьютер
        out.append((LOCAL, now is None, None))
    return out


def _tidy(segments, length):
    out = []
    for start, end, text in segments:
        start = min(max(float(start), 0.0), length)
        if (text or "").strip():
            out.append((start, min(max(float(end), start), length), text.strip()))
    return out


def ask(s, audio, language=None, terms=()):
    """Спросить один сервис, не глядя на паузы. Не вышло — Refusal. Язык вышел не из разрешённых — второй запрос,
    уже с первым разрешённым."""
    t0 = time.monotonic()
    length = len(audio) / RATE
    segs, lang = s.transcribe(audio, language, terms)
    allowed = S.listen_languages
    if not language and lang and lang not in allowed and _tidy(segs, length):
        segs, lang = s.transcribe(audio, allowed[0], terms)
    print(f"[распознавание] {s.id} · {s.model()}: {length:.1f} с звука, отправка + распознавание {time.monotonic() - t0:.2f} с")
    return Result(_tidy(segs, length), lang, s.id, s.model())


def _refused(s, purposes, e):
    print(f"[распознавание] {s.id} отказал ({e.kind}): {e}")
    if usage.refused(s, purposes, e):
        _notice(phrase("Ключ {name} не подошёл — сервис выключен, пока не поменяешь ключ." if e.kind == KEY else
                       "Кредит {name} закончился — сервис выключен. Пополнишь — нажми «Проверить» в настройках.", name=s.title))
        return True
    return False


def _cloud(audio, purpose, language, terms):
    """→ Result или Unavailable (исключением)."""
    if not _cloud_on(purpose):
        raise Unavailable("local")
    waits, bad = [], False
    for s in connected(purpose):
        now = usage.clock()
        last, when, _ = _net.get(purpose, ("", 0, 0))
        if _offline(purpose):
            raise Unavailable("offline", _offline(purpose))
        stop = usage.blocked(s, purpose, len(audio) / RATE)
        if stop:
            waits.append(stop)
            continue
        try:
            out = ask(s, audio, language, terms)
        except Refusal as e:
            now = usage.clock()
            if _refused(s, (purpose,), e):
                _said[purpose] = "none"         # про выключенный сервис уже сказано
            if e.kind == NET:
                two = last and last != s.id and now - when < SAME_BREAK
                _net[purpose] = (s.id, now, e.until if two else 0)
            else:
                _net.pop(purpose, None)
            waits += [(e.kind, e.until)] if e.kind in (LIMIT, NET) else []
            bad = bad or e.kind not in (LIMIT, NET, KEY, MONEY)
            continue
        _net.pop(purpose, None)
        _said.pop(purpose, None)
        usage.answered(s, purpose)
        return out
    if _offline(purpose):
        raise Unavailable("offline", _offline(purpose))
    times = [until for _, until in waits if until]
    if times:
        raise Unavailable("limit" if any(k == LIMIT for k, _ in waits) else "offline", min(times))
    raise Unavailable("bad" if bad else "none")


def transcribe(audio, purpose, language=None, terms=(), local=None):
    """audio — float32, 16 кГц, моно; language — код или None (определит сервис); terms — термины списком; local — кто распознаёт
    на компьютере (без него — модель F7, см. connect). → Result."""
    audio = np.asarray(audio, dtype=np.float32)
    terms = list(dict.fromkeys(t.strip() for t in terms if t.strip()))
    try:
        return _cloud(audio, purpose, language, terms)
    except Unavailable as e:
        if LOCAL not in ORDER[purpose]:
            raise
        if e.reason in ON_COMPUTER and connected(purpose) and _said.get(purpose) != e.reason:
            _said[purpose] = e.reason
            _notice(ON_COMPUTER[e.reason])
    segs, lang, model = (local or _local)(audio, language, terms)
    return Result(_tidy(segs, len(audio) / RATE), lang or "", LOCAL, model)


# ---------------------------------------------------------------- наживо (app/speech/live.py)

TIMES = 20      # за сколько последних вопросов показывать среднее время


def live_next(tried=()):
    """Кому отдать вопрос наживо."""
    return next_service("live", tried)


def live_count(stream):
    """Учесть звук, отправленный с прошлого раза."""
    secs, stream.counted = (stream.sent - stream.counted) / RATE, stream.sent
    if secs > 0:
        usage.record(stream.service, secs, live=True)


def live_refused(s, e):
    _refused(s, ("live",), e)


def live_answered(s, seconds):
    """Текст пришёл через seconds после нажатия «закончить»."""
    usage.answered(s, "live")
    usage.learn(s, live_times=[*usage.known(s).get("live_times", []), round(seconds, 2)][-TIMES:])


def live_time(s):
    """Среднее время последних вопросов, с; None — их ещё не было."""
    times = usage.known(s).get("live_times")
    return sum(times) / len(times) if times else None


def check(s):
    """«Проверить»: 2 секунды тихого гудка → сколько секунд ждали. Удачно — сервис снова в работе. Отказ — Refusal."""
    t = np.arange(RATE * 2) / RATE
    t0 = time.monotonic()
    try:
        s.transcribe((0.1 * np.sin(2 * np.pi * 330 * t)).astype(np.float32), S.listen_languages[0], [])
    except Refusal as e:
        if e.kind == LIMIT:         # ключ и счёт в порядке — выключенный сервис снова в работе
            usage.answered(s)
        usage.refused(s, tuple(ORDER), e)
        raise
    usage.answered(s)
    _net.clear()
    _said.clear()
    return time.monotonic() - t0
