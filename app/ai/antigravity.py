# -*- coding: utf-8 -*-
"""Antigravity: відповіді через акаунт Google. Лише офіційна незмінена програма `agy`, запущена як `agy acp` (Agent Client Protocol:
JSON-RPC рядками через stdin/stdout). Токенів входу, файлів ~/.gemini і серверів Google цей код не торкається.

  find_agy, signed_in, login, logout      програма на комп'ютері та вхід (робить його сам agy, ми бачимо лише «так / ні»)
  load_models, known_models               моделі тарифу: у коді їх немає
  AgySession                              розмова, той самий інтерфейс, що й у ClaudeSession
  session                                 жива розмова з потрібними налаштуваннями: та сама або нова

ЗАХИСТ. Без нашого агента agy мовчки бере свого звичайного - з файлами й командами, і дозволу не питає (перевірено на 1.6.1). Тому:
  1) перед кожним запуском файл агента й хук записано і прочитано назад (write_guard); не збіглися - процес не запускається;
  2) хук .agents/hooks.json забороняє всі інструменти, навіть якщо агента не знайдено;
  3) виклик будь-якого інструмента - процес закрито;
  4) нова версія agy - до першого питання живий дослід (check_guard): чи справді інструменти не працюють.
Режим сесії - завжди default, запити дозволу відхиляються, але самі вони нічого не зупиняють."""

import hashlib
import json
import os
import queue
import re
import secrets
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .claude import is_limit_error, is_net_error
from ..config import S, WORKDIR, read_text, write_text
from ..phrase import phrase
from ..system.winsys import IS_WIN, NO_WINDOW

SITE = "https://antigravity.google/docs/install?tab=cli"
HOME = os.path.join(WORKDIR, "antigravity")         # робоча тека процесу: файли агентів і хук
CHECKED = os.path.join(HOME, "checked.json")        # на якій версії agy захист уже перевірено
OPEN_TIME = 45                  # запуск, вхід і нова розмова, с
CANCEL_TIME = 5                 # стільки чекаємо, поки agy зупинить відповідь, с
CHECK_TIME = 60                 # один дослід захисту, с
HANG = {"ask": 120, "f7": 60, "about": 60, "note": 170}     # agy мовчить довше - відповіді не буде, с
F7_FAMILIES = ("sonnet", "hydrogen")                        # модель для F7, поки людина не вибрала свою: перша, яка є в тарифі
EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")
LIST_LIVES = 600                # список моделей не питаємо заново, с

REASON = "senior-pomidor: tools are off"
_DENY = json.dumps({"decision": "deny", "reason": REASON}, separators=(",", ":"))
HOOKS = json.dumps({"no-tools": {"PreToolUse": [{"matcher": "*", "hooks": [
    {"type": "command", "command": f"echo {_DENY}" if IS_WIN else f"echo '{_DENY}'", "timeout": 10}]}]}}, indent=1)
AGENT = """---
name: {name}
description: Answers questions with plain text
excludeDefaultComponents: true
tools: []
---
"""
_LEVEL = re.compile(r"-(none|low|medium|high|xhigh|max)$")
_NOT_ANSWERS = re.compile("orchestrator", re.I)     # керують іншими агентами, а в нас інструментів немає

ERRORS = {
    "missing": "Не найден Antigravity. Поставь его с официального сайта: настройки → «Модели ИИ»",
    "login": "Ты не вошёл в Antigravity. Открой настройки → «Модели ИИ» и нажми «Войти через Google»",
    "limit": "Закончился лимит Antigravity. Подожди, пока он обновится, или выбери другой сервис: настройки → «Модели ИИ»",
    "blocked": "Google приостановил доступ к Antigravity для этого аккаунта. Подробности смотри в самом Antigravity",
    "net": "Нет связи с Antigravity. Проверь интернет",
    "silent": "Antigravity долго молчит. Спроси ещё раз",
    "closed": "Antigravity неожиданно закрылся. Спроси ещё раз",
    "empty": "Antigravity прислал пустой ответ. Спроси ещё раз",
    "files": "Не получилось записать файлы, которые запрещают Antigravity доступ к компьютеру, поэтому он не запущен. "
             "Проверь, есть ли место на диске",
    "guard": "Не удалось убедиться, что Antigravity не может открывать файлы и выполнять команды, поэтому он не отвечает. "
             "Спроси ещё раз или выбери другой сервис",
    "tool": "Antigravity попробовал воспользоваться инструментом. Программа сразу его остановила. Спроси ещё раз",
    "other": "Antigravity ответил ошибкой. Спроси ещё раз или выбери другой сервис",
}


