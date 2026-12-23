# -*- coding: utf-8 -*-
"""Готовый конспект пары → обычный файл .md: текст, название и сохранение.

Конспект — словарь {"id", "date": "ГГГГ-ММ-ДД", "subject", "title", "secs", "sections": [{"title", "md"}]}, из памяти лекций его
собирает from_memory. Знак CHECK в тексте — это место стоит перепроверить: в файле «(проверь)», в окне — жёлтая метка.
Папка и свойства в начале файла — S.notes_folder и S.notes_properties."""

import errno
import json
import os
import re
from itertools import groupby

from .db import memory
from .system import winsys
from .config import S
from .i18n import tr
from .phrase import phrase

BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]+')       # Windows не разрешает их в названиях файлов
CHECK = "\ue000"                                            # в обычном тексте такого знака не бывает; тот же — в web/pair.js
# разделы конспекта называются в базе по-украински (memory_schema.sql), показываются — на языке программы
SECTIONS = dict(zip("Важливо|Терміни|Формули|Питання для повторення".split("|"),
                    (phrase("Важно"), phrase("Термины"), phrase("Формулы"), phrase("Вопросы для повторения"))))
MAX_NAME = 120                                              # длинная тема обрезается: у пути в Windows есть предел

CODE = re.compile(r"(```.*?(?:```|\Z)|`[^`\n]+`)", re.S)
MATH = re.compile(r"(\$\$.+?\$\$|(?<![\\$\w])\$(?!\s)[^\n$]+?(?<![\s\\])\$(?![\w$]))", re.S)
TEX = [(re.compile(r"\\\[(.+?)\\\]", re.S), lambda m: f"$${m[1].strip()}$$"),
       (re.compile(r"\\\((.+?)\\\)", re.S), lambda m: f"${m[1].strip()}$")]
# разметка, которую понимают только отдельные программы для заметок
SPECIAL = [(re.compile(r"!\[\[[^\]\n]*\]\]"), ""),                                  # вставка другого файла
           (re.compile(r"\[\[(?:[^\]|\n]*\|)?([^\]|\n]+)\]\]"), r"\1"),              # ссылка на заметку
           (re.compile(r"%%.+?%%", re.S), ""),                                      # скрытое примечание
           (re.compile(r"(?<![\w=])==(?=[^\s=])(.+?)(?<=[^\s=])==(?![\w=])"), r"\1"),   # выделение цветом
           (re.compile(r"^([ \t]*>[ \t]*)\[!\w+\][+-]?[ \t]*", re.M), r"\1")]       # цветная врезка


class SaveError(Exception):
    """Конспект не записался; текст — готовое объяснение для человека."""


def plain_markdown(text):
    """Только обычный Markdown, формулы — в $…$. Код и сами формулы не меняются."""
    parts = CODE.split(text.replace("\r\n", "\n"))
    for i in range(0, len(parts), 2):           # нечётные — код
        for rx, new in TEX:
            parts[i] = rx.sub(new, parts[i])
        bits = MATH.split(parts[i])
        for j in range(0, len(bits), 2):        # нечётные — формулы
            for rx, new in SPECIAL:
                bits[j] = rx.sub(new, bits[j])
        parts[i] = "".join(bits)
    return "".join(parts).strip()


def _line(text):
    return " ".join((text or "").split())


def _item(head, body, check=False):
    """Пункт списка: «- **Термин** (проверь): пояснение». Формула жирной не делается — это уже не формула."""
    head, body = _line(head), (body or "").strip().replace("\r\n", "\n")
    end = " " if head[-1:] in "?!.:…" else ": "
    text = (head if re.search(r"[$*`\\]", head) else f"**{head}**") + f" {CHECK}" * bool(check) + (end + body if body else "")
    return "- " + re.sub(r"\n(?=[^\n])", "\n  ", text)       # продолжение пункта — с отступом, иначе список оборвётся


def section_title(name):
    """Название раздела для человека; перевода нет — как в базе."""
    return SECTIONS.get(name, name)


