# -*- coding: utf-8 -*-
"""Пошук по пам'яті лекцій. Три кроки, від дешевого до дорогого:
catalog() - перелік пар, search() - короткі картки, open_chunks() - дослівний текст.
Картка підходить, якщо в ній є досить змісту питання (ENOUGH): одного випадкового збігу мало.
context() робить усе за один раз: для моделей, які не вміють викликати інструменти."""

import collections
import json
import math
import re
import sqlite3

TOPIC, ITEM, CHUNK = 1, 2, 3                 # rowid в індексі = id * 4 + вид
ENOUGH = 0.4                                 # поріг: яку частину змісту питання має покривати уривок, щоб підійти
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

# Слова, які бувають у питаннях, але нічого не шукають. Окремо від _STOP: за _STOP зібрано індекси в базах користувачів.
_ASK = """поясни пояснити поясніть пояснював пояснювала пояснення розкажи розказати розкажіть розповісти розповів розповідав розповідала
казав казала казали каже сказав сказала сказали сказати говорив говорила говорили говорить говорити згадував згадувала
викладач викладача викладачка викладачки вчитель лектор пара пари пару парі пар парах лекція лекції лекцію лекціях заняття занятті
минулий минула минулого минулій минулу минулих останній остання останньої останню останніх попередній попередня попередній попередню
вчора сьогодні позавчора
простіше просто простими коротше коротко докладніше докладно детальніше детально інакше словами слова раз ще знову будь ласка треба
приклад приклади прикладі прикладу прикладом наведи навести напиши написати зроби зробити дай покажи показати скажи назви перелічи
нагадай нагадати допоможи порівняй опиши означає означають значить називається навіщо чому скільки куди звідки хто кого кому різниця різницю
відрізняється відрізняються між мені мене мій моя мої моїх було була були саме взагалі знаєш хочу можеш можна
объясни объяснить объясните объяснял объясняла объяснение расскажи рассказать расскажите рассказывал рассказывала рассказал
говорил говорила говорили говорит сказал сказала сказали сказать упоминал упоминала преподаватель преподавателя преподавательница
учитель лекция лекции лекцию лекциях занятие занятии паре пару пары прошлый прошлая прошлой прошлую прошлом прошлых последний последняя
последней последнюю последних предыдущая предыдущей вчера сегодня проще просто простыми короче кратко подробнее подробно иначе ещё еще
пожалуйста нужно пример примеры примере приведи привести напиши написать сделай сделать покажи показать скажи назови перечисли напомни
напомнить помоги сравни опиши означает означают значит называется зачем почему сколько кто кого кому где когда который которая которые какой какая
какие какую разница разницу отличается отличаются между мне меня мой моя мои моих было была были вообще знаешь хочу можешь можно
чем чего этот эта это эти этого этой про нам нас все всё
ними ним них ньому нього неї нею цього цьому цим цією цих цю той того тому тих такого ними нему него ней этом этому этим этих тот того том тех такое
explain tell say said says talk talked mention mentioned lecturer teacher professor lecture lectures class classes last previous yesterday today
simpler simply simple shorter briefly detail details detailed more again please example examples give show write make do does did what how why
when where which who mean means called difference between about me my we you he she it was were can could want need compare describe""".split()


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


_ASK_STEMS = {stem(w) for w in _ASK}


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
    """Час від початку запису - такий самий, як в екрані розшифровки."""
    s = ms // 1000
    return (f"{s // 3600}:" if s >= 3600 else "") + f"{s // 60 % 60:02d}:{s % 60:02d}"


def _label(subject, day, ms=None):
    """Мітка уривка: предмет, дата, час від початку запису. Модель копує її у відповідь, тому слів програми тут немає."""
    return ", ".join(x for x in (subject, day, "" if ms is None else _clock(ms)) if x)


