# -*- coding: utf-8 -*-
"""Пам'ять лекцій: усе, що програма зберігає про пари, і чати (запитання й відповіді; їх читає й пише history.py).

Решта програми викликає функції звідси й не знає, яка база всередині; пошук - memory_search.py, таблиці - memory_schema.sql.
Великі документи лежать у тій самій базі, але окремо від пар: documents.py.
Кожен виклик відкриває власне підключення й закриває його, тому функції можна викликати з будь-яких потоків.
Зміна - одна транзакція: або записалося все, або нічого. Не вийшло - LectureError з готовим поясненням для людини.

Звук пари лежить у її теці (audio_dir) всередині workspace/lectures; у базі - шлях відносно workspace/lectures,
щоб перенесена тека програми не губила записи. Функції приймають і повертають повні шляхи."""

import datetime
import glob
import os
import re
import shutil
import sqlite3
import threading
from contextlib import closing, contextmanager

from . import memory_search
from ..config import LECTURES_DIR
from ..phrase import phrase

DB_PATH = os.path.join(LECTURES_DIR, "memory.db")
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "memory_schema.sql")
MIGRATE_PATH = os.path.join(os.path.dirname(SCHEMA_PATH), "migrate_{}.sql")     # перехід на схему {} з попередньої
SCHEMA_VERSION = 5                  # PRAGMA user_version у memory_schema.sql
BUSY_MS = 10_000                    # скільки чекати, поки інший потік допише своє

_schema_lock = threading.Lock()


class LectureError(Exception):
    """Дія з пам'яттю лекцій не вдалася; текст - готове пояснення для людини."""


class LectureGone(LectureError):
    """Пару видалили, поки з нею працювали."""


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


def _statements(path):
    """Команди файлу по одній: executescript сам завершив би відкриту транзакцію."""
    sql = ""
    with open(path, encoding="utf-8") as f:
        for line in f:
            sql += line
            if sqlite3.complete_statement(sql):
                yield sql
                sql = ""


def _copy_path():
    """Копія бази, зроблена перед переходом на схему 2: memory_v1.db поруч із базою."""
    return os.path.splitext(DB_PATH)[0] + "_v1.db"


def _drop_copy():
    for path in glob.glob(glob.escape(_copy_path()) + "*"):     # разом із тим, що SQLite міг лишити поруч
        os.remove(path)


def _back_up():
    """Копіює сам SQLite: база в режимі WAL, і частина даних може бути ще не в memory.db, а поруч."""
    _drop_copy()                                        # недописана копія від невдалої спроби
    with closing(sqlite3.connect(DB_PATH)) as src, closing(sqlite3.connect(_copy_path())) as copy:
        src.backup(copy)


def _migrate(db):
    """Стара схема -> теперішня, по одній версії за раз; усе - одна транзакція."""
    with _schema_lock:
        db.execute("BEGIN IMMEDIATE")                   # поки робиться копія, ніхто нічого не допише
        while (version := _version(db)) < SCHEMA_VERSION:       # інший потік міг щойно перейти
            if version == 1:
                _migrate_hints(db)
            else:
                _run_file(db, version + 1)
        db.commit()


def _run_file(db, version):
    for sql in _statements(MIGRATE_PATH.format(version)):
        db.execute(sql)


def _migrate_hints(db):
    """Схема 1 -> 2: старі підказки стають запитаннями. Таблиці видаляються, тому перед змінами - копія бази."""
    _back_up()
    hints = _rows(db.execute("SELECT * FROM hint ORDER BY id"))
    answers = _rows(db.execute("SELECT * FROM hint_answer ORDER BY id"))
    _run_file(db, 2)
    for h in hints:
        _move_hint(db, h, [a for a in answers if a["hint_id"] == h["id"]])


