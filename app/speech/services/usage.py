# -*- coding: utf-8 -*-
"""Учёт лимитов облачных сервисов: что уже отправлено, когда лимит обновится, кто на паузе и кто выключен.

Хранится в workspace/stt_usage.json и пишется ДО отправки: программа закрылась посреди запроса — он всё равно посчитан.
Время — обычные часы (time.time): лимиты сервисов считаются по суткам и переживают перезапуск."""

import datetime
import hashlib
import json
import os
import threading
import time
from typing import NamedTuple

from ...config import WORKDIR

PATH = os.path.join(WORKDIR, "stt_usage.json")
UTC, PACIFIC, MONTH = "utc", "pacific", "month"     # «окно» лимита — календарные сутки или месяц; число — последние N секунд
MINUTE, HOUR, DAY = 60, 3600, 86400
KEEP = 25 * HOUR                    # самые длинные сутки (перевод часов); старше не нужно
LECTURE_SHARE = 0.95                # пара уходит к следующему сервису, не дожидаясь отказа

# Виды отказов (что делает выбор — router.py)
LIMIT, MONEY, KEY, NET, BAD = "limit", "money", "key", "net", "bad"


class Limit(NamedTuple):
    what: str               # "requests" / "seconds"
    amount: float
    window: object          # секунды, UTC или PACIFIC
    reserve: float = 0      # сколько пара оставляет для F7
    ends: float = 0         # для MONTH: когда лимит обновится (сказал сам сервис)


clock = time.time
_lock = threading.RLock()
_data = None


# ---------------------------------------------------------------- файл

def _load():
    global _data
    if _data is None:
        try:
            with open(PATH, encoding="utf-8") as f:
                raw = json.load(f)
            _data = {sid: _entry(e) for sid, e in raw.items()}
        except FileNotFoundError:
            _data = {}
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as e:
            print("[распознавание] учёт лимитов повреждён, начинаю с нуля:", type(e).__name__)
            _data = {}
    return _data


def _entry(e):
    return {"key": str(e["key"]), "log": [[float(t), float(s)] for t, s in e["log"]], "total": float(e["total"]),
            "off": e["off"] if e["off"] in (MONEY, KEY) else "",
            "pause": {str(p): [str(k), float(t)] for p, (k, t) in e["pause"].items()}, "known": dict(e["known"])}


def _save():
    try:
        os.makedirs(os.path.dirname(PATH), exist_ok=True)
        with open(PATH + ".tmp", "w", encoding="utf-8") as f:
            json.dump(_data, f)
        os.replace(PATH + ".tmp", PATH)
    except OSError as e:
        print("[распознавание] учёт лимитов не записался:", type(e).__name__)


def forget():
    """Забыть прочитанное (тесты)."""
    global _data
    with _lock:
        _data = None


def _of(service):
    """Запись сервиса. Другой ключ — другой счёт: всё с нуля. Сам ключ в файл не попадает, только его отпечаток."""
    data, keys = _load(), service.secrets()
    mark = hashlib.sha256("\n".join(keys).encode()).hexdigest()[:12]
    if data.get(service.id, {}).get("key") != mark:
        new = {"key": mark, "log": [], "total": 0.0, "off": "", "pause": {}, "known": {}}
        if not all(keys):       # ключ убрали: вернут тот же — счёт продолжится
            return new
        data[service.id] = new
    return data[service.id]


# ---------------------------------------------------------------- календарные сутки

def _pacific_midnight(day):
    """Полночь в Калифорнии → время UTC. Летнее время: второе воскресенье марта — первое воскресенье ноября, перевод
    в 2 часа ночи, то есть полночь этих дней — ещё по старому времени. (Базы часовых поясов в Windows у Python нет.)"""
    def sunday(month, n):
        first = datetime.date(day.year, month, 1)
        return first + datetime.timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))
    summer = sunday(3, 2) < day <= sunday(11, 1)
    return datetime.datetime(day.year, day.month, day.day, 7 if summer else 8, tzinfo=datetime.timezone.utc).timestamp()


def day_bounds(zone, now):
    """→ (начало текущих суток лимита, начало следующих)."""
    day = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date()
    one = datetime.timedelta(days=1)
    if zone == UTC:
        start = now // DAY * DAY
        return start, start + DAY
    if now < _pacific_midnight(day):
        day -= one
    return _pacific_midnight(day), _pacific_midnight(day + one)