def catalog(db, subject=None, limit=30):
    """Крок 1. Перелік пар: предмет, дата, тема, про що була."""
    return db.execute(
        """SELECT l.id, coalesce(s.name,''), substr(l.started_at,1,10), coalesce(l.title,''), coalesce(l.summary,'')
           FROM lecture l LEFT JOIN subject s ON s.id=l.subject_id
           WHERE l.status='finished' AND (:s IS NULL OR s.name=:s) ORDER BY l.started_at DESC, l.id DESC LIMIT :n""",
        {"s": subject, "n": limit}).fetchall()


def recent(db, limit=10, detailed=3):
    """Останні закінчені пари, нові спершу: [{"label", "title", "summary", "topics"}]; назви тем - лише в перших detailed."""
    return [{"label": _label(subject, day), "title": title, "summary": summary,
             "topics": [t for t, in db.execute("SELECT title FROM topic WHERE lecture_id=? ORDER BY start_ms", (i,))] if n < detailed else []}
            for n, (i, subject, day, title, summary) in enumerate(catalog(db, limit=limit))]


_CARD = """
WITH hit AS (SELECT value AS r FROM json_each(:rows)),
card AS (
  SELECT 1 kind, t.id, t.lecture_id, t.start_ms, t.title head, t.summary body FROM hit h JOIN topic t ON h.r%4=1 AND t.id=h.r/4
  UNION ALL
  SELECT 2, i.id, n.lecture_id, i.start_ms, i.heading, i.body FROM hit h JOIN note_item i ON h.r%4=2 AND i.id=h.r/4 JOIN note n ON n.id=i.note_id
  UNION ALL
  SELECT 3, c.id, c.lecture_id, c.start_ms,
         (SELECT title FROM topic WHERE lecture_id=c.lecture_id AND start_ms<=c.start_ms ORDER BY start_ms DESC LIMIT 1), x.text
  FROM hit h JOIN chunk c ON h.r%4=3 AND c.id=h.r/4 JOIN transcript x ON x.chunk_id=c.id)
SELECT card.kind, card.id, card.lecture_id, card.start_ms, coalesce(card.head,''), coalesce(card.body,''),
       coalesce(s.name,''), substr(l.started_at,1,10)
FROM card JOIN lecture l ON l.id=card.lecture_id LEFT JOIN subject s ON s.id=l.subject_id
WHERE (:s IS NULL OR s.name=:s) AND (:l IS NULL OR l.id=:l)"""


def query_words(question):
    """Слова, за якими є сенс шукати. Порожньо - питання нічого не називає («поясни простіше»)."""
    return [w for w in dict.fromkeys(words(question)) if w not in _ASK_STEMS]


def weigh(db, index, terms, only=None):
    """Спільне для пар і документів: {слово: (вага, рядки індексу index, де воно є)}. Що рідше слово, то більше воно важить; слово, якого
    немає зовсім, - найбільше. only - множина рядків, у яких шукаємо й за якими рахуємо вагу; None - весь індекс."""
    total = db.execute(f"SELECT count(*) FROM {index}_docsize").fetchone()[0] if only is None else len(only)
    out = {}
    for w in terms:
        rows = [r for r, in db.execute(f"SELECT rowid FROM {index} WHERE {index} MATCH ?", (f'"{w}"',)) if only is None or r in only]
        out[w] = math.log(1 + (total - len(rows) + .5) / (len(rows) + .5)), rows
    return out


def coverage(weights):
    """Що повернув weigh -> ({рядок: вага слів, які в ньому є}, вага всіх слів). Покриття рядка - перше, поділене на друге."""
    sums, whole = {}, 0.0
    for weight, rows in weights.values():
        whole += weight
        for r in rows:
            sums[r] = sums.get(r, 0.0) + weight
    return sums, whole


def _covered(db, question):
    """-> (рядки індексу, які підходять, найкращі спершу; покриття найкращого з усіх). Покриття - яку частину змісту питання
    (за вагою слів) уривок справді має. Слово, якого в парах немає зовсім, важить найбільше: воно й каже, що питають не про пари."""
    terms = query_words(question)
    if not terms:
        return [], 0.0
    sums, whole = coverage(weigh(db, "search", terms))
    best = max(sums.values(), default=0.0)
    if best < ENOUGH * whole:
        return [], best / whole
    near = dict(db.execute("SELECT rowid, bm25(search, 2.0, 1.0) FROM search WHERE search MATCH ?", (" OR ".join(f'"{w}"' for w in terms),)))
    fit = [(-x, near[r], r) for r, x in sums.items() if x >= ENOUGH * whole]        # однакове покриття - порядок bm25
    return [r for _, _, r in sorted(fit)], best / whole