def _move_hint(db, hint, answers):
    """Підказка зі схеми 1 -> окремий чат: основна відповідь, далі уточнення до неї."""
    chat_id = f"hint {hint['id']}"
    where = {"lecture_id": hint["lecture_id"], "at_ms": hint["at_ms"] if (hint["at_ms"] or 0) >= 0 else None}
    main = next((a for a in answers if a["request"] is None), None)
    first = _add_question(db, chat_id, "f7", hint["heard"], main["text"] if main else "", hint["created_at"], **where)
    for a in answers:
        if a is not main:
            _add_question(db, chat_id, "hint", a["request"] or hint["heard"], a["text"], a["created_at"], parent_id=first, **where)


def _open():
    os.makedirs(LECTURES_DIR, exist_ok=True)
    db = memory_search.connect(DB_PATH)                 # тут же вмикається foreign_keys
    try:
        db.isolation_level = None                       # транзакції починає лише _db
        db.execute(f"PRAGMA busy_timeout = {BUSY_MS}")
        db.create_function("fold", 1, str.casefold, deterministic=True)     # lower() у SQLite не знає кирилиці
        version = _version(db)
        if version > SCHEMA_VERSION:
            raise LectureError(phrase("Память лекций создана более новой версией программы. Обнови программу — "
                                      "записи на месте, их никто не трогал."))
        if version == 0:
            _create(db)
        elif version < SCHEMA_VERSION:
            _migrate(db)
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
    """note - конспект є; saved - його останню версію вже збережено у файл; text_ms - скільки вже розшифровано,
    queue - скільки шматків ще чекають розшифровки."""
    last = "(SELECT id FROM note WHERE lecture_id = l.id ORDER BY created_at DESC, id DESC LIMIT 1)"
    with _db() as db:
        rows = _rows(db.execute(f"""
            SELECT l.id, l.subject_id, s.name AS subject, l.title, l.summary, l.started_at, l.status,
                   (SELECT coalesce(max(start_ms + duration_ms), 0) FROM chunk WHERE lecture_id = l.id) AS duration_ms,
                   (SELECT coalesce(sum(c.duration_ms), 0) FROM chunk c JOIN transcript t ON t.chunk_id = c.id
                    WHERE c.lecture_id = l.id) AS text_ms,
                   (SELECT count(*) FROM chunk c LEFT JOIN transcript t ON t.chunk_id = c.id
                    WHERE c.lecture_id = l.id AND t.chunk_id IS NULL) AS queue,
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
    """Шматки без розшифровки, старі спершу; status - їхньої пари. duration_ms = 0: шматок ще пишеться або його обірвав збій."""
    with _db() as db:
        rows = _rows(db.execute("""
            SELECT c.id, c.lecture_id, c.start_ms, c.duration_ms, c.audio_path, l.status
            FROM chunk c JOIN lecture l ON l.id = c.lecture_id LEFT JOIN transcript t ON t.chunk_id = c.id
            WHERE t.chunk_id IS NULL AND (:l IS NULL OR c.lecture_id = :l)
            ORDER BY c.lecture_id, c.start_ms""", {"l": lecture_id}))
    for r in rows:
        r["audio_path"] = r["audio_path"] and os.path.join(LECTURES_DIR, r["audio_path"])
    return rows


def recorded_chunks(lecture_id):
    """Дописані шматки пари, для яких є звук: [{id, start_ms, duration_ms, audio_path}] за часом."""
    with _db() as db:
        rows = _rows(db.execute("""SELECT id, start_ms, duration_ms, audio_path FROM chunk
            WHERE lecture_id = ? AND duration_ms > 0 AND audio_path IS NOT NULL ORDER BY start_ms""", (lecture_id,)))
    return [{**r, "audio_path": os.path.join(LECTURES_DIR, r["audio_path"])} for r in rows]


def save_transcript(chunk_id, text, model):
    """Текст шматка; повторний виклик замінює його, якщо абзац не виправляли. З останнім шматком завершеної пари оновлюється пошук."""
    save_transcripts([(chunk_id, None, text)], model)


def save_transcripts(texts, model):
    """[(номер шматка, audio_path, текст)], розпізнані разом: зберігаються всі або жодного. Пару тим часом видалили - LectureGone:
    номер видаленого шматка база віддає новому, тому звіряється й файл (None - не звіряти). Виправлений абзац не змінюється."""
    with _db(write=True) as db:
        lectures = set()
        for chunk_id, path, text in texts:
            row = db.execute("SELECT lecture_id, audio_path FROM chunk WHERE id = ?", (chunk_id,)).fetchone()
            if not row or path and row[1] != os.path.relpath(path, LECTURES_DIR):
                raise LectureGone(phrase("Этой пары больше нет."))
            lectures.add(row[0])
            db.execute("""INSERT INTO transcript(chunk_id, text, model, created_at) VALUES (?,?,?,?)
                          ON CONFLICT(chunk_id) DO UPDATE SET text = excluded.text, model = excluded.model,
                                                              created_at = excluded.created_at
                          WHERE transcript.fixed_by IS NULL""",
                       (chunk_id, text, model, _now()))
        for lecture_id in lectures:
            _index_if_transcribed(db, lecture_id)


def transcript(lecture_id):
    """Уся пара по шматках: id, start_ms, duration_ms, text (None - ще в черзі), heard - текст до виправлень і fixed_by - хто виправив
    останнім: person або ai (обидва None - абзац не змінювали)."""
    with _db() as db:
        return _rows(db.execute("""SELECT c.id, c.start_ms, c.duration_ms, t.text, t.heard, t.fixed_by
                                   FROM chunk c LEFT JOIN transcript t ON t.chunk_id = c.id
                                   WHERE c.lecture_id = ? ORDER BY c.start_ms""", (lecture_id,)))


def _paragraph(db, lecture_id, chunk_id):
    """-> (text, heard, fixed_by) шматка саме цієї пари: номери видалених шматків база роздає знову."""
    row = db.execute("""SELECT t.text, t.heard, t.fixed_by FROM transcript t JOIN chunk c ON c.id = t.chunk_id
                        WHERE c.id = ? AND c.lecture_id = ?""", (chunk_id, lecture_id)).fetchone()
    if not row:
        raise LectureGone(phrase("Этого абзаца больше нет."))
    return row


def _set_paragraph(db, chunk_id, text, heard, fixed_by):
    """model і created_at лишаються: за created_at рахується термін видалення звуку. Пошук оновлює той, хто викликав."""
    db.execute("UPDATE transcript SET text = ?, heard = ?, fixed_by = ? WHERE chunk_id = ?", (text, heard, fixed_by, chunk_id))


def fix_places(text, old, new):
    """Де в тексті стоїть old: [(початок, кінець)], лише цілими словами, великі й малі літери однакові. Місце, де вже написано new, не
    рахується: з «Кодда» -> «Бойса — Кодда» не вийде «Бойса — Бойса — Кодда»."""
    def phrase_at(words, flags=0):
        words = r"\s+".join(map(re.escape, words.split()))
        return [m.span() for m in re.finditer(rf"(?<!\w)(?<!\w['’ʼ`]){words}(?!\w|['’ʼ`]\w)", text, flags)]
    ready = phrase_at(new)
    return [(a, b) for a, b in phrase_at(old, re.I) if not any(x <= a and b <= y for x, y in ready)]


def _apply_fixes(db, lecture_id, fixes):
    """Виправлення від ІІ [(номер шматка, як почуто, як правильно)] -> скільки з них спрацювало. Текст - теперішній, а не той, який читала
    модель; абзац, виправлений людиною, не змінюється."""
    chunks, done = {}, 0
    for chunk_id, old, new in fixes:
        chunks.setdefault(chunk_id, []).append((old, new))
    for chunk_id, pairs in chunks.items():
        text, heard, fixed_by = _paragraph(db, lecture_id, chunk_id)
        if fixed_by == "person":
            continue
        heard, places = text if heard is None else heard, []
        for old, new in pairs:                          # усі місця шукаємо в тексті до змін: одне виправлення не править інше
            free = [(a, b, new) for a, b in fix_places(text, old, new) if all(b <= x or a >= y for x, y, _ in places)]
            done += bool(free)
            places += free
        for a, b, new in sorted(places, reverse=True):
            text = text[:a] + new + text[b:]
        if places:
            _set_paragraph(db, chunk_id, *((heard, None, None) if text == heard else (text, heard, "ai")))
    return done


def fix_transcript(lecture_id, chunk_id, text):
    """Абзац, виправлений людиною. Почуте програмою зберігається один раз; той самий текст, що й почутий, - абзац знову не змінений."""
    text = text.strip()
    if not text:
        raise LectureError(phrase("Пустой абзац не сохраняется. Впиши текст или нажми «Отменить»."))
    with _db(write=True) as db:
        now, heard, _ = _paragraph(db, lecture_id, chunk_id)
        heard = now if heard is None else heard
        same = text == heard.strip()
        _set_paragraph(db, chunk_id, *((heard, None, None) if same else (text, heard, "person")))
        _index_if_transcribed(db, lecture_id)


def restore_transcript(lecture_id, chunk_id):
    """Повернути абзац, як його почула програма."""
    with _db(write=True) as db:
        _, heard, _ = _paragraph(db, lecture_id, chunk_id)
        if heard is not None:
            _set_paragraph(db, chunk_id, heard, None, None)
            _index_if_transcribed(db, lecture_id)


def drop_audio(days):
    """Прибрати звук, розшифрований days днів тому або раніше, - лише завершених пар. Нерозшифрований звук не чіпається ніколи.
    -> скільки файлів видалено; зайнятий файл лишається до наступного разу."""
    until = (datetime.datetime.now() - datetime.timedelta(days=days)).isoformat(timespec="seconds")
    with _db() as db:
        old = db.execute("""SELECT c.id, c.audio_path FROM chunk c JOIN lecture l ON l.id = c.lecture_id
                            JOIN transcript t ON t.chunk_id = c.id
                            WHERE l.status = 'finished' AND c.audio_path IS NOT NULL AND t.created_at <= ?""", (until,)).fetchall()
    gone, count = [], 0
    for chunk_id, path in old:
        path = os.path.join(LECTURES_DIR, path)
        if not _key(path).startswith(_key(LECTURES_DIR) + os.sep):      # шлях у базі зіпсовано: чужих файлів не чіпаємо
            continue
        try:
            os.remove(path)
            count += 1
        except FileNotFoundError:
            pass
        except OSError as e:
            print("[память лекций] звук не удалился:", e)
            continue
        gone.append((chunk_id,))
    if gone:
        with _db(write=True) as db:
            db.executemany("UPDATE chunk SET audio_path = NULL WHERE id = ?", gone)
    return count


def _index_if_transcribed(db, lecture_id):
    """Розшифровку завершено: пара закінчена й шматків у черзі немає."""
    if db.execute("""SELECT l.status = 'finished' AND NOT EXISTS (
                         SELECT 1 FROM chunk c LEFT JOIN transcript t ON t.chunk_id = c.id
                         WHERE c.lecture_id = l.id AND t.chunk_id IS NULL)
                     FROM lecture l WHERE l.id = ?""", (lecture_id,)).fetchone()[0]:
        memory_search.index_lecture(db, lecture_id)


# ---------------------------------------------------------------- теми, конспект

def sections():
    """Розділи конспекту за порядком: [{"name", "instruction"}]. Їхній список живе лише в базі."""
    with _db() as db:
        return _rows(db.execute("SELECT name, instruction FROM section ORDER BY position"))


def marks(lecture_id):
    """Що студент робив під час пари, за часом: [{"kind", "from_ms", "to_ms", "text"}]. kind: asked - питав сам, heard - запитання,
    яке прозвучало на парі (F7), lost - загубив нитку («Про що мова?»). Відповідей ІІ тут немає навмисно."""
    with _db() as db:
        return _rows(db.execute("""
            SELECT CASE source WHEN 'f7' THEN 'heard' ELSE 'asked' END AS kind, at_ms AS from_ms, at_ms AS to_ms, text FROM question
            WHERE lecture_id = :l AND at_ms IS NOT NULL AND source IN ('voice', 'text', 'hint', 'f7')
            UNION ALL SELECT 'lost', from_ms, to_ms, '' FROM explanation WHERE lecture_id = :l
            ORDER BY from_ms""", {"l": lecture_id}))


def _put_topics(db, lecture_id, title, summary, topics):
    _change_lecture(db, lecture_id, title=title, summary=summary)
    db.execute("DELETE FROM topic WHERE lecture_id = ?", (lecture_id,))
    db.executemany("INSERT INTO topic(lecture_id, start_ms, title, summary) VALUES (?,?,?,?)",
                   [(lecture_id, t["start_ms"], t["title"], t["summary"]) for t in topics])


def save_topics(lecture_id, title, summary, topics):
    """Назва й короткий зміст пари та її теми [{"start_ms", "title", "summary"}]; попередні теми замінюються."""
    with _db(write=True) as db:
        _put_topics(db, lecture_id, title, summary, topics)
        memory_search.index_lecture(db, lecture_id)


def topics(lecture_id):
    with _db() as db:
        return _rows(db.execute("SELECT start_ms, title, summary FROM topic WHERE lecture_id = ? ORDER BY start_ms", (lecture_id,)))


def _put_note(db, lecture_id, model, items):
    known = dict(db.execute("SELECT name, id FROM section"))
    note_id = db.execute("INSERT INTO note(lecture_id, model, created_at) VALUES (?,?,?)",
                         (lecture_id, model, _now())).lastrowid
    for position, item in enumerate(items, 1):
        if item["section"] not in known:
            raise LectureError(phrase("В конспекте нет раздела «{name}».", name=item["section"]))
        db.execute("""INSERT INTO note_item(note_id, section_id, position, heading, body, start_ms, needs_check)
                      VALUES (?,?,?,?,?,?,?)""",
                   (note_id, known[item["section"]], position, item["heading"], item.get("body"),
                    item.get("start_ms"), int(bool(item.get("needs_check")))))
    return note_id


def save_note(lecture_id, model, items):
    """Новий конспект з усіма пунктами -> його номер. Пункт: {"section": назва розділу, "heading"} і, якщо є,
    "body", "start_ms", "needs_check". Порядок у розділі - як у списку; попередні конспекти лишаються."""
    with _db(write=True) as db:
        note_id = _put_note(db, lecture_id, model, items)
        memory_search.index_lecture(db, lecture_id)
        return note_id


def save_whole_note(lecture_id, model, title, summary, topics, items, fixes=()):
    """Назва, зміст, теми, пункти й виправлення розшифровки (_apply_fixes) однією транзакцією: нових тем зі старими пунктами не буває.
    -> (номер конспекту, скільки виправлень спрацювало)"""
    with _db(write=True) as db:
        _put_topics(db, lecture_id, title, summary, topics)
        note_id = _put_note(db, lecture_id, model, items)
        fixed = _apply_fixes(db, lecture_id, fixes)
        memory_search.index_lecture(db, lecture_id)
        return note_id, fixed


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


def save_explanation(lecture_id, from_ms, to_ms, text):
    """Відповідь на «Про що мова?» про відрізок пари."""
    with _db(write=True) as db:
        return db.execute("INSERT INTO explanation(lecture_id, from_ms, to_ms, text, created_at) VALUES (?,?,?,?,?)",
                          (lecture_id, from_ms, to_ms, text, _now())).lastrowid


# ---------------------------------------------------------------- чати: запитання й відповіді

_FOUND = "(:q = '' OR instr(fold(text || char(10) || answer), :q))"        # пошук без урахування регістру


def _add_question(db, chat_id, source, text, answer, created_at, mode="", error="", parent_id=None, lecture_id=None, at_ms=None):
    """Чат з'являється разом із першим запитанням. Підказки, якої в цьому чаті вже немає, уточнення не тримається."""
    db.execute("INSERT INTO chat(id, created_at) VALUES (?,?) ON CONFLICT(id) DO NOTHING", (chat_id, created_at))
    return db.execute("""
        INSERT INTO question(chat_id, parent_id, lecture_id, at_ms, source, text, answer, mode, error, created_at)
        VALUES (:chat, (SELECT id FROM question WHERE id = :parent AND chat_id = :chat), :lecture, :at, :source, :text, :answer,
                :mode, :error, :created)""",
                      {"chat": chat_id, "parent": parent_id, "lecture": lecture_id, "at": at_ms, "source": source, "text": text,
                       "answer": answer, "mode": mode, "error": error or None, "created": created_at}).lastrowid


def save_question(chat_id, source, text, answer, mode="", error="", parent_id=None, lecture_id=None, at_ms=None):
    """Запитання з відповіддю -> його номер. source: voice, text, f7, hint, materials; parent_id - підказка, яку уточнюють."""
    with _db(write=True) as db:
        return _add_question(db, chat_id, source, text, answer, _now(), mode, error, parent_id, lecture_id, at_ms)


def import_questions(records):
    """Старі записи [{"chat_id", "source", "text", "answer", "created_at", "mode", "error"}] за порядком -> скільки додано.
    Одна транзакція; те, що вже є в базі, вдруге не додається. Уточнення прив'язується до останньої підказки свого чату."""
    with _db(write=True) as db:
        known = {r[1:]: r[0] for r in db.execute("SELECT id, chat_id, created_at, source, text, answer FROM question")}
        added, hints = 0, {}
        for r in records:
            chat_id, source = r["chat_id"], r["source"]
            number = known.get((chat_id, r["created_at"], source, r["text"], r["answer"]))
            if number is None:
                number = _add_question(db, **r, parent_id=hints.get(chat_id) if source == "hint" else None)
                added += 1
            if source == "f7":
                hints[chat_id] = number
        return added


def questions(query="", limit=2000):
    """Запитання всіх чатів, нові спершу; query - шукати в запитанні й відповіді."""
    with _db() as db:
        return _rows(db.execute(f"SELECT * FROM question WHERE {_FOUND} ORDER BY created_at DESC, id DESC LIMIT :n",
                                {"q": query.strip().casefold(), "n": limit}))


def chat_questions(chat_id):
    """Запитання одного чату за порядком."""
    with _db() as db:
        return _rows(db.execute("SELECT * FROM question WHERE chat_id = ? ORDER BY id", (chat_id,)))


def chats(query="", limit=300):
    """Чати, у яких знайшлося query, - спершу ті, де питали останніми: id, n (скільки запитань), text і source першого
    запитання, created_at останнього."""
    with _db() as db:
        return _rows(db.execute(f"""
            SELECT c.id, c.n, first.text, first.source, last.created_at
            FROM (SELECT chat_id AS id, count(*) AS n, min(id) AS a, max(id) AS b FROM question GROUP BY chat_id) c
            JOIN question first ON first.id = c.a JOIN question last ON last.id = c.b
            WHERE :q = '' OR c.id IN (SELECT chat_id FROM question WHERE {_FOUND})
            ORDER BY last.created_at DESC, last.id DESC LIMIT :n""", {"q": query.strip().casefold(), "n": limit}))


def count_questions():
    with _db() as db:
        return db.execute("SELECT count(*) FROM question").fetchone()[0]


def delete_chats():
    """Прибрати всі чати й копію бази, зроблену перед переходом на схему 2: старі підказки є і в ній. Пари лишаються.
    Копія не видалилася (файл зайнятий) - чати теж лишаються, можна повторити."""
    with _db(write=True) as db:
        db.execute("PRAGMA secure_delete = ON")         # інакше текст лишився б у вільних місцях файлу бази
        db.execute("DELETE FROM chat")                  # запитання зникають разом із чатами
        _drop_copy()


# ---------------------------------------------------------------- пошук: параметри й відповіді - як у memory_search

def catalog(*args, **kw):
    with _db() as db:
        return memory_search.catalog(db, *args, **kw)


def recent(*args, **kw):
    with _db() as db:
        return memory_search.recent(db, *args, **kw)


def searchable():
    """Чи є хоч одна розшифрована пара (у пошук пара потрапляє, коли закінчена й розшифрована)."""
    with _db() as db:
        return bool(db.execute("SELECT EXISTS (SELECT 1 FROM search)").fetchone()[0])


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