def month_bounds(ends, now):
    """→ (начало текущего месяца лимита, начало следующего): обновляется в одно и то же число, ends — одно из обновлений."""
    d = datetime.datetime.fromtimestamp(ends, datetime.timezone.utc)

    def at(n):
        year, month = divmod(d.year * 12 + d.month - 1 + n, 12)
        last = (datetime.date(year + month // 11, (month + 1) % 12 + 1, 1) - datetime.timedelta(days=1)).day
        return d.replace(year=year, month=month + 1, day=min(d.day, last)).timestamp()
    n = 0
    while at(n) <= now:
        n += 1
    while at(n - 1) > now:
        n -= 1
    return at(n - 1), at(n)


# ---------------------------------------------------------------- счёт

def record(service, seconds, live=False):
    """Запрос сейчас уйдёт. Короткий звук считается так, как его считает сервис (min_seconds). live — звук наживо:
    если у него свой лимит, в счёт обычного он не идёт."""
    with _lock:
        e, now = _of(service), clock()
        seconds = max(float(seconds), service.min_seconds)
        if not (live and service.live_own_limit):
            e["log"] = [x for x in e["log"] if now - service.keep < x[0] <= now + MINUTE] + [[now, seconds]]
        e["total"] += seconds
        _save()


def learn(service, **facts):
    """Запомнить, что сервис сообщил о своих лимитах (до смены ключа)."""
    with _lock:
        e = _of(service)
        if any(e["known"].get(k) != v for k, v in facts.items()):
            e["known"].update(facts)
            _save()


def known(service):
    with _lock:
        return dict(_of(service)["known"])


def _used(limit, log, now):
    """→ (сколько потрачено, [(время, цена)], когда обновится целиком или None)."""
    start, end = ((now - limit.window, None) if not isinstance(limit.window, str) else
                  month_bounds(limit.ends, now) if limit.window == MONTH else day_bounds(limit.window, now))
    items = [(t, 1 if limit.what == "requests" else s) for t, s in log if start < t <= now + MINUTE]
    return sum(c for _, c in items), items, end


def left(service, what, window):
    """Сколько ещё можно отправить по этому лимиту сервиса (what и window — как в Limit)."""
    with _lock:
        e = _of(service)
        lim = next(x for x in service.limits(e["known"]) if (x.what, x.window) == (what, window))
        return lim.amount - _used(lim, e["log"], clock())[0]


def _free_at(limit, log, need, cap, now):
    """Когда в лимит поместится ещё need; 0 — уже помещается."""
    used, items, end = _used(limit, log, now)
    if not items or used + need <= cap:
        return 0
    if end:
        return end
    for t, cost in sorted(items):
        used -= cost
        if used + need <= cap:
            break
    return t + limit.window + 1


def blocked(service, purpose, seconds=0):
    """Можно ли спрашивать сервис. None — да; иначе (вид отказа, когда снова можно или None — само не пройдёт).
    Пара останавливается по своему счёту заранее, F7 — только когда откажет сам сервис."""
    with _lock:
        e, now = _of(service), clock()
        if e["off"]:
            return e["off"], None
        kind, until = e["pause"].get(purpose, (LIMIT, 0))
        if not now < until <= now + KEEP:       # позже быть не может: перевели часы
            until = 0
        if purpose == "lecture":
            seconds = max(seconds, service.min_seconds)
            for lim in service.limits(e["known"]):
                cap = min(lim.amount * LECTURE_SHARE, lim.amount - lim.reserve)
                free = _free_at(lim, e["log"], 1 if lim.what == "requests" else seconds, cap, now)
                if free > until:
                    kind, until = LIMIT, free
        return (kind, until) if until else None


def refused(service, purposes, refusal):
    """Сервис отказал: пауза для этих задач или выключение для всех. → True, если сервис выключился только что."""
    with _lock:
        e = _of(service)
        if refusal.kind in (MONEY, KEY):
            fresh, e["off"] = e["off"] != refusal.kind, refusal.kind
        elif refusal.kind in (LIMIT, NET):
            fresh = False
            for p in purposes:
                e["pause"][p] = [refusal.kind, min(refusal.until, clock() + KEEP)]
        else:
            return False
        _save()
        return fresh


def answered(service, *purposes):
    """Сервис ответил: пауз больше нет. Без задач — проверка вручную: снять и выключение."""
    with _lock:
        e = _of(service)
        gone = [p for p in (purposes or list(e["pause"])) if e["pause"].pop(p, None)]
        if not purposes and e["off"]:
            gone, e["off"] = True, ""
        if gone:
            _save()


def status(service):
    """Для настроек: {off, limit — самый близкий к концу, left, until — когда обновится, blocked, net — не отвечает, minutes}."""
    with _lock:
        e, now = _of(service), clock()
        out = {"off": e["off"], "limit": None, "left": 0, "until": 0, "blocked": False, "minutes": e["total"] / 60,
               "net": any(k == NET and now < t <= now + KEEP for k, t in e["pause"].values())}
        share = 2
        for lim in service.limits(e["known"]):
            if lim.window == MINUTE:
                continue
            used, items, end = _used(lim, e["log"], now)
            left = max(0, lim.amount - used)
            if left / lim.amount < share:
                share = left / lim.amount
                out.update(limit=lim, left=left, until=end or (min(items)[0] + lim.window if items else 0), blocked=left <= 0)
        pauses = [t for k, t in e["pause"].values() if k == LIMIT and now < t <= now + KEEP]
        if pauses:
            out.update(blocked=True, until=max(pauses))
        return out