def _search(db, queries, subject, lecture, limit, kinds):
    """-> (картки, покриття найкращої з усіх, навіть якщо вона не підійшла)"""
    score, card, best = {}, {}, 0.0
    pool = max(60, limit) if subject is None and lecture is None else 400
    for q in [queries] if isinstance(queries, str) else queries:
        fit, top = _covered(db, q)
        best = max(best, top)
        place = {r: n for n, r in enumerate(fit[:pool])}
        for row in db.execute(_CARD, {"rows": json.dumps(list(place)), "s": subject, "l": lecture}) if place else ():
            if row[0] in kinds:
                key = row[1] * 4 + row[0]
                card[key] = row
                score[key] = score.get(key, 0) + 1 / (60 + place[key])
    return [card[k] for k in sorted(score, key=score.get, reverse=True)[:limit]], best


def search(db, queries, subject=None, lecture=None, limit=8, kinds=(TOPIC, ITEM, CHUNK)):
    """Крок 2. queries: одне запитання або кілька формулювань; збіги в кількох списках піднімаються вище (RRF).
    Картка: (вид, номер, пара, start_ms, заголовок, текст, предмет, дата)."""
    return _search(db, queries, subject, lecture, limit, kinds)[0]


def open_chunks(db, lecture, start_ms, around=1):
    """Крок 3. Дослівний текст: шматок, у який влучає start_ms, і around сусідніх з кожного боку."""
    before = db.execute("""SELECT c.start_ms, t.text FROM chunk c JOIN transcript t ON t.chunk_id=c.id
        WHERE c.lecture_id=? AND c.start_ms<=? ORDER BY c.start_ms DESC LIMIT ?""", (lecture, start_ms, around + 1)).fetchall()
    after = db.execute("""SELECT c.start_ms, t.text FROM chunk c JOIN transcript t ON t.chunk_id=c.id
        WHERE c.lecture_id=? AND c.start_ms>? ORDER BY c.start_ms LIMIT ?""", (lecture, start_ms, around)).fetchall()
    return before[::-1] + after


def _cut(text, width):
    return text if len(text) <= width else text[:width].rsplit(" ", 1)[0] + "…"


Found = collections.namedtuple("Found", "text best count")      # уривки одним текстом, покриття найкращої картки, скільки уривків


class Excerpts:
    """Уривки одним текстом, не довшим за max_chars; кожен починається з мітки."""

    def __init__(self, max_chars):
        self.left, self.parts = max_chars, []

    def add(self, label, text):
        """-> чи вистачило місця"""
        part = f"[{label}] {text}"
        fits = len(part) + 2 <= self.left               # і порожній рядок між уривками
        if fits:
            self.parts.append(part)
            self.left -= len(part) + 2
        return fits

    def found(self, best):
        return Found("\n\n".join(self.parts), best, len(self.parts))


def context(db, queries, subject=None, lecture=None, max_chars=4000, kinds=(TOPIC, ITEM, CHUNK)):
    """Усе за один раз: картки тем і конспекту, далі дослівні шматки, поки вистачає місця. Кожен уривок починається з мітки."""
    rows, best = _search(db, queries, subject, lecture, 12, kinds)
    out, seen = Excerpts(max_chars), set()
    for kind, i, lec, ms, head, body, subj, day in [r for r in rows if r[0] != CHUNK][:4]:
        out.add(_label(subj, day, ms), f"{head}: {_cut(body, 300)}" if body else head)
    for kind, i, lec, ms, head, body, subj, day in rows:
        for at, text in open_chunks(db, lec, ms, 0) if ms is not None else ():
            if (lec, at) not in seen and out.add(_label(subj, day, at), text):
                seen.add((lec, at))
    return out.found(best)
