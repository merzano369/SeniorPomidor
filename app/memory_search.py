# -*- coding: utf-8 -*-
"""Пошук по пам'яті лекцій. Три кроки, від дешевого до дорогого:
catalog() - перелік пар, search() - короткі картки, open_chunks() - дослівний текст.
context() робить усе за один раз: для моделей, які не вміють викликати інструменти."""

import re
import sqlite3

TOPIC, ITEM, CHUNK = 1, 2, 3                 # rowid в індексі = id * 4 + вид
_WORD = re.compile(r"[^\W_]+")
_APOS = re.compile(r"(?<=\w)['’ʼ`](?=\w)")
_STOP = set("""а або але б би бо був була були було в вам вас ви від він вона воно вони все всі
де для до дуже є ж за з зі і із й її їх його як яка яке який які коли може ми на над нам нас наш не ні
ну о об он от ось по при про с саме себе собі та так такий таке там те тим то тобто той тому тут ти у
це цей ця ці чи чим чого чому ще що щоб якщо
как что это или для при его она они был была быть так там тут если чтобы the a an of to in is are and or""".split())
# Закінчення українських і російських слів. Дієслівних на -ати немає навмисно: вони псують «квадрати», «результати».
_END = sorted("""уванням уванню уваннях ування увань юванням юванню юваннях ювання ювань
енням енню еннях еннями ення ень анням анню аннях аннями ання ань інням інню іннях іння інь
іями ями ами іях ях ах іям ям ам ією єю ею ою ого ому ими іми им ім их іх ий ій ої ую юю ая яя ові еві єві
ість істю ості остей остям остями остях ем єм ом ії ія ію ей ів їв а я о е є и і ї у ю ь й
ого его ему ыми ых ый ой яя ое ее ость остью ости ением ения ению ений ние ниями ы э""".split(), key=len, reverse=True)


def stem(word):
    """Груба основа слова: «залежність», «залежностей» -> «залежн». Без словника, бо український має ліцензію GPL."""
    if len(word) < 5 or word.isascii() or any(c.isdigit() for c in word):
        return word
    for _ in range(2):                       # двічі, щоб «система» і «систем» дали одне й те саме
        for e in _END:
            if word.endswith(e) and len(word) - len(e) >= 4:
                word = word[:-len(e)]
                break
        else:
            break
    return word


def words(text):
    text = _APOS.sub("", text.lower())
    return [stem(w) for w in _WORD.findall(text) if w not in _STOP and (len(w) > 1 or w.isdigit())]


def norm(text):
    return " ".join(words(text or ""))


def connect(path):
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys = ON")
    return db


def _latest_note(lecture="l.id"):
    return f"(SELECT id FROM note WHERE lecture_id = {lecture} ORDER BY created_at DESC, id DESC LIMIT 1)"


def index_lecture(db, lecture_id):
    """Зібрати індекс пари заново. Викликати після розшифровки, після тем і після конспекту."""
    old = [r[0] for r in db.execute(
        """SELECT id*4+1 FROM topic WHERE lecture_id=:l
           UNION ALL SELECT i.id*4+2 FROM note_item i JOIN note n ON n.id=i.note_id WHERE n.lecture_id=:l
           UNION ALL SELECT id*4+3 FROM chunk WHERE lecture_id=:l""", {"l": lecture_id})]
    db.executemany("DELETE FROM search WHERE rowid=?", [(r,) for r in old])
    title = db.execute("SELECT title FROM lecture WHERE id=?", (lecture_id,)).fetchone()[0] or ""
    topics = db.execute("SELECT id, start_ms, title, summary FROM topic WHERE lecture_id=? ORDER BY start_ms",
                        (lecture_id,)).fetchall()

    def topic_at(ms):                        # пункт конспекту знаходиться і за своєю темою
        found = ""
        for _, start, name, _ in topics:
            if ms is not None and start <= ms:
                found = name
        return found

    # У шматків назви теми немає навмисно: вона однакова для всіх сусідів і лише додає шуму.
    # До потрібного шматка ведуть тема й пункт конспекту через start_ms.
    rows = [(i * 4 + TOPIC, norm(f"{title} {name}"), norm(summary)) for i, _, name, summary in topics]
    rows += [(i * 4 + ITEM, norm(f"{topic_at(ms)} {head}"), norm(body)) for i, ms, head, body in db.execute(
        f"SELECT id, start_ms, heading, body FROM note_item WHERE note_id = {_latest_note('?')}", (lecture_id,))]
    rows += [(i * 4 + CHUNK, "", norm(text)) for i, ms, text in db.execute(
        "SELECT c.id, c.start_ms, t.text FROM chunk c JOIN transcript t ON t.chunk_id=c.id WHERE c.lecture_id=?",
        (lecture_id,))]
    db.executemany("INSERT INTO search(rowid, title, body) VALUES (?,?,?)", rows)


def _clock(ms):
    return "" if ms is None else f"{ms // 60000}:{ms // 1000 % 60:02d}"


