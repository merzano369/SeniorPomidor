# -*- coding: utf-8 -*-
"""История вопросов и ответов между запусками: workspace/history/ГГГГ-ММ-ДД.jsonl (одна строка — один обмен).
Хранится только текст (без скриншотов), только на этом компьютере. Выключается в настройки → «Система»."""

import glob
import json
import os
import shutil
import time

from .config import WORKDIR
from .i18n import tr
from .phrase import phrase

HIST_DIR = os.path.join(WORKDIR, "history")
KIND_ICONS = {"voice": "🎙", "text": "⌨", "f7": "🎧", "hint": "🎧", "materials": "📎"}
KIND_NAMES = {"voice": "голосом", "text": "текстом", "f7": "звук компьютера", "hint": "вопрос к подсказке", "materials": "материалы"}
LISTEN_KINDS = ("f7", "hint")       # лента «Подсказки»: вопрос со звука и уточнение к подсказке


def add(question, answer, kind="voice", mode="", error="", chat=""):
    os.makedirs(HIST_DIR, exist_ok=True)
    rec = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "q": question, "a": answer, "kind": kind, "mode": mode}
    if error:
        rec["error"] = error
    if chat:
        rec["chat"] = chat
    path = os.path.join(HIST_DIR, time.strftime("%Y-%m-%d") + ".jsonl")
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def load(query="", limit=2000):
    """Записи, новые первыми; query — поиск по вопросу и ответу (без учёта регистра)."""
    out = []
    q = (query or "").strip().lower()
    for path in sorted(glob.glob(os.path.join(HIST_DIR, "*.jsonl")), reverse=True):
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            continue
        for line in reversed(lines):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict) or "q" not in rec:
                continue
            if q and q not in (rec.get("q", "") + "\n" + rec.get("a", "")).lower():
                continue
            out.append(rec)
            if len(out) >= limit:
                return out
    return out


def chat_of(rec):
    """Номер чата записи. До версии 3.0 чатов не было — каждая старая запись считается отдельным чатом."""
    return rec.get("chat") or "old " + rec.get("t", "") + " " + rec.get("q", "")[:40]


def chats(query="", limit=300):
    """Чаты для меню, новые первыми: [{"id", "title", "tab", "t", "n"}]. Поиск — по всем вопросам и ответам чата."""
    q = (query or "").strip().lower()
    out, hit = {}, set()
    for r in load(limit=5000):            # новые первыми: первая встреченная запись — последняя в чате
        cid = chat_of(r)
        c = out.setdefault(cid, {"id": cid, "t": r.get("t", ""), "n": 0})
        c["n"] += 1
        c["title"] = r.get("q", "")       # в итоге останется первый вопрос чата
        c["tab"] = "listen" if r.get("kind") in LISTEN_KINDS else "ask"
        if q and q in (r.get("q", "") + "\n" + r.get("a", "")).lower():
            hit.add(cid)
    return [c for c in out.values() if not q or c["id"] in hit][:limit]


def chat_records(chat):
    """Записи одного чата, старые первыми."""
    return [r for r in reversed(load(limit=5000)) if chat_of(r) == chat]


def export_markdown(records, path):
    """Сохранить записи в файл .md (читается Блокнотом, Word, Obsidian)."""
    lines = [tr("# История Senior Pomidor"), ""]
    for r in sorted(records, key=lambda r: r.get("t", "")):
        kind = tr(KIND_NAMES.get(r.get("kind"), ""))
        lines += [f"## {r.get('t', '')} · {kind}", "", tr(phrase("**Вопрос:** {text}", text=r.get("q", ""))), "", r.get("a", ""), ""]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def clear():
    shutil.rmtree(HIST_DIR, ignore_errors=True)


def count():
    n = 0
    for path in glob.glob(os.path.join(HIST_DIR, "*.jsonl")):
        try:
            with open(path, encoding="utf-8") as f:
                n += sum(1 for line in f if line.strip())
        except OSError:
            pass
    return n