def from_memory(lecture_id):
    """Последний конспект пары из памяти лекций; его ещё нет — None. Каждая тема — свой раздел; пустых разделов нет."""
    lecture, last = memory.lecture(lecture_id), memory.last_note(lecture_id)
    if not lecture or not last:
        return None
    parts = [{"title": t["title"], "md": t["summary"]} for t in memory.topics(lecture_id)]
    for name, items in groupby(last["items"], key=lambda i: i["section"]):
        parts.append({"title": section_title(name), "md": "\n".join(_item(i["heading"], i["body"], i["needs_check"]) for i in items)})
    return {"id": last["id"], "lecture_id": lecture_id, "date": lecture["started_at"][:10], "subject": lecture["subject"], "title": lecture["title"],
            "secs": lecture["duration_ms"] // 1000, "sections": parts}


def _properties(note):
    """Свойства в формате YAML. Названия — английские на любом языке программы: иначе смена языка сломала бы базу."""
    q = lambda v: json.dumps(v, ensure_ascii=False)     # строка JSON — правильная строка YAML с любыми знаками внутри
    subject, title = _line(note.get("subject")), _line(note.get("title"))
    rows = [f"subject: {q(subject)}"] * bool(subject) + [f"date: {note['date']}"] + [f"topic: {q(title)}"] * bool(title)
    return "\n".join(["---", *rows, "---"])


def markdown(note):
    """Весь конспект одним текстом: он же в файле и по кнопке «Копировать»."""
    blocks = [_properties(note)] if S.notes_properties else []
    if _line(note.get("title")):
        blocks.append("# " + _line(plain_markdown(note["title"])))
    for s in note["sections"]:
        blocks += [f"## {_line(plain_markdown(tr(s['title'])))}", plain_markdown(s["md"]).replace(CHECK, f"({tr('проверь')})")]
    return "\n\n".join(b for b in blocks if b) + "\n"


def file_name(note):
    """«2026-12-22 Базы данных - Нормализация.md»; чего нет — пропускается."""
    clean = lambda t: _line(BAD_CHARS.sub(" ", t or ""))
    rest = " - ".join(x for x in (clean(note.get("subject")), clean(note.get("title"))) if x)
    return f"{note['date']} {rest}"[:MAX_NAME].rstrip(" .-") + ".md"


def default_folder():
    return winsys.known_folder("Downloads")


def folder():
    return S.notes_folder or default_folder()


def same_folder(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def folder_title(path):
    """Папка коротко: «Загрузки» (как в Проводнике) или её имя; у диска — весь путь."""
    return phrase("Загрузки") if same_folder(path, default_folder()) else os.path.basename(os.path.normpath(path)) or path


def shown(path):
    """Папка и файл для человека: «Загрузки / 2026-12-22 ….md»."""
    where, name = os.path.split(path)
    return phrase("{folder} / {name}", folder=folder_title(where), name=name)


def free_path(where, name):
    """Путь, где ещё ничего нет: к занятому названию добавляется (2), (3)…"""
    base, ext = os.path.splitext(name)
    path, n = os.path.join(where, name), 1
    while os.path.lexists(path):
        n += 1
        path = os.path.join(where, f"{base} ({n}){ext}")
    return path


def _why(e, where):
    title = folder_title(where)
    if not os.path.isdir(where):
        return phrase("Папки «{folder}» нет: её удалили, перенесли или отключили диск.", folder=title)
    if isinstance(e, PermissionError):
        return phrase("В папку «{folder}» нельзя записывать: Windows не разрешает.", folder=title)
    if getattr(e, "errno", None) == errno.ENOSPC:
        return phrase("На диске с папкой «{folder}» не осталось места.", folder=title)
    return phrase("Файл не записался: {err}", err=e)


def save(note, where):
    """Записать конспект в папку → путь файла. Готовые файлы не перезаписываются; не вышло — SaveError."""
    text, name = markdown(note), file_name(note)
    try:
        while True:
            path = free_path(where, name)
            try:
                f = open(path, "x", encoding="utf-8")       # "x" — только новый файл
                break
            except FileExistsError:
                continue                                    # такой файл появился только что — берём следующий номер
        try:
            with f:
                f.write(text)
        except OSError:
            os.remove(path)                                 # свой недописанный файл не оставляем
            raise
        return path
    except OSError as e:
        raise SaveError(_why(e, where)) from e
