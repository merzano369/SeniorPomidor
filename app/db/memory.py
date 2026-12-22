# -*- coding: utf-8 -*-
"""Пам'ять лекцій: усе, що програма зберігає про пари, і функції для роботи з цим.

Решта програми викликає функції звідси й не знає, яка база всередині; пошук - memory_search.py, таблиці - memory_schema.sql.
Кожен виклик відкриває власне підключення й закриває його, тому функції можна викликати з будь-яких потоків.
Зміна - одна транзакція: або записалося все, або нічого. Не вийшло - LectureError з готовим поясненням для людини.

Звук пари лежить у її теці (audio_dir) всередині workspace/lectures; у базі - шлях відносно workspace/lectures,
щоб перенесена тека програми не губила записи. Функції приймають і повертають повні шляхи."""

import datetime
import os
import shutil
import sqlite3
import threading
from contextlib import contextmanager

from . import memory_search
from ..config import LECTURES_DIR
from ..phrase import phrase

DB_PATH = os.path.join(LECTURES_DIR, "memory.db")
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "memory_schema.sql")
SCHEMA_VERSION = 1                  # PRAGMA user_version у memory_schema.sql
BUSY_MS = 10_000                    # скільки чекати, поки інший потік допише своє

_schema_lock = threading.Lock()


class LectureError(Exception):
    """Дія з пам'яттю лекцій не вдалася; текст - готове пояснення для людини."""


# ---------------------------------------------------------------- підключення

def _version(db):
    return db.execute("PRAGMA user_version").fetchone()[0]


def _create(db):
    """Порожня база -> таблиці. Однією транзакцією: збій посередині не залишить половину схеми."""
    with _schema_lock:
        if _version(db):
            return                                      # інший потік щойно створив
        with open(SCHEMA_PATH, encoding="utf-8") as f:
            sql = f.read()
        db.execute("PRAGMA journal_mode = WAL")         # всередині транзакції режим не перемикається
        db.executescript(f"BEGIN IMMEDIATE;\n{sql}\nCOMMIT;")


def _open():
    os.makedirs(LECTURES_DIR, exist_ok=True)
    db = memory_search.connect(DB_PATH)                 # тут же вмикається foreign_keys
    try:
        db.isolation_level = None                       # транзакції починає лише _db
        db.execute(f"PRAGMA busy_timeout = {BUSY_MS}")
        version = _version(db)
        if version > SCHEMA_VERSION:
            raise LectureError(phrase("Память лекций создана более новой версией программы. Обнови программу — "
                                      "записи на месте, их никто не трогал."))
        if version == 0:
            _create(db)
        return db
    except BaseException:
        db.close()
        raise


@contextmanager
def _db(write=False):
    """Підключення на один виклик. write - одна транзакція: помилка всередині скасовує все."""
    try:
        db = _open()
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        finally:
            db.close()                                  # незавершена транзакція скасовується
    except (sqlite3.Error, OSError) as e:
        raise LectureError(phrase("Память лекций не сработала: {err}", err=e)) from e


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _rows(cursor):
    names = [c[0] for c in cursor.description]
    return [dict(zip(names, r)) for r in cursor]


def _change_lecture(db, lecture_id, **values):
    sets = ", ".join(f"{k} = :{k}" for k in values)
    if not db.execute(f"UPDATE lecture SET {sets} WHERE id = :id", {**values, "id": lecture_id}).rowcount:
        raise LectureError(phrase("Этой пары больше нет."))


# ---------------------------------------------------------------- предмети

def add_subject(name):
    """Номер предмета з такою назвою; немає - додається. Великі й малі літери не розрізняються."""
    name = " ".join(name.split())
    if not name:
        raise LectureError(phrase("Напиши название предмета."))
    with _db(write=True) as db:
        for i, known in db.execute("SELECT id, name FROM subject"):     # lower() у SQLite не знає кирилиці
            if known.casefold() == name.casefold():
                return i
        return db.execute("INSERT INTO subject(name) VALUES (?)", (name,)).lastrowid


def subjects():
    with _db() as db:
        return sorted(_rows(db.execute("SELECT id, name FROM subject")), key=lambda s: s["name"].casefold())


# ---------------------------------------------------------------- пара

