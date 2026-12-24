# -*- coding: utf-8 -*-
"""Великі документи користувача: зберегти, знайти в них потрібне, замінити новою версією, видалити.

Лежать у тій самій базі, що й пари, але у своїх таблицях і зі своїм індексом (doc_search): пошук по документах не бачить пар, і навпаки.
Увесь SQL документів - тут; підключення, транзакції й LectureError - з memory.py, на частини ділить doc_parts.py.
Функції можна викликати з будь-яких потоків. Уривки читає ШІ: текст у них дослівний, слів програми в мітках немає."""

import collections
import hashlib
import json
import os
import re
import unicodedata

from . import doc_parts, memory
from .memory_search import Excerpts, Found, coverage, norm, query_words, stem, weigh, words
from ..phrase import phrase

ENOUGH = 0.4                                 # яку частину змісту питання має покривати частина документа, щоб підійти
TEXT_WORDS, TEXT_ENOUGH = 12, 3              # довгий текст: скільки найважчих слів беремо й скільки різних із них треба в частині
SAME_PARTS = 0.5                             # така частка старих частин, що лишилися дослівно, означає нову версію документа
_LABEL = 100                                 # найдовший заголовок у мітці уривка
_MARKS = re.compile(r"\(\d+\)|\b(?:копія|копия|copy(?: of)?|v ?\d+(?:\.\d+)*)\b")     # позначки копій і версій в імені файлу
# Слова про сам документ. Є в ньому - шукаються як звичайні; немає - нічого не важать: «що в курсовій про ключі?» питає про ключі.
_ABOUT = {stem(w) for w in """документ документа документі файл файлу файлі курсова курсовій курсової курсову дипломна дипломній робота роботі роботи
розділ розділу розділі підрозділ підрозділі сторінка сторінці текст тексту тексті
документе файле курсовая курсовой курсовую дипломной работа работе раздел раздела разделе странице тексте
document file paper thesis coursework chapter section page text""".split()}


def _plain(text):
    """Текст для пошуку: у файлах «й» буває записана двома знаками, а всередині слова буває невидимий перенос."""
    return unicodedata.normalize("NFC", text).replace("\u00ad", "")


# ---------------------------------------------------------------- додати, замінити, видалити

def _clean(blocks):
    """Пошкоджені знаки, які інколи трапляються в PDF, база не приймає."""
    return [{**b, "text": b["text"].encode("utf-8", "replace").decode("utf-8")} for b in blocks]


def _hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _prepare(title, file_name, kind, blocks):
    """Усе, що не потребує бази, - до транзакції, щоб не затримувати запис пари. -> (стовпці document, заголовки, частини)"""
    blocks = _clean(blocks)
    text = doc_parts.joined(blocks)
    if not text:
        raise memory.LectureError(phrase("В документе нет текста."))
    title = " ".join(title.split()) or file_name
    headings, parts = [], []
    for n, x in enumerate(doc_parts.split(blocks)):
        if isinstance(x, doc_parts.Heading):
            headings.append((n, x.level, x.page, x.text))
        else:
            parts.append((n, x.section, x.page, x.text, norm(_plain(f"{title} {x.section}")), norm(_plain(x.text))))
    return ({"title": title, "file_name": file_name, "kind": kind, "hash": _hash(text), "chars": len(text), "added_at": memory._now()},
            headings, parts)


def _put(db, document_id, headings, parts):
    db.executemany("INSERT INTO doc_heading(document_id, position, level, page, text) VALUES (?,?,?,?,?)",
                   [(document_id, *h) for h in headings])
    for position, section, page, text, *stems in parts:
        part = db.execute("INSERT INTO doc_part(document_id, position, section, page, text) VALUES (?,?,?,?,?)",
                          (document_id, position, section, page, text)).lastrowid
        db.execute("INSERT INTO doc_search(rowid, title, body) VALUES (?,?,?)", (part, *stems))


def _known(db, text_hash):
    """-> (номер, назва) документа з таким самим текстом або None"""
    return db.execute("SELECT id, title FROM document WHERE hash = ?", (text_hash,)).fetchone()


def _gone():
    return memory.LectureError(phrase("Этого документа больше нет."))


def add(title, file_name, kind, blocks):
    """Новий документ -> його номер. Такий самий текст уже є - номер наявного, і нічого не змінюється. Спершу документ не вибраний."""
    values, headings, parts = _prepare(title, file_name, kind, blocks)
    with memory._db(write=True) as db:
        known = _known(db, values["hash"])
        if known:
            return known[0]
        document_id = db.execute("""INSERT INTO document(title, file_name, kind, hash, chars, added_at)
                                    VALUES (:title, :file_name, :kind, :hash, :chars, :added_at)""", values).lastrowid
        _put(db, document_id, headings, parts)
        return document_id