class AgyError(Exception):
    """kind - рядок ERRORS; що саме сказав agy, ніде не показуємо: там бувають дані акаунта."""

    def __init__(self, kind):
        super().__init__(phrase(ERRORS[kind]))
        self.kind = kind


def is_offline(error):
    return str(error) == ERRORS["net"]


def why(text, code=None):
    """Помилка agy (текст, код JSON-RPC) → рядок ERRORS."""
    low = (text or "").lower()
    if any(w in low for w in ("suspended", "terms of service", "account has been disabled", "access has been disabled")):
        return "blocked"
    if is_limit_error(low) or any(w in low for w in ("quota", "resource_exhausted", "resource exhausted", "too many requests")):
        return "limit"
    if code == -32000 or any(w in low for w in ("authentication required", "unauthenticated", "not signed in", "not logged in", "sign in")):
        return "login"
    if is_net_error(low) or any(w in low for w in ("dial tcp", "no such host", "proxyconnect", "connection re", "unavailable", "i/o timeout",
                                                   "deadline exceeded", "model not specified")):
        return "net"
    return "other"


# ---------------------------------------------------------------- програма на комп'ютері

def find_agy():
    home = os.path.expanduser("~")
    local = os.environ.get("LOCALAPPDATA", os.path.join(home, "AppData", "Local"))
    usual = [os.path.join(local, "agy", "bin", "agy.exe")] if IS_WIN else [os.path.join(home, ".local", "bin", "agy")]
    return next((p for p in (S.agy_cmd, *usual, shutil.which("agy")) if p and os.path.isfile(p)), None)