def start_lecture(subject_id=None):
    with _db(write=True) as db:
        return db.execute("INSERT INTO lecture(subject_id, started_at) VALUES (?,?)", (subject_id, _now())).lastrowid


def _switch(lecture_id, status):
    with _db(write=True) as db:
        row = db.execute("SELECT status FROM lecture WHERE id = ?", (lecture_id,)).fetchone()
        if row and row[0] == "finished":
            raise LectureError(phrase("Эта пара уже закончена."))
        _change_lecture(db, lecture_id, status=status)


def pause_lecture(lecture_id):
    _switch(lecture_id, "paused")


def resume_lecture(lecture_id):
    """Після паузи або після збою програми."""
    _switch(lecture_id, "recording")


def finish_lecture(lecture_id):
    with _db(write=True) as db:
        _change_lecture(db, lecture_id, status="finished")
        _index_if_transcribed(db, lecture_id)


def set_subject(lecture_id, subject_id):
    """subject_id=None - предмет не вибрано."""
    with _db(write=True) as db:
        _change_lecture(db, lecture_id, subject_id=subject_id)


def _lectures(where, *args):
    """note - конспект є; saved - його останню версію вже збережено у файл."""
    last = "(SELECT id FROM note WHERE lecture_id = l.id ORDER BY created_at DESC, id DESC LIMIT 1)"
    with _db() as db:
        rows = _rows(db.execute(f"""
            SELECT l.id, l.subject_id, s.name AS subject, l.title, l.summary, l.started_at, l.status,
                   (SELECT coalesce(max(start_ms + duration_ms), 0) FROM chunk WHERE lecture_id = l.id) AS duration_ms,
                   {last} IS NOT NULL AS note, EXISTS (SELECT 1 FROM export WHERE note_id = {last}) AS saved
            FROM lecture l LEFT JOIN subject s ON s.id = l.subject_id
            WHERE {where} ORDER BY l.started_at DESC, l.id DESC""", args))
    return [{**r, "note": bool(r["note"]), "saved": bool(r["saved"])} for r in rows]


def lecture(lecture_id):
    """Одна пара; немає такої - None."""
    return next(iter(_lectures("l.id = ?", lecture_id)), None)


def past_lectures():
    """Завершені пари, нові спершу."""
    return _lectures("l.status = 'finished'")


def unfinished_lectures():
    """Незавершені пари. Під час запуску програми це ті, які обірвав збій."""
    return _lectures("l.status <> 'finished'")


def delete_lecture(lecture_id):
    """Прибрати пару, все про неї та її звук. Звук не видалився (файл зайнятий) - пара лишається, можна повторити."""
    with _db(write=True) as db:
        folder = _folder(db, lecture_id)
        exports = [r[0] for r in db.execute(
            "SELECT e.path FROM export e JOIN note n ON n.id = e.note_id WHERE n.lecture_id = ?", (lecture_id,))]
        db.execute("DELETE FROM lecture WHERE id = ?", (lecture_id,))
        try:
            _remove_folder(folder, exports)
        except OSError as e:
            raise LectureError(phrase("Звук пары не удалился, поэтому пара осталась в списке. Закрой программы, "
                                      "где он открыт, и попробуй ещё раз. ({err})", err=e)) from e


# ---------------------------------------------------------------- тека зі звуком

def _key(path):
    return os.path.normcase(os.path.realpath(path))


def _folder(db, lecture_id):
    """Тека пари. У назві є час початку: номер видаленої пари база може віддати новій."""
    row = db.execute("SELECT started_at FROM lecture WHERE id = ?", (lecture_id,)).fetchone()
    if not row:
        raise LectureError(phrase("Этой пары больше нет."))
    return os.path.join(LECTURES_DIR, f"{row[0].replace(':', '-')}_{lecture_id}")


def _remove_folder(folder, keep):
    """Видалити теку, але лише всередині workspace/lectures; файли keep (експортовані конспекти) лишаються."""
    if not os.path.lexists(folder):
        return
    if os.path.dirname(_key(folder)) != _key(LECTURES_DIR):
        raise OSError(f"outside lectures: {folder}")
    keep = [_key(p) for p in keep]
    with os.scandir(folder) as entries:
        for e in list(entries):
            k = _key(e.path)
            if any(p == k or p.startswith(k + os.sep) for p in keep):
                continue
            if e.is_dir(follow_symlinks=False):
                shutil.rmtree(e.path)
            else:
                os.remove(e.path)
    if not os.listdir(folder):
        os.rmdir(folder)


