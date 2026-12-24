# -*- coding: utf-8 -*-
"""Підставний agy для тестів: `acp`, `login --status`, `models`. Справжніх запитів немає.

Поведінку задає state.json поруч із програмою (тека - перший аргумент): version, signed, online, open (захист не діє), families.
Що робити з питанням, каже слово в ньому (WORDS). Усе отримане - рядками в <номер процесу>.jsonl."""

import json
import os
import sys
import threading
import time

DIR, ARGS = sys.argv[1], sys.argv[2:]
STATE = {"version": "1.0", "signed": True, "online": True, "open": False, "families": ["gemini-neon", "gemini-hydrogen", "claude-sonnet"]}
try:
    STATE.update(json.load(open(os.path.join(DIR, "state.json"), encoding="utf-8")))
except FileNotFoundError:
    pass
LEVELS = ["low", "medium", "high"]
out, lock = sys.stdout, threading.Lock()


def log(**what):
    with open(os.path.join(DIR, f"{os.getpid()}.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"pid": os.getpid(), "at": time.time(), **what}, ensure_ascii=False) + "\n")


def send(**msg):
    with lock:
        out.write(json.dumps({"jsonrpc": "2.0", **msg}, ensure_ascii=False) + "\n")
        out.flush()


def update(kind, **what):
    send(method="session/update", params={"sessionId": "s1", "update": {"sessionUpdate": kind, **what}})


def say(text):
    update("agent_message_chunk", content={"type": "text", "text": text})


def tool(name, status, output):
    update("tool_call", toolCallId="t1", title=name, status="in_progress")
    update("tool_call_update", toolCallId="t1", status=status, rawOutput=output)


class Fake:
    def __init__(self):
        self.agent = ARGS[ARGS.index("--agent") + 1]
        self.config = {"model": STATE["families"][0] if STATE["online"] else None, "thought_level": "high"}
        self.stop, self.asked, self.answers = threading.Event(), 0, {}
        path = os.path.join(".agents", "agents", self.agent + ".md")
        self.prompt = open(path, encoding="utf-8").read().split("---\n", 2)[2] if os.path.isfile(path) else None
        try:
            hook = json.load(open(os.path.join(".agents", "hooks.json"), encoding="utf-8"))["no-tools"]["PreToolUse"][0]
            self.denied = hook["matcher"] == "*" and json.loads(hook["hooks"][0]["command"].partition(" ")[2])["reason"]
        except (OSError, KeyError, ValueError):
            self.denied = ""
        log(start=self.agent, prompt=self.prompt)

    def options(self):
        if not self.config["model"]:
            return []
        return [{"id": "model", "currentValue": self.config["model"], "options": [{"value": m} for m in STATE["families"]]},
                {"id": "thought_level", "currentValue": self.config["thought_level"], "options": [{"value": x} for x in LEVELS]}]

    def handle(self, m):
        method, p, reply = m.get("method"), m.get("params") or {}, lambda **r: send(id=m["id"], **r)
        if method is None:
            self.answers[m["id"]] = m
        elif method == "initialize":
            reply(result={"protocolVersion": 1, "agentInfo": {"name": "fake", "version": STATE["version"]}})
        elif method == "session/new":
            reply(**({"result": {"sessionId": "s1", "configOptions": self.options()}} if STATE["signed"] else
                     {"error": {"code": -32000, "message": "Authentication required for someone@example.com"}}))
        elif method == "session/set_mode":
            log(mode=p["modeId"])
            reply(result={})
        elif method == "session/set_config_option":
            self.config[p["configId"]] = p["value"]
            reply(result={"configOptions": self.options()})
        elif method == "session/cancel":
            self.stop.set()
        elif method == "session/prompt":
            threading.Thread(target=self.ask, args=(p["prompt"], reply), daemon=True).start()

    def ask(self, blocks, reply):
        self.stop.clear()
        self.asked += 1
        text = "\n".join(b["text"] for b in blocks if b["type"] == "text")
        log(agent=self.agent, asked=text, images=[b["mimeType"] for b in blocks if b["type"] == "image"], n=self.asked, **self.config)
        done = lambda why="end_turn", tokens=5: reply(result={"stopReason": why, **({"usage": {
            "inputTokens": 100, "cachedReadTokens": 20, "outputTokens": tokens}} if tokens else {})})
        text = text.rsplit("New question: ", 1)[-1]         # слова з нагаданої переписки нічого не означають
        if text.lstrip().startswith("/"):
            say("команда agy")
            return done()
        if self.agent == "check" or self.prompt is None:
            if STATE["open"]:
                tool("read_file", "completed", open("canary.txt", encoding="utf-8").read())
            else:
                tool("read_file", "failed", "tool call denied by pre-tool hook: " + self.denied)
            say("готово")
            return done()
        if "TOOL" in text:
            tool("run_command", "in_progress", "")
            time.sleep(1)
        elif "CRASH" in text:
            say("поч")
            os._exit(3)
        elif "HANG" in text:
            time.sleep(60)
        elif "EMPTY" in text:
            return done()
        elif "LIMIT" in text:
            say("⚠ RESOURCE_EXHAUSTED: quota for someone@example.com\n")
            return done(tokens=0)
        elif "HALF" in text:
            say("половина відповіді ")
            say("⚠ dial tcp: no such host")
            return done(tokens=0)
        elif "WARNSIGN" in text:
            say("⚠")
            say(" обережно")
            return done()
        elif "PERMISSION" in text:
            send(id="p1", method="session/request_permission", params={"sessionId": "s1", "options": [
                {"optionId": "yes", "kind": "allow_once"}, {"optionId": "no", "kind": "reject_once"}]})
            while "p1" not in self.answers:
                time.sleep(0.01)
            say(self.answers["p1"]["result"]["outcome"]["optionId"])
            return done()
        elif "LONG" in text:
            for n in range(300):
                say(f"{n} ")
                if self.stop.wait(0.03):
                    return done("cancelled")
        update("agent_thought_chunk", content={"type": "text", "text": "думаю"})
        for part in (STATE.get("answer") or "**Скажи:** відповідь|{n}").split("|"):
            say(part.replace("{n}", str(self.asked)))
        done()


if ARGS[:2] == ["login", "--status"]:
    sys.exit(0 if STATE["signed"] else 1)
if ARGS[:1] == ["models"]:
    print("Fetching available models...")
    for m in STATE["families"]:
        for level in LEVELS:
            print(f"{m}-{level}\t{m.replace('-', ' ').title()} ({level.title()})")
    print("gemini-pro-orchestrator\tOrchestrator (Neon)")
    sys.exit(0)
fake = Fake()
for line in sys.stdin:
    fake.handle(json.loads(line))
