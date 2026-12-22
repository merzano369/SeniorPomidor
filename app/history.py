# -*- coding: utf-8 -*-
"""История вопросов и ответов между запусками. Хранится в памяти лекций (app/db/memory.py, таблицы chat и question) —
только текст (без скриншотов), только на этом компьютере. Выключается в настройки → «Система».
База не сработала — memory.LectureError с понятным текстом.

Раньше история лежала в workspace/history/ГГГГ-ММ-ДД.jsonl; import_old переносит её в базу."""

import glob
import json
import os
import shutil
import time

from .config import WORKDIR
from .db import memory
from .i18n import tr
from .phrase import phrase

HIST_DIR = os.path.join(WORKDIR, "history")                 # файлы прежних версий
IMPORTED_DIR = os.path.join(WORKDIR, "history_imported")    # они же после переноса в базу
KIND_ICONS = {"voice": "🎙", "text": "⌨", "f7": "🎧", "hint": "🎧", "materials": "📎"}
KIND_NAMES = {"voice": "голосом", "text": "текстом", "f7": "звук компьютера", "hint": "вопрос к подсказке", "materials": "материалы"}
LISTEN_KINDS = ("f7", "hint")       # лента «Подсказки»: вопрос со звука и уточнение к подсказке


def add(question, answer, kind="voice", mode="", error="", chat="", parent=None, moment=(None, None)):
    """Сохранить обмен → его номер. parent — номер подсказки, которую уточняют; moment — (пара, миллисекунда), если шла запись."""
    chat = chat or chat_of({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "q": question})
    return memory.save_question(chat, kind, question, answer, mode=mode, error=error, parent_id=parent,
                                lecture_id=moment[0], at_ms=moment[1])


def _record(row):
    rec = {"t": row["created_at"].replace("T", " "), "q": row["text"], "a": row["answer"], "kind": row["source"],
           "mode": row["mode"], "chat": row["chat_id"], "id": row["id"], "parent": row["parent_id"]}
    if row["error"]:
        rec["error"] = row["error"]
    return rec


def load(query="", limit=2000):
    """Записи, новые первыми; query — поиск по вопросу и ответу (без учёта регистра)."""
    return [_record(r) for r in memory.questions(query or "", limit)]


def chat_of(rec):
    """Номер чата записи. До версии 3.0 чатов не было — каждая старая запись считается отдельным чатом."""
    return rec.get("chat") or "old " + rec.get("t", "") + " " + rec.get("q", "")[:40]


def chats(query="", limit=300):
    """Чаты для меню, новые первыми: [{"id", "title", "tab", "t", "n"}]. Поиск — по всем вопросам и ответам чата."""
    return [{"id": c["id"], "t": c["created_at"].replace("T", " "), "n": c["n"], "title": c["text"],
             "tab": "listen" if c["source"] in LISTEN_KINDS else "ask"} for c in memory.chats(query or "", limit)]


def chat_records(chat):
    """Записи одного чата, старые первыми."""
    return [_record(r) for r in memory.chat_questions(chat)]


def export_markdown(records, path):
    """Сохранить записи в файл .md (читается Блокнотом и Word)."""
    lines = [tr("# История Senior Pomidor"), ""]
    for r in sorted(records, key=lambda r: r.get("t", "")):
        kind = tr(KIND_NAMES.get(r.get("kind"), ""))
        lines += [f"## {r.get('t', '')} · {kind}", "", tr(phrase("**Вопрос:** {text}", text=r.get("q", ""))), "", r.get("a", ""), ""]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def clear():
    """Удалить все чаты: из базы и файлы прежних версий (ещё не перенесённые — тоже, иначе они вернулись бы при запуске)."""
    memory.delete_chats()
    try:
        for folder in [HIST_DIR, *glob.glob(glob.escape(IMPORTED_DIR) + "*")]:
            if os.path.isdir(folder):
                shutil.rmtree(folder)
    except OSError as e:
        raise memory.LectureError(phrase("Старые файлы чатов не удалились. Закрой программы, где они открыты, и попробуй "
                                         "ещё раз. ({err})", err=e)) from e


def count():
    return memory.count_questions()


# ---------------------------------------------------------------- файлы прежних версий

def _old_record(line, day):
    """Строка старого файла → запись для базы; испорченная — None. day — дата файла: вдруг в записи нет времени."""
    try:
        rec = json.loads(line.decode("utf-8-sig"))
        if not isinstance(rec, dict) or not isinstance(rec.get("q"), str):
            return None
        rec = {k: str(v) for k, v in rec.items() if v is not None}
        "".join(rec.values()).encode()      # обломок эмодзи база не примет
    except ValueError:
        return None
    return {"chat_id": chat_of(rec), "source": rec.get("kind") or "voice", "text": rec["q"], "answer": rec.get("a", ""),
            "mode": rec.get("mode", ""), "error": rec.get("error", ""), "created_at": (rec.get("t") or day).replace(" ", "T")}


def import_old():
    """Перенести чаты из файлов прежних версий в базу, папку переименовать. Зовётся при каждом запуске: не вышло или
    программу закрыли посередине — в следующий раз продолжит, повторов не будет."""
    if not os.path.isdir(HIST_DIR):
        return
    records, bad = [], 0
    for path in sorted(glob.glob(os.path.join(glob.escape(HIST_DIR), "*.jsonl"))):
        name = os.path.basename(path)
        try:
            with open(path, "rb") as f:
                lines = [x for x in f.read().splitlines() if x.strip()]
        except OSError as e:
            print(f"[история] файл {name} не прочитался, его чаты не перенесены:", e)
            continue
        found = [_old_record(x, os.path.splitext(name)[0]) for x in lines]
        records += [r for r in found if r]
        bad += found.count(None)
    try:
        added = memory.import_questions(records)
        folder, n = IMPORTED_DIR, 1
        while os.path.exists(folder):       # прежнюю версию программы запускали ещё раз
            n += 1
            folder = f"{IMPORTED_DIR}_{n}"
        os.rename(HIST_DIR, folder)
    except (memory.LectureError, OSError) as e:
        print("[история] старые чаты перенеслись не до конца, продолжу при следующем запуске:", e)
        return
    print(f"[история] старые чаты перенесены в базу: {added}, испорченных строк: {bad}; файлы — в {os.path.basename(folder)}")