def audio_dir(lecture_id):
    """Тека для звуку пари; якщо її ще немає - створюється."""
    with _db() as db:
        folder = _folder(db, lecture_id)
        os.makedirs(folder, exist_ok=True)
        return folder


# ---------------------------------------------------------------- шматки й розшифровка

def add_chunk(lecture_id, start_ms, audio_path, duration_ms=0):
    """Новий шматок запису. audio_path - файл у теці пари (audio_dir): інакше він не видалився б разом із нею."""
    with _db(write=True) as db:
        if not _key(audio_path).startswith(_key(_folder(db, lecture_id)) + os.sep):
            raise ValueError(f"audio outside lecture folder: {audio_path}")
        return db.execute("INSERT INTO chunk(lecture_id, start_ms, duration_ms, audio_path) VALUES (?,?,?,?)",
                          (lecture_id, start_ms, duration_ms, os.path.relpath(audio_path, LECTURES_DIR))).lastrowid


def set_chunk_duration(chunk_id, duration_ms):
    with _db(write=True) as db:
        db.execute("UPDATE chunk SET duration_ms = ? WHERE id = ?", (duration_ms, chunk_id))


def pending_chunks(lecture_id=None):
    """Шматки без розшифровки, старі спершу. duration_ms = 0: шматок ще пишеться або його обірвав збій."""
    with _db() as db:
        rows = _rows(db.execute("""
            SELECT c.id, c.lecture_id, c.start_ms, c.duration_ms, c.audio_path
            FROM chunk c LEFT JOIN transcript t ON t.chunk_id = c.id
            WHERE t.chunk_id IS NULL AND (:l IS NULL OR c.lecture_id = :l)
            ORDER BY c.lecture_id, c.start_ms""", {"l": lecture_id}))
    for r in rows:
        r["audio_path"] = r["audio_path"] and os.path.join(LECTURES_DIR, r["audio_path"])
    return rows


def save_transcript(chunk_id, text, model):
    """Текст шматка; повторний виклик замінює його. З останнім шматком завершеної пари оновлюється пошук."""
    with _db(write=True) as db:
        db.execute("""INSERT INTO transcript(chunk_id, text, model, created_at) VALUES (?,?,?,?)
                      ON CONFLICT(chunk_id) DO UPDATE SET text = excluded.text, model = excluded.model,
                                                          created_at = excluded.created_at""",
                   (chunk_id, text, model, _now()))
        _index_if_transcribed(db, db.execute("SELECT lecture_id FROM chunk WHERE id = ?", (chunk_id,)).fetchone()[0])


def _index_if_transcribed(db, lecture_id):
    """Розшифровку завершено: пара закінчена й шматків у черзі немає."""
    if db.execute("""SELECT l.status = 'finished' AND NOT EXISTS (
                         SELECT 1 FROM chunk c LEFT JOIN transcript t ON t.chunk_id = c.id
                         WHERE c.lecture_id = l.id AND t.chunk_id IS NULL)
                     FROM lecture l WHERE l.id = ?""", (lecture_id,)).fetchone()[0]:
        memory_search.index_lecture(db, lecture_id)


# ---------------------------------------------------------------- теми, конспект, підказки

def save_topics(lecture_id, title, summary, topics):
    """Назва й короткий зміст пари та її теми [{"start_ms", "title", "summary"}]; попередні теми замінюються."""
    with _db(write=True) as db:
        _change_lecture(db, lecture_id, title=title, summary=summary)
        db.execute("DELETE FROM topic WHERE lecture_id = ?", (lecture_id,))
        db.executemany("INSERT INTO topic(lecture_id, start_ms, title, summary) VALUES (?,?,?,?)",
                       [(lecture_id, t["start_ms"], t["title"], t["summary"]) for t in topics])
        memory_search.index_lecture(db, lecture_id)


def topics(lecture_id):
    with _db() as db:
        return _rows(db.execute("SELECT start_ms, title, summary FROM topic WHERE lecture_id = ? ORDER BY start_ms", (lecture_id,)))