def replace(document_id, title, file_name, kind, blocks):
    """Нова версія документа: номер і вибір лишаються. Текст той самий - нічого не змінюється."""
    values, headings, parts = _prepare(title, file_name, kind, blocks)
    with memory._db(write=True) as db:
        known = _known(db, values["hash"])
        if known and known[0] == document_id:
            return
        if known:
            raise memory.LectureError(phrase("Такой документ уже есть: «{title}».", title=known[1]))
        if not db.execute("""UPDATE document SET title = :title, file_name = :file_name, kind = :kind, hash = :hash, chars = :chars,
                                                 added_at = :added_at WHERE id = :id""", {**values, "id": document_id}).rowcount:
            raise _gone()
        db.execute("DELETE FROM doc_part WHERE document_id = ?", (document_id,))        # рядки пошуку прибирає тригер
        db.execute("DELETE FROM doc_heading WHERE document_id = ?", (document_id,))
        _put(db, document_id, headings, parts)


def delete(document_id):
    """Прибрати документ повністю, разом із його словами в індексі."""
    with memory._db(write=True) as db:
        db.execute("PRAGMA secure_delete = ON")         # інакше текст лишився б у вільних місцях файлу бази
        if not db.execute("DELETE FROM document WHERE id = ?", (document_id,)).rowcount:
            raise _gone()
        db.execute("INSERT INTO doc_search(doc_search) VALUES ('optimize')")       # до цього FTS5 лише позначає слова видаленими


# ---------------------------------------------------------------- перелік і зміст

def documents():
    """Усі документи, нові спершу; parts - скільки частин, active - чи вибраний."""
    with memory._db() as db:
        rows = memory._rows(db.execute("""
            SELECT d.id, d.title, d.file_name, d.kind, d.chars, d.active, d.added_at,
                   (SELECT count(*) FROM doc_part WHERE document_id = d.id) AS parts
            FROM document d ORDER BY d.added_at DESC, d.id DESC"""))
    return [{**r, "active": bool(r["active"])} for r in rows]


def set_active(document_id, on):
    """Вибрати документ для запитань або прибрати з вибраних."""
    with memory._db(write=True) as db:
        if not db.execute("UPDATE document SET active = ? WHERE id = ?", (int(bool(on)), document_id)).rowcount:
            raise _gone()


def outline(ids, max_chars):
    """Зміст документів: назва, під нею заголовки з відступами. Не влазить - прибираються найглибші рівні; не влазять і самі
    верхні заголовки - лишаються перші з них."""
    lines = []                                          # (глибина, рядок); 0 - назва документа
    with memory._db() as db:
        for i in dict.fromkeys(ids):
            for title, in db.execute("SELECT title FROM document WHERE id = ?", (i,)):
                lines.append((0, title))
            stack = []
            for level, text in db.execute("SELECT level, text FROM doc_heading WHERE document_id = ? ORDER BY position", (i,)):
                doc_parts.nest(stack, level, None)
                lines.append((len(stack), "  " * len(stack) + " ".join(text.split())))
    size = lambda: sum(len(x) + 1 for _, x in lines) - 1
    while size() > max_chars and (deepest := max(d for d, _ in lines)) > 1:
        lines = [x for x in lines if x[0] < deepest]
    left = max_chars + 1 - sum(len(x) + 1 for d, x in lines if d == 0)      # назви потрібні всі, заголовки - скільки влізе
    out = []
    for depth, line in lines:
        if depth:
            left -= len(line) + 1
        if not depth or left >= 0:
            out.append(line)
    text = "\n".join(out)
    return text if len(text) <= max_chars else ""


# ---------------------------------------------------------------- пошук

def _parts_of(db, ids):
    """Номери всіх частин цих документів: лише в них шукаємо й лише за ними рахуємо вагу слів."""
    return {r for r, in db.execute("SELECT id FROM doc_part WHERE document_id IN (SELECT value FROM json_each(?))", (json.dumps(list(ids)),))}


def _dense(db, rows, weights):
    """{частина: наскільки щільно в ній слова питання}. Вирішує, хто перший, коли покриття однакове. Рахується тут, а не bm25 в SQLite:
    той зважував би слова за всіма документами в базі, а не за вибраними. Слово в заголовку - як два в тексті."""
    texts = {r: title.split() * 2 + body.split() for r, title, body in db.execute(
        "SELECT rowid, title, body FROM doc_search WHERE rowid IN (SELECT value FROM json_each(?))", (json.dumps(list(rows)),))}
    usual = sum(map(len, texts.values())) / max(1, len(texts)) or 1
    out = {}
    for r, have in texts.items():
        damp = 1.2 * (.25 + .75 * len(have) / usual)    # як у bm25: у довгій частині слово важить менше
        counts = [(weight, have.count(w)) for w, (weight, _) in weights.items()]
        out[r] = sum(weight * n / (n + damp) for weight, n in counts)
    return out


