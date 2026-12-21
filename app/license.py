# -*- coding: utf-8 -*-
"""Премиум-ключ: ввод, проверка на сервере ключей, отпечаток компьютера.

Ключ проверяет только сервер (в программе нет «формулы» ключа — подделать нечего). Программа хранит ключ и
последний ответ сервера в workspace/license.json; без интернета премиум держится ещё OFFLINE_DAYS дней после
последней удачной проверки. Настоящая защита платных функций — на сервере: всё платное (доступ к ИИ без ключа и т. п.)
будет идти через сервер, и он каждый раз проверяет ключ."""

import hashlib
import json
import os
import time
import urllib.error
import urllib.request

from .config import S, WORKDIR

LICENSE_PATH = os.path.join(WORKDIR, "license.json")
OFFLINE_DAYS = 3

ERRORS = {
    "bad_format": "Ключ введён неправильно — скопируй его из бота целиком (вида CO-XXXXX-XXXXX-XXXXX-XXXXX).",
    "not_found": "Такого ключа нет. Проверь, что скопировал его целиком, или получи новый в боте.",
    "revoked": "Этот ключ отключён. Напиши в поддержку в боте.",
    "expired": "Срок ключа закончился — продли подписку в боте.",
    "too_many_devices": "Ключ уже работает на двух компьютерах — больше нельзя. Напиши в поддержку, если сменил компьютер.",
    "not_activated": "Ключ ещё не включён на этом компьютере — нажми «Активировать».",
    "rate_limited": "Слишком много попыток подряд — подожди 10 минут.",
    "bad_device": "Не получилось определить этот компьютер.",
}


def device_id():
    """Отпечаток компьютера: из номера установки Windows и имени пользователя (сами они не отправляются)."""
    guid = ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                            0, winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)) as k:
            guid = winreg.QueryValueEx(k, "MachineGuid")[0]
    except Exception:
        import uuid
        guid = str(uuid.getnode())
    raw = f"senior-pomidor|{guid}|{os.environ.get('USERNAME', '')}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def load():
    try:
        with open(LICENSE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(data):
    os.makedirs(WORKDIR, exist_ok=True)
    with open(LICENSE_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def dev_mode():
    """Рядом лежит server/ — компьютер разработчика (в установленной программе и на GitHub этой папки нет)."""
    return os.path.isfile(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                       "server", "license_server.py"))


def available():
    """Премиум уже можно купить? Пока бота нет — вкладка «Премиум» показывает только «Скоро»."""
    return bool(S.license_bot) or dev_mode() or bool(load().get("key"))


def forget():
    try:
        os.remove(LICENSE_PATH)
    except OSError:
        pass


def _post(path, payload, timeout=12):
    url = (S.license_server or "").rstrip("/") + path
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read() or b"{}")
        except ValueError:
            return {"ok": False, "error": f"http_{e.code}"}


def activate(key):
    """Включить ключ на этом компьютере. → (успех, текст для окна)."""
    return _ask("/api/activate", key)


def check():
    """Проверить сохранённый ключ (при запуске программы). → (успех, текст)."""
    key = load().get("key")
    if not key:
        return False, "Ключ не введён."
    return _ask("/api/check", key)


def _ask(path, key):
    key = (key or "").strip()
    if not key:
        return False, "Вставь ключ из бота."
    try:
        r = _post(path, {"key": key, "device": device_id()})
    except (urllib.error.URLError, TimeoutError, OSError):
        st = load()
        if st.get("key") == key and st.get("ok") and time.time() - st.get("checked", 0) < OFFLINE_DAYS * 86400:
            return True, "Нет связи с сервером ключей — премиум пока работает по последней проверке."
        return False, "Нет связи с сервером ключей. Проверь интернет и попробуй ещё раз."
    if r.get("ok"):
        save({"key": key, "ok": True, "plan": r.get("plan"), "plan_title": r.get("plan_title"),
              "expires": r.get("expires"), "devices": r.get("devices"), "max_devices": r.get("max_devices"),
              "models": r.get("models") or [], "limits": r.get("limits", ""), "checked": time.time()})
        return True, describe()
    err = r.get("error", "")
    if path == "/api/check" and err != "rate_limited":
        # сохранённый ключ больше не действует (истёк, отозван…) — премиум выключается
        save({"key": key, "ok": False, "error": err, "checked": time.time()})
    # неудачная активация нового ключа ничего не портит: прежний ключ (если был) остаётся
    return False, ERRORS.get(err, "Сервер ключей ответил ошибкой: " + (err or "неизвестно"))


def is_premium():
    st = load()
    if not st.get("ok"):
        return False
    if st.get("expires") and st["expires"] < time.time():
        return False
    return time.time() - st.get("checked", 0) < OFFLINE_DAYS * 86400


def describe():
    """Строка состояния для окна настроек."""
    st = load()
    if not st.get("key"):
        return "Ключ не введён — бесплатная версия."
    if not st.get("ok"):
        return ERRORS.get(st.get("error", ""), "Ключ не действует.")
    until = time.strftime("%d.%m.%Y", time.localtime(st["expires"])) if st.get("expires") else "?"
    models = ", ".join(m.get("title", "") for m in st.get("models") or [])
    return (f"Премиум включён: {st.get('plan_title') or st.get('plan')}, до {until}."
            + (f" Модели: {models}." if models else "")
            + (f" Лимит: {st['limits']}." if st.get("limits") else "")
            + f" Компьютеров с этим ключом: {st.get('devices', 1)} из {st.get('max_devices', 2)}.")


def models():
    """Модели, доступные по ключу: [{"id", "title"}] (пусто — премиума нет)."""
    return (load().get("models") or []) if is_premium() else []


def masked():
    k = load().get("key", "")
    return (k[:3] + "…" + k[-5:]) if len(k) > 10 else ""