def save_note(lecture_id, model, items):
    """Новий конспект з усіма пунктами -> його номер. Пункт: {"section": назва розділу, "heading"} і, якщо є,
    "body", "start_ms", "needs_check". Порядок у розділі - як у списку; попередні конспекти лишаються."""
    with _db(write=True) as db:
        sections = dict(db.execute("SELECT name, id FROM section"))
        note_id = db.execute("INSERT INTO note(lecture_id, model, created_at) VALUES (?,?,?)",
                             (lecture_id, model, _now())).lastrowid
        for position, item in enumerate(items, 1):
            if item["section"] not in sections:
                raise LectureError(phrase("В конспекте нет раздела «{name}».", name=item["section"]))
            db.execute("""INSERT INTO note_item(note_id, section_id, position, heading, body, start_ms, needs_check)
                          VALUES (?,?,?,?,?,?,?)""",
                       (note_id, sections[item["section"]], position, item["heading"], item.get("body"),
                        item.get("start_ms"), int(bool(item.get("needs_check")))))
        memory_search.index_lecture(db, lecture_id)
        return note_id


def last_note(lecture_id):
    """Останній конспект пари з пунктами в порядку розділів; немає - None."""
    with _db() as db:
        found = _rows(db.execute("""SELECT id, lecture_id, model, created_at FROM note WHERE lecture_id = ?
                                    ORDER BY created_at DESC, id DESC LIMIT 1""", (lecture_id,)))
        if not found:
            return None
        items = _rows(db.execute("""SELECT s.name AS section, i.heading, i.body, i.start_ms, i.needs_check
                                    FROM note_item i JOIN section s ON s.id = i.section_id
                                    WHERE i.note_id = ? ORDER BY s.position, i.position""", (found[0]["id"],)))
    for i in items:
        i["needs_check"] = bool(i["needs_check"])
    return {**found[0], "items": items}


def save_export(note_id, path):
    """Куди збережено файл конспекту (сам файл пише notes.py)."""
    with _db(write=True) as db:
        db.execute("INSERT INTO export(note_id, path, exported_at) VALUES (?,?,?)", (note_id, os.path.abspath(path), _now()))


def save_hint(heard, answer, lecture_id=None, at_ms=None):
    """Підказка за F7: почуте запитання й основна відповідь -> номер підказки. Поза парою - без lecture_id."""
    with _db(write=True) as db:
        hint_id = db.execute("INSERT INTO hint(lecture_id, at_ms, heard, created_at) VALUES (?,?,?,?)",
                             (lecture_id, at_ms, heard, _now())).lastrowid
        _add_answer(db, hint_id, None, answer)
        return hint_id


def add_hint_answer(hint_id, request, text):
    """Ще одна відповідь на ту саму підказку; request - що попросив користувач («Коротше», своє запитання)."""
    with _db(write=True) as db:
        _add_answer(db, hint_id, request, text)


def _add_answer(db, hint_id, request, text):
    db.execute("INSERT INTO hint_answer(hint_id, request, text, created_at) VALUES (?,?,?,?)", (hint_id, request, text, _now()))


def save_explanation(lecture_id, from_ms, to_ms, text):
    """Відповідь на «Про що мова?» про відрізок пари."""
    with _db(write=True) as db:
        return db.execute("INSERT INTO explanation(lecture_id, from_ms, to_ms, text, created_at) VALUES (?,?,?,?,?)",
                          (lecture_id, from_ms, to_ms, text, _now())).lastrowid


# ---------------------------------------------------------------- пошук: параметри й відповіді - як у memory_search

def catalog(*args, **kw):
    with _db() as db:
        return memory_search.catalog(db, *args, **kw)


def search(*args, **kw):
    with _db() as db:
        return memory_search.search(db, *args, **kw)


def open_chunks(*args, **kw):
    with _db() as db:
        return memory_search.open_chunks(db, *args, **kw)


def context(*args, **kw):
    with _db() as db:
        return memory_search.context(db, *args, **kw)


def rebuild_index():
    """Зібрати індекс усіх пар заново. Кожна пара - окрема транзакція, щоб не затримувати запис, який іде зараз."""
    with _db() as db:
        ids = [r[0] for r in db.execute("SELECT id FROM lecture")]
    for i in ids:
        with _db(write=True) as db:
            if db.execute("SELECT 1 FROM lecture WHERE id = ?", (i,)).fetchone():    # могли видалити тим часом
                memory_search.index_lecture(db, i)