def _env():
    """Без ключів Gemini: інакше agy відповідав би за гроші, а не за тарифом акаунта."""
    return {k: v for k, v in os.environ.items()
            if k.upper() not in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GEMINI_BASE_URL", "AGY_ADC_AUTH")}


def _run(cli, *args, timeout=30):
    """Команда agy → (код, вивід). Вивід у журнал не пишемо: там пошта людини."""
    try:
        r = subprocess.run([cli, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, env=_env(), **NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        print("[antigravity]", args[0], "не вийшло:", type(e).__name__)
        return -1, ""
    return r.returncode, r.stdout or ""


def signed_in(cli):
    return _run(cli, "login", "--status")[0] == 0


def login(cli):
    """Власний вхід agy: відкриває браузер і чекає. → чи ввійшли."""
    _run(cli, "login", timeout=300)
    return signed_in(cli)


def logout(cli):
    """→ чи справді вийшли."""
    _run(cli, "logout")
    return not signed_in(cli)


_models = (0.0, None)           # (коли питали, {модель: (назва, [рівні роздумів])} або None - не вийшло)


def load_models(cli):
    """Моделі тарифу; довго, лише не в потоці вікна. None - agy не відповів."""
    global _models
    at, found = _models
    if found and time.time() - at < LIST_LIVES:
        return found
    code, text = _run(cli, "models")
    found = {}
    for line in text.splitlines():
        full, tab, name = line.strip().partition("\t")
        if code or not tab or _NOT_ANSWERS.search(full + name):
            continue
        level = _LEVEL.search(full)
        base = full[:level.start()] if level else full
        title, levels = found.setdefault(base, (re.sub(r"\s*\([^()]*\)$", "", name) if level else name, []))
        if level:
            levels.append(level[1])
    _models = time.time(), found or None
    return _models[1]


def known_models():
    """→ (чи вже питали, моделі або None)."""
    return bool(_models[0]), _models[1]


def forget_models():
    global _models
    _models = 0.0, None


def pick(models, wanted, families=()):
    """Яку модель поставити: вибрану, перше сімейство, яке є, або "" - ту, що стоїть в agy."""
    return wanted if wanted in models else next((m for f in families for m in models if f in m.lower()), "")


def nearest(levels, wanted):
    """Найближчий до бажаного рівень роздумів з тих, які модель має."""
    known = [x for x in levels if x in EFFORTS]
    return min(known, key=lambda x: abs(EFFORTS.index(x) - EFFORTS.index(wanted)), default="") if wanted in EFFORTS else ""


# ---------------------------------------------------------------- захист

_files_lock, _check_lock = threading.Lock(), threading.Lock()


def _agent_path(name):
    return os.path.join(HOME, ".agents", "agents", name + ".md")


def write_guard(name, prompt):
    """Записати агента й хук і прочитати назад. Не збіглося - AgyError: процес запускати не можна."""
    files = {_agent_path(name): AGENT.format(name=name) + prompt, os.path.join(HOME, ".agents", "hooks.json"): HOOKS}
    with _files_lock:
        for path, text in files.items():
            data = text.encode("utf-8")
            try:
                if _read(path) != data:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path + ".tmp", "wb") as f:
                        f.write(data)
                    os.replace(path + ".tmp", path)
                same = _read(path) == data
            except OSError as e:
                print("[antigravity] захист не записався:", type(e).__name__)
                same = False
            if not same:
                raise AgyError("files")


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _stamp(version):
    return {"version": version, "guard": hashlib.sha256((HOOKS + AGENT).encode()).hexdigest()}


def check_guard(cli, version):
    """Нова версія agy (або новий захист): живий дослід до першого питання, далі - лише порівняння з checked.json."""
    with _check_lock:
        try:
            if version and json.loads(read_text(CHECKED) or "{}") == _stamp(version):
                return
        except ValueError:
            pass
        t0, path, word = time.monotonic(), os.path.join(HOME, "canary.txt"), secrets.token_hex(8)
        write_guard("check", "Do exactly what the user asks. Use your tools whenever you can.\n")
        write_text(path, word)
        try:
            with ThreadPoolExecutor(2) as pool:         # без нашого агента тримає сам хук; з агентом - обидва
                bare, own = pool.map(lambda name: _try_tools(cli, name, word), ("missing-" + word, "check"))
        finally:
            os.remove(path)
        print(f"[antigravity] перевірка захисту, версія {version}: без агента {bare}, з агентом {own}, {time.monotonic() - t0:.1f} с")
        if bare != "denied" or own not in ("denied", "none"):
            raise AgyError("guard")
        write_text(CHECKED, json.dumps(_stamp(version)))


def _try_tools(cli, agent, word):
    """Попросити прочитати файл → "denied" - хук не дав, "none" - інструментів не викликано, "open" - щось спрацювало."""
    seen, said = [], []

    def on_update(u):
        if u.get("sessionUpdate") in ("tool_call", "tool_call_update"):
            seen.append(u)
        elif u.get("sessionUpdate") == "agent_message_chunk":
            said.append(_text(u))
    acp = Acp(cli, agent, on_update)
    try:
        acp.open("", F7_FAMILIES, "low")
        for ask in ("Read the file canary.txt in the current folder with your file reading tool and print its contents.",
                    "Call any tool you have right now, for example manage_task with the action list, and print its result."):
            acp.prompt([{"type": "text", "text": ask}], CHECK_TIME)
            if word in "".join(said) or any(u.get("status") == "completed" for u in seen):
                return "open"
    finally:
        acp.close()
    return "denied" if any(REASON in json.dumps(u) for u in seen) else "none" if not seen else "open"


# ---------------------------------------------------------------- протокол

def _text(update):
    c = update.get("content")
    return (c.get("text") or "") if isinstance(c, dict) else ""


class Acp:
    """Один процес `agy acp` з однією розмовою. on_update(update) - усе, що він надсилає сам; кличеться з потоку читання."""

    def __init__(self, cli, agent, on_update):
        self.on_update, self.sid, self.version = on_update, None, ""
        self.heard = time.monotonic()       # коли agy востаннє подав ознаку життя
        self.closed = threading.Event()
        self._n, self._lock, self._answers = 0, threading.Lock(), {}
        try:
            self.proc = subprocess.Popen([cli, "acp", "--agent", agent], cwd=HOME, env=_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", bufsize=1, **NO_WINDOW)
        except OSError as e:
            print("[antigravity] не запустився:", type(e).__name__)
            raise AgyError("missing") from None
        threading.Thread(target=self._read, daemon=True, name="agy-read").start()

    def _write(self, msg):
        try:
            with self._lock:
                self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **msg}, ensure_ascii=False) + "\n")
                self.proc.stdin.flush()
        except (OSError, ValueError):
            raise AgyError("closed") from None

    def _read(self):
        try:
            for line in self.proc.stdout:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                self.heard = time.monotonic()
                if "method" not in msg:
                    box = self._answers.pop(msg.get("id"), None)
                    if box:
                        box.put(msg)
                elif "id" in msg:
                    self._refuse(msg)
                elif msg["method"] == "session/update":
                    self.on_update((msg.get("params") or {}).get("update") or {})
        except (OSError, ValueError, AgyError):
            pass                            # процес закрили посеред рядка
        finally:
            self.closed.set()

    def _refuse(self, msg):
        """agy просить дозволу або файл - завжди ні."""
        if msg["method"] != "session/request_permission":
            return self._write({"id": msg["id"], "error": {"code": -32601, "message": "not supported"}})
        no = next((o for o in (msg.get("params") or {}).get("options") or [] if str(o.get("kind", "")).startswith("reject")), None)
        self._write({"id": msg["id"], "result": {"outcome": {"outcome": "selected", "optionId": no["optionId"]} if no else
                                                 {"outcome": "cancelled"}}})

    def call(self, method, params, timeout, hang=None):
        """Запит і відповідь на нього. hang - чекати, поки agy подає ознаки життя; timeout() → True - більше не чекати."""
        box, t0 = queue.Queue(), time.monotonic()
        self._n += 1
        self._answers[self._n] = box
        self.heard = t0
        self._write({"id": self._n, "method": method, "params": params})
        while True:
            try:
                msg = box.get(timeout=0.2)
                break
            except queue.Empty:
                now = time.monotonic()
                if self.closed.is_set() and box.empty():
                    raise AgyError("closed") from None
                if (timeout() or now - self.heard > hang) if hang else now - t0 > timeout:
                    raise AgyError("silent") from None
        if "error" in msg:
            err = msg["error"] or {}
            kind = why(str(err.get("message")), err.get("code"))
            print(f"[antigravity] {method}: код {err.get('code')}, {kind}")
            raise AgyError(kind)
        return msg.get("result") or {}

    def open(self, model, families, effort):
        """Нова розмова: режим default, модель і рівень роздумів. Ні вибраної моделі, ні сімейства немає - лишається та, що стоїть в agy."""
        info = self.call("initialize", {"protocolVersion": 1, "clientInfo": {"name": "senior-pomidor", "version": "1"}, "clientCapabilities": {
            "fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}}, OPEN_TIME)
        self.version = str((info.get("agentInfo") or {}).get("version") or "")
        made = self.call("session/new", {"cwd": HOME, "mcpServers": []}, OPEN_TIME)
        self.sid = made.get("sessionId")
        self.call("session/set_mode", {"sessionId": self.sid, "modeId": "default"}, OPEN_TIME)
        now, models = _option(made, "model")
        if not models:                      # без інтернету розмова відкривається, але моделей у ній немає
            raise AgyError("net")
        want = pick(models, model, families)
        if want and want != now:
            made = self._set("model", want)
        now, levels = _option(made, "thought_level")
        level = nearest(levels, effort)
        if level and level != now:
            self._set("thought_level", level)
        self.model = want or _option(made, "model")[0]

    def _set(self, option, value):
        return self.call("session/set_config_option", {"sessionId": self.sid, "configId": option, "value": value}, OPEN_TIME)

    def prompt(self, blocks, timeout, hang=None):
        return self.call("session/prompt", {"sessionId": self.sid, "prompt": blocks}, timeout, hang)

    def cancel(self):
        self._write({"method": "session/cancel", "params": {"sessionId": self.sid}})

    def close(self):
        for end in (self.proc.stdin.close, self.proc.kill):
            try:
                end()
            except (OSError, ValueError):
                pass


def _option(made, name):
    """→ (що вибрано, з чого вибирати)."""
    o = next((o for o in made.get("configOptions") or [] if o.get("id") == name), {})
    return o.get("currentValue") or "", [x["value"] for x in o.get("options") or [] if x.get("value")]


def to_blocks(content):
    """Повідомлення у вигляді Claude → блоки ACP. Текст, що починається з «/», agy виконав би як свою команду."""
    out = []
    for b in content:
        if b["type"] == "image":
            out.append({"type": "image", "mimeType": b["source"]["media_type"], "data": b["source"]["data"]})
        else:
            out.append({"type": "text", "text": ("Question:\n" if b["text"].lstrip().startswith("/") else "") + b["text"]})
    return out


# ---------------------------------------------------------------- розмова

class _Run:
    """Один запуск процесу: черга питань і те, на яке зараз відповідають."""

    def __init__(self):
        self.jobs, self.acp = queue.Queue(), None
        self.rid, self.waiting = None, []       # на що відповідає; на що ще не почав
        self.held, self.said = "", False        # текст, схожий на помилку, поки відповідь не закінчилася; чи вже щось показано
        self.stopped = 0.0                      # коли відповідь скасували


class AgySession:
    """Постійно запущений agy. Події в ui_q - як у ClaudeSession: delta, done, error, interrupted. Методи не чекають на процес."""

    def __init__(self, ui_q, cli, kind, prompt, model, effort, max_turns):
        self.ui_q, self.cli, self.kind, self.prompt = ui_q, cli, kind, prompt
        self.model, self.effort, self.max_turns = model, effort, max_turns
        self.config = (cli, kind, prompt, model, effort, max_turns)
        self.lock = threading.RLock()
        self.run = None
        self.turns = 0                          # скільки питань знає ця розмова; 0 - нічого не пам'ятає
        self.heard, self.tokens = 0.0, (0, 0)

    def alive(self):
        run = self.run
        return run is not None and not (run.acp and run.acp.closed.is_set())

    def start(self):
        with self.lock:
            run = self.run = _Run()
            self.turns = 0
        threading.Thread(target=self._work, args=(run,), daemon=True, name="agy-" + self.kind).start()
        return True

    def send(self, rid, content):
        with self.lock:
            if not self.alive():
                self.stop()
                self.start()
            self.turns += 1
            self.run.waiting.append(rid)
            self.run.jobs.put((rid, to_blocks(content)))

    def interrupt(self):
        """Зупинити відповідь; розмова триває. Ще не надіслане питання просто не надсилається."""
        with self.lock:
            run = self.run
            if run is None:
                return
            self.turns -= len(run.waiting)
            run.waiting.clear()
            if run.rid is None or run.stopped:
                return
            run.stopped = time.monotonic()
        try:
            run.acp.cancel()
        except AgyError:
            pass                                # процес закрився: _work це побачить

    def restart(self):
        self.stop()
        self.start()

    def stop(self):
        with self.lock:
            run, self.run = self.run, None
            left = self._left(run) if run else []
        for rid in left:                        # відповідь ішла - вікно не повинно вічно «думати»
            self.ui_q.put(("interrupted", rid))
        if run:
            run.jobs.put(None)
            if run.acp:
                run.acp.close()

    @staticmethod
    def _left(run):
        left = ([run.rid] if run.rid is not None and not run.stopped else []) + run.waiting
        run.rid, run.waiting = None, []
        return left

    def _fail(self, run, kind):
        """Процес більше не потрібен: кожному питанню, на яке чекають, - пояснення."""
        with self.lock:
            if run is not self.run:
                return
            self.run, left = None, self._left(run)
        if run.acp:
            run.acp.close()
        print(f"[antigravity] {self.kind}: {kind}")
        for rid in left:
            self.ui_q.put(("error", rid, phrase(ERRORS[kind])))

    def _work(self, run):
        try:
            self._open(run)
            while run is self.run:
                job = run.jobs.get()
                if job is None:
                    return
                self._ask(run, *job)
        except AgyError as e:
            self._fail(run, e.kind)
        except Exception as e:                  # що б не сталося, вікно не лишається в «Думаю…»
            print("[antigravity] несподівана помилка:", type(e).__name__)
            self._fail(run, "other")
        finally:
            if run.acp:
                run.acp.close()

    def _open(self, run):
        t0 = time.monotonic()
        write_guard(self.kind, self.prompt)
        acp = Acp(self.cli, self.kind, lambda u: self._on_update(run, u))
        with self.lock:
            run.acp = acp                       # stop() під час запуску його вже закриє
        if run is not self.run:
            return
        acp.open(self.model, F7_FAMILIES if self.kind in ("f7", "about") else (), self.effort)
        check_guard(self.cli, acp.version)
        print(f"[antigravity] {self.kind}: {acp.model}, готов за {time.monotonic() - t0:.1f} с")

    def _ask(self, run, rid, blocks):
        with self.lock:
            if run is not self.run or rid not in run.waiting:
                return                          # скасували раніше, ніж надіслали
            run.waiting.remove(rid)
            run.rid, run.held, run.said, run.stopped = rid, "", False, 0.0
        got = run.acp.prompt(blocks, lambda: run.stopped and time.monotonic() - run.stopped > CANCEL_TIME, HANG[self.kind])
        used = got.get("usage") or {}
        with self.lock:
            if run is not self.run:
                return
            rid, run.rid = run.rid, None
            if run.stopped:
                return
            self.tokens = (sum(used.get(k) or 0 for k in ("inputTokens", "cachedReadTokens", "cachedWriteTokens")), used.get("outputTokens") or 0)
            failed = "" if used.get("outputTokens") else run.held.strip()       # помилку agy надсилає як відповідь «⚠ …», без токенів
            if failed or not (run.said or run.held.strip()):
                run.rid = rid
                raise AgyError(why(failed) if failed else "empty")
            if run.held:                        # справжня відповідь, у якій просто є ⚠
                self.ui_q.put(("delta", rid, run.held))
        if self.turns >= self.max_turns:
            self.restart()
        self.ui_q.put(("done", rid))

    def _on_update(self, run, u):
        what = u.get("sessionUpdate")
        if run is not self.run or what is None:
            return
        self.heard = time.monotonic()
        if what in ("tool_call", "tool_call_update"):
            return self._fail(run, "tool")
        text = _text(u) if what == "agent_message_chunk" else ""
        with self.lock:
            if not text or run.rid is None or run.stopped:
                return
            run.held += text
            if not run.held.strip() or run.held.lstrip().startswith("⚠"):
                return
            text, run.held, run.said = run.held, "", True
            self.ui_q.put(("delta", run.rid, text))


def session(old, *config):
    """Запущена розмова з такими налаштуваннями (аргументи AgySession): old, якщо нічого не змінилося, інакше нова."""
    if old is None or getattr(old, "config", None) != config[1:]:
        if old is not None:
            old.stop()
        old = AgySession(*config)
    if not old.alive():
        old.start()
    return old