def _excerpts(db, fit, sums, weights, best, max_chars):
    """Частини fit, найкращі спершу, дослівно, поки вистачає місця. Мітка: документ, найближчий заголовок, сторінка."""
    dense, out = _dense(db, fit, weights), Excerpts(max_chars)
    for part in sorted(fit, key=lambda r: (-sums[r], -dense[r], r)):
        title, section, page, text = db.execute("""SELECT d.title, p.section, p.page, p.text FROM doc_part p
                                                   JOIN document d ON d.id = p.document_id WHERE p.id = ?""", (part,)).fetchone()
        near = section.rsplit(doc_parts.PATH, 1)[-1]
        near = near if len(near) <= _LABEL else near[:_LABEL] + "…"
        out.add(", ".join(x for x in (title, near, "" if page is None else f"p. {page}") if x), text.strip("\n"))
        if out.left < doc_parts.SMALL:
            break
    return out.found(best)


def find(question, ids, max_chars):
    """Частини документів ids, які відповідають на питання -> Found: текст, покриття найкращої частини, скільки частин."""
    terms = query_words(_plain(question))
    with memory._db() as db:
        only = _parts_of(db, ids) if terms else ()
        if not only:
            return Found("", 0.0, 0)
        weights = {w: x for w, x in weigh(db, "doc_search", terms, only).items() if x[1] or w not in _ABOUT}
        sums, whole = coverage(weights)
        if not sums:
            return Found("", 0.0, 0)
        return _excerpts(db, [r for r, x in sums.items() if x >= ENOUGH * whole], sums, weights, max(sums.values()) / whole, max_chars)


def find_for_text(text, ids, max_chars):
    """Те саме для довгого тексту (кілька хвилин мовлення): покриття там завжди мізерне, тому рахуються лише найважчі слова,
    які в документах справді є, і частина має містити кілька різних із них."""
    text = _plain(text)
    said = words(text)
    with memory._db() as db:
        only = _parts_of(db, ids) if said else ()
        if not only:
            return Found("", 0.0, 0)
        found = [(w, x) for w, x in weigh(db, "doc_search", query_words(text), only).items() if x[1]]
        found.sort(key=lambda f: (-f[1][0], -said.count(f[0])))         # однаково рідкісні - спершу те, про що кажуть частіше
        weights = dict(found[:TEXT_WORDS])
        sums, whole = coverage(weights)
        different = collections.Counter(r for _, rows in weights.values() for r in rows)
        fit = [r for r, n in different.items() if n >= TEXT_ENOUGH]
        return _excerpts(db, fit, sums, weights, max(sums.values(), default=0.0) / (whole or 1), max_chars)


# ---------------------------------------------------------------- нова версія

def _file_key(name):
    """Ім'я файлу без позначок копій і версій: «Курсова_v2 (1).docx» і «курсова.docx» - те саме."""
    stem_, ext = os.path.splitext(unicodedata.normalize("NFC", name).casefold())
    spaced = " ".join(re.sub(r"[\s_\-–—]+", " ", stem_).split())
    return (" ".join(_MARKS.sub(" ", spaced).split()) or spaced) + ext


def similar(file_name, blocks):
    """Наявний документ, новою версією якого це схоже, -> {"id", "title", "same"} або None. same - текст той самий, змінювати нічого.
    Підходить кілька - той, у якому лишилося більше старих частин."""
    blocks = _clean(blocks)
    new = {x.text for x in doc_parts.split(blocks) if isinstance(x, doc_parts.Part)}
    with memory._db() as db:
        known = _known(db, _hash(doc_parts.joined(blocks)))
        if known:
            return {"id": known[0], "title": known[1], "same": True}
        best = None
        for i, title, old_name in db.execute("SELECT id, title, file_name FROM document ORDER BY added_at DESC, id DESC").fetchall():
            old = [t for t, in db.execute("SELECT text FROM doc_part WHERE document_id = ?", (i,))]
            share = sum(t in new for t in old) / max(1, len(old))
            if (share >= SAME_PARTS or _file_key(old_name) == _file_key(file_name)) and (best is None or share > best[0]):
                best = share, {"id": i, "title": title, "same": False}
    return best and best[1]