def catalog(db, subject=None, limit=30):
    """Крок 1. Перелік пар: предмет, дата, тема, про що була."""
    return db.execute(
        """SELECT l.id, coalesce(s.name,'Без предмета'), substr(l.started_at,1,10), coalesce(l.title,''), coalesce(l.summary,'')
           FROM lecture l LEFT JOIN subject s ON s.id=l.subject_id
           WHERE :s IS NULL OR s.name=:s ORDER BY l.started_at DESC LIMIT :n""", {"s": subject, "n": limit}).fetchall()


_CARD = f"""
WITH hit AS (SELECT rowid AS r, bm25(search, 2.0, 1.0) AS score FROM search WHERE search MATCH :q ORDER BY score LIMIT :pool),
card AS (
  SELECT 1 kind, t.id, t.lecture_id, t.start_ms, t.title head, t.summary body, h.score FROM hit h JOIN topic t ON h.r%4=1 AND t.id=h.r/4
  UNION ALL
  SELECT 2, i.id, n.lecture_id, i.start_ms, i.heading, i.body, h.score FROM hit h JOIN note_item i ON h.r%4=2 AND i.id=h.r/4 JOIN note n ON n.id=i.note_id
  UNION ALL
  SELECT 3, c.id, c.lecture_id, c.start_ms,
         (SELECT title FROM topic WHERE lecture_id=c.lecture_id AND start_ms<=c.start_ms ORDER BY start_ms DESC LIMIT 1), x.text, h.score
  FROM hit h JOIN chunk c ON h.r%4=3 AND c.id=h.r/4 JOIN transcript x ON x.chunk_id=c.id)
SELECT card.kind, card.id, card.lecture_id, card.start_ms, coalesce(card.head,''), coalesce(card.body,''), card.score,
       coalesce(s.name,''), substr(l.started_at,1,10)
FROM card JOIN lecture l ON l.id=card.lecture_id LEFT JOIN subject s ON s.id=l.subject_id
WHERE (:s IS NULL OR s.name=:s) AND (:l IS NULL OR l.id=:l) ORDER BY card.score"""


def search(db, queries, subject=None, lecture=None, limit=8, kinds=(TOPIC, ITEM, CHUNK)):
    """Крок 2. queries: одне запитання або кілька формулювань; збіги в кількох списках піднімаються вище (RRF)."""
    if isinstance(queries, str):
        queries = [queries]
    score, card = {}, {}
    for q in queries:
        w = list(dict.fromkeys(words(q)))
        if not w:
            continue
        expr = " OR ".join(f'"{x}"' for x in w)
        pool = 60 if subject is None and lecture is None else 400
        rows = [r for r in db.execute(_CARD, {"q": expr, "pool": pool, "s": subject, "l": lecture}) if r[0] in kinds]
        for place, r in enumerate(rows):
            key = r[:2]
            card[key] = r
            score[key] = score.get(key, 0) + 1 / (60 + place)
    return [card[k] for k in sorted(score, key=score.get, reverse=True)[:limit]]


def cards_text(rows, width=110):
    """Картки для моделі: номер, предмет, дата, час, тема і початок тексту."""
    name = {TOPIC: "тема", ITEM: "конспект", CHUNK: "шматок"}
    out = []
    for kind, i, lec, ms, head, body, _, subj, day in rows:
        body = body if len(body) <= width else body[:width].rsplit(" ", 1)[0] + "…"
        out.append(f"[{name[kind]} {i}] {subj}, {day}, пара {lec}, {_clock(ms)} | {head} | {body}")
    return "\n".join(out)


def open_chunks(db, lecture, start_ms, around=1):
    """Крок 3. Дослівний текст: шматок, у який влучає start_ms, і around сусідніх з кожного боку."""
    before = db.execute("""SELECT c.start_ms, t.text FROM chunk c JOIN transcript t ON t.chunk_id=c.id
        WHERE c.lecture_id=? AND c.start_ms<=? ORDER BY c.start_ms DESC LIMIT ?""", (lecture, start_ms, around + 1)).fetchall()
    after = db.execute("""SELECT c.start_ms, t.text FROM chunk c JOIN transcript t ON t.chunk_id=c.id
        WHERE c.lecture_id=? AND c.start_ms>? ORDER BY c.start_ms LIMIT ?""", (lecture, start_ms, around)).fetchall()
    return before[::-1] + after


def context(db, queries, subject=None, max_chars=4000, **kw):
    """Усе за один раз: картки тем і конспекту, далі дослівні шматки, поки вистачає місця."""
    rows = search(db, queries, subject, limit=12, **kw)
    brief = [r for r in rows if r[0] != CHUNK][:4]
    out = [cards_text(brief, 300)] if brief else []
    used, seen = sum(map(len, out)), set()
    for kind, i, lec, ms, head, body, _, subj, day in rows:
        if ms is None:
            continue
        for at, text in open_chunks(db, lec, ms, 0):
            part = f"\n[{subj}, {day}, {_clock(at)}] {head}\n{text}"
            if (lec, at) in seen or used + len(part) > max_chars:
                continue
            seen.add((lec, at))
            out.append(part)
            used += len(part)
    return "\n".join(out)
