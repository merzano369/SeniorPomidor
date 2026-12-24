# -*- coding: utf-8 -*-
"""Конспект пари: розшифровка -> назва, зміст, теми й пункти розділів у пам'яті лекцій. Вікна й черги тут немає - вони в ui/ui_note.py.

  make            уся робота, кілька хвилин; викликати у своєму потоці
  Talk            одна розмова з моделлю: свій процес Claude Code або звичайні повідомлення через ключ
  Parser          відповідь моделі (вона приходить шматками) -> блоки; формат описано в prompts.NOTE_PROMPT
  Said            розшифровка по словах: знаходить цитату, якою модель підтверджує пункт
  place_topics    час тем -> початки шматків запису
  pick_fixes      виправлення розшифровки, які запропонувала модель, -> лише ті, яким можна вірити

Розділи конспекту - лише рядки таблиці section: їхніх назв у цьому коді немає."""

import os
import queue
import re
import threading
import time
import urllib.error
import urllib.request
from collections import Counter

from ..config import S, WORKDIR, write_text
from ..db import memory
from ..phrase import Phrase, phrase
from . import antigravity, providers
from .claude import ClaudeSession, api_ask, explain_error, is_limit_error, is_login_error, is_net_error
from .prompts import note_continue, note_prompt, note_request, note_sections_request

MAX_TOKENS = 16_000             # найдовша відповідь через ключ: S.max_tokens розраховано на чат
SILENCE = 180                   # модель мовчить довше - це помилка, с
TOPICS_PART = 0.6               # яку частину поступу займають теми, решту порівну ділять розділи
QUOTE_MATCH = 0.7               # цитату знайдено, якщо на своїх місцях така частина її слів
QUOTE_WORDS = 5                 # коротша нічого не доводить: такі слова знайдуться в будь-якій парі
FIX_WORDS = 3                   # на скільки слів виправлення може бути довшим за почуте
FIX_SHARE = 0.15                # виправлено більшу частину слів пари - модель переписує, а не виправляє
HOLE = "[…]"

TOPICS = phrase("Темы")         # що пишеться зараз, поки не дійшло до розділів

_WORD = re.compile(r"[^\W_]+")
_APOS = re.compile(r"(?<=\w)['’ʼ`](?=\w)")
_TIME = re.compile(r"(?:(\d+):)?(\d+):(\d\d)")
_FORMULA = re.compile(r"\$[^$\n]+\$|\\[(\[]")


class NoteError(Exception):
    """Конспект не вийшов; текст - готове пояснення для людини. offline - немає зв'язку, варто спробувати ще раз."""

    def __init__(self, text, offline=False):
        super().__init__(text)
        self.offline = offline


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------- розмова з моделлю

class Talk:
    """Кілька запитів підряд в одній розмові. cli - шлях до Claude Code, client - ключ Anthropic, provider - інший сервіс,
    agy - шлях до Antigravity (як в App)."""

    def __init__(self, cli=None, client=None, provider=None, agy=None):
        self.client, self.provider, self.system = client, provider, note_prompt()
        self.q, self.lock = queue.Queue(), threading.Lock()
        self.closed, self.rid = threading.Event(), 0
        self.history, self.session = [], None
        self.tokens = [0, 0]
        if cli:
            self.model = S.notes_model or S.cli_model
            path = os.path.join(WORKDIR, "note_prompt.txt")
            write_text(path, self.system)
            self.session = ClaudeSession(self.q, cli, path, self.model, S.cli_effort, float("inf"))
        elif agy:
            self.model = S.agy_model
            self.session = antigravity.AgySession(self.q, agy, "note", self.system, self.model, S.agy_effort, float("inf"))
        else:
            self.model = provider["model"] if provider else S.api_model
        self.host = provider["base_url"] if provider else "https://antigravity.google" if agy else "https://api.anthropic.com"
        self.agy = agy

    def ask(self, text, on_text):
        """Надіслати запит і дочекатися всієї відповіді; on_text(шматок) - поки вона пишеться."""
        with self.lock:
            if self.closed.is_set():
                raise Cancelled
            self.rid += 1
            if self.session:
                self.session.send(self.rid, [{"type": "text", "text": text}])
            else:
                self.history.append({"role": "user", "content": [{"type": "text", "text": text}]})
                self._ask_by_key()
        parts, heard = [], time.monotonic()
        while True:
            try:
                kind, rid, *value = self.q.get(timeout=0.5)
            except queue.Empty:
                if time.monotonic() - max(heard, self.session.heard if self.session else 0) > SILENCE:
                    raise NoteError(phrase("ИИ не отвечает уже 3 минуты")) from None
                continue
            if self.closed.is_set():
                raise Cancelled
            if rid != self.rid:
                continue
            heard = time.monotonic()
            if kind == "delta":
                parts.append(value[0])
                on_text(value[0])
            elif kind == "done":
                answer = "".join(parts)
                self.history.append({"role": "assistant", "content": answer or "-"})
                if self.session:
                    self.tokens = [a + b for a, b in zip(self.tokens, self.session.tokens)]
                return answer
            else:
                raise self._why(value[0] if value else "")

    def _ask_by_key(self):
        rest = self.system, list(self.history), self.closed, MAX_TOKENS
        if self.provider:
            job = providers.provider_ask, (self.q, self.provider, self.rid, self.model, *rest)
        else:
            job = api_ask, (self.q, self.client, self.rid, *rest)
        threading.Thread(target=job[0], args=job[1], daemon=True, name="note-ask").start()

    def _why(self, error):
        """Помилка моделі -> NoteError. Незнайомий текст показуємо, але коротко; у журнал він не йде (там могли б бути ключ чи лекція)."""
        text = str(error)
        if self.agy and text:
            return NoteError(error, antigravity.is_offline(error))
        if self.provider:
            why = providers.explain(text)
        elif is_login_error(text):              # довгі поради explain_error розраховано на вікно чату, а тут - рядок у списку
            why = phrase("Вход в Claude устарел. Войди заново: настройки → «Модели ИИ»")
        else:
            why = phrase("Закончился лимит Claude, попробуй позже") if is_limit_error(text) else explain_error(text)
        if not why:
            print("[конспект] незнайома помилка моделі, знаків:", len(text))
            why = error if isinstance(error, Phrase) else phrase("ИИ ответил ошибкой: {err}", err=text[:150]) if text else \
                phrase("ИИ не ответил")
        return NoteError(why if isinstance(why, Phrase) else phrase(why), is_net_error(text))

    def restart(self):
        """Почати розмову спочатку: зв'язок обірвався посередині."""
        with self.lock:
            self.history.clear()
            if self.session:
                self.session.stop()             # наступний запит запустить його знову

    def close(self):
        """Зупинити відповідь і закрити процес. З будь-якого потоку, можна двічі."""
        self.closed.set()
        with self.lock:
            if self.session:
                self.session.stop()
        self.q.put(("interrupted", self.rid))


def online(host):
    """Чи є зв'язок із сервісом моделі. Відмова сервера - теж зв'язок."""
    try:
        urllib.request.urlopen(host, timeout=10).close()
    except urllib.error.HTTPError:
        pass
    except (OSError, ValueError):
        return False
    return True


# ---------------------------------------------------------------- відповідь моделі

class Parser:
    """Блоки відповіді: {"kind": title/summary/topic/fix/item, "arg": решта рядка @@, "lines", "quote"}. Останній блок може бути недописаний,
    поки не прийшов @@ end (ended). Незнайомі блоки, текст поза блоками й огорожі ``` пропускаються."""
    KINDS = ("title", "summary", "topic", "fix", "item")

    def __init__(self):
        self.blocks, self.ended, self._tail, self._now = [], False, "", None

    def feed(self, text):
        *lines, self._tail = (self._tail + text).split("\n")
        for line in lines:
            self._line(line.strip())

    def close(self):
        self._line(self._tail.strip())
        self._tail = ""
        return self

    def _line(self, line):
        if self.ended or line.startswith("```"):
            return
        found = re.match(r"@@\s*(\w+)\s*(.*)", line)
        kind = found[1].lower() if found else ""
        quote = re.match(r"@quote\b:?\s*(.*)", line, re.I)
        if quote or kind == "quote":
            if self._now:
                self._now["quote"] = quote[1] if quote else found[2]
        elif kind == "end":
            self.ended = True
        elif line.startswith("@@"):
            self._now = {"kind": kind, "arg": found[2], "lines": [], "quote": ""} if kind in self.KINDS else None
            if self._now:
                self.blocks.append(self._now)
        elif self._now:
            self._now["lines"].append(line)


def split_block(block):
    """Блок -> (перший рядок без оформлення, решта)."""
    lines = "\n".join(block["lines"]).strip().split("\n")
    head = re.sub(r"^(#+|[-•*])\s+", "", lines[0].strip())
    whole = re.fullmatch(r"(\*\*|__)(.+)\1", head)
    return (whole[2] if whole else head).strip(), re.sub(r"\n{3,}", "\n\n", "\n".join(lines[1:])).strip()


def fix_lines(block):
    """Рядки блоку fix: як почуто, як правильно."""
    return tuple(" ".join(x.split()) for x in block["lines"] if x.strip())


def _key(block):
    if block["kind"] == "fix":
        return "fix", parse_time(block["arg"]), fix_lines(block)
    name = split_block(block)[0].casefold() if block["kind"] in ("topic", "item") else ""
    return block["kind"], block["arg"].casefold() if block["kind"] == "item" else "", name


def ask(talk, request, watch, spare=""):
    """Запит -> повні блоки відповіді. Обірвалася без @@ end - одне прохання продовжити. watch(блоки) - поки відповідь пишеться.
    spare - вид блоків, які йдуть останніми й можуть загубитися: відповідь дійшла до них - обрив уже не помилка."""
    whole, seen, enough = [], set(), False
    for _ in range(2):
        p = Parser()

        def on_text(text):
            p.feed(text)
            watch(p.blocks)
        try:
            talk.ask(request, on_text)
        except NoteError:
            if enough:
                return whole
            raise
        p.close()
        enough = enough or (bool(p.blocks) and p.blocks[-1]["kind"] == spare)
        # недописаний блок модель напише ще раз; цілий, який вона повторила, зайвий
        whole += [b for b in (p.blocks if p.ended else p.blocks[:-1]) if _key(b) not in seen]
        if p.ended:
            return whole
        seen = {_key(b) for b in whole}
        request = note_continue(f"@@ {whole[-1]['kind']} {whole[-1]['arg']}".strip() + "\n" + split_block(whole[-1])[0] if whole else "")
    if enough:
        return whole
    raise NoteError(phrase("Ответ ИИ оборвался"))


# ---------------------------------------------------------------- розшифровка: час і цитати

def stamp(ms):
    """Час для моделі: завжди хвилини й секунди, і після години теж."""
    return f"{ms // 60_000:02d}:{ms // 1000 % 60:02d}"


def parse_time(text):
    """«12:45», «1:02:05» -> мс; часу немає - None."""
    t = _TIME.search(text)
    return (int(t[1] or 0) * 3600 + int(t[2]) * 60 + int(t[3])) * 1000 if t else None


def words(text):
    return _WORD.findall(_APOS.sub("", text.casefold()))


class Said:
    """Слова всієї пари за порядком."""

    def __init__(self, chunks):
        self.words = [(w, c["start_ms"]) for c in chunks for w in words(c["text"] or "")]
        self.places = {}
        for i, (w, _) in enumerate(self.words):
            self.places.setdefault(w, []).append(i)

    def find(self, quote):
        """Початок шматка, у якому прозвучала цитата; не прозвучала - None. Слово може стояти на одне місце далі або ближче: сусіднє
        модель чи розпізнавання пропустили."""
        said = words(quote)
        if len(said) < QUOTE_WORDS:
            return None
        votes, exact, first = Counter(), Counter(), {}      # ключ - місце, де цитата починалася б
        for i, w in enumerate(said):
            fits = {}
            for shift in (0, -1, 1):
                for at in self.places.get(w, ()):
                    fits.setdefault(at - i + shift, (at, not shift))
            for start, (at, same) in fits.items():
                votes[start] += 1
                exact[start] += same
                first.setdefault(start, at)
        best = max(votes, key=lambda s: (votes[s], exact[s], -s), default=None)
        if best is None or votes[best] < QUOTE_MATCH * len(said):
            return None
        return self.words[first[best]][1]


def place_topics(topics, chunks):
    """[(час від моделі або None, назва, текст)] -> теми для бази. Тема починається там, де шматок, у який влучає її час; час поза парою
    - перший або останній шматок. Дві теми не можуть починатися однаково, тому друга - на 1 мс пізніше."""
    out, last = [], 0
    for at, title, text in topics:
        last = at if at is not None else last
        starts = [c["start_ms"] for c in chunks if c["start_ms"] <= last]
        out.append({"start_ms": max(starts, default=chunks[0]["start_ms"]), "title": title, "summary": text})
    out.sort(key=lambda t: t["start_ms"])
    for before, t in zip(out, out[1:]):
        t["start_ms"] = max(t["start_ms"], before["start_ms"] + 1)
    return out


def pick_fixes(blocks, chunks):
    """Блоки fix -> [(номер шматка, як почуто, як правильно)]. Моделі не віримо: фраза має бути в шматку, у який влучає час, або в сусідньому;
    числа лишаються на місці й у тому самому порядку. Забагато виправлень - не беремо жодного."""
    found, touched = [], 0
    for b in blocks:
        at, lines = parse_time(b["arg"]), fix_lines(b)
        if b["kind"] != "fix" or at is None or len(lines) != 2 or lines[0] == lines[1]:
            continue
        (old, new), was, now = lines, *map(words, lines)
        rest = iter(re.findall(r"\d+", new))
        if not was or not now or len(now) > len(was) + FIX_WORDS or not all(n in rest for n in re.findall(r"\d+", old)):
            continue
        here = max((i for i, c in enumerate(chunks) if c["start_ms"] <= at), default=0)
        for i in (here, here - 1, here + 1):
            places = memory.fix_places(chunks[i]["text"] or "", old, new) if 0 <= i < len(chunks) else ()
            if places:
                found.append((chunks[i]["id"], old, new))
                touched += len(places) * len(was)
                break
    return found if touched <= FIX_SHARE * spoken_words(chunks) else []


# ---------------------------------------------------------------- конспект

def sections():
    """Увімкнені розділи за порядком."""
    return [s for s in memory.sections() if s["name"] not in S.notes_sections_off]


def spoken_words(chunks):
    return sum(len(words(c["text"] or "")) for c in chunks)


def _marks(lecture_id):
    return [(stamp(m["from_ms"]) + (f"–{stamp(m['to_ms'])}" if m["kind"] == "lost" else ""), m["kind"], m["text"])
            for m in memory.marks(lecture_id)]


def _topics(blocks, chunks):
    found = []
    for b in blocks:
        if b["kind"] == "topic":
            inline = _TIME.sub("", b["arg"], count=1).strip(" []()-–—:.")       # назва, написана в одному рядку з часом
            title, text = split_block({"lines": [inline, *b["lines"]]} if inline else b)
            if title:
                found.append((parse_time(b["arg"]), title, text))
    return place_topics(found, chunks)


def _items(blocks, names, said):
    known, out = {n.casefold(): n for n in names}, []
    for b in blocks:
        name = known.get(b["arg"].strip(" :«»\"").casefold())
        if b["kind"] != "item" or not name:
            continue
        heading, body = split_block(b)
        if heading:
            at = said.find(b["quote"])
            out.append({"section": name, "heading": heading, "body": body or None, "start_ms": at,
                        "needs_check": at is None or bool(_FORMULA.search(heading))})     # формулу розпізнано на слух
    return out


def make(lecture_id, talk, report):
    """Зробити конспект пари, виправити погано розчуті терміни в її розшифровці й записати все в базу -> номер конспекту.
    report(частина 0…1, що пишеться зараз) - поступ. Не вийшло - NoteError, зупинили - Cancelled; у базі тоді нічого не змінилося."""
    lecture, chunks = memory.lecture(lecture_id), memory.transcript(lecture_id)
    if not lecture:
        raise Cancelled
    if not spoken_words(chunks):
        raise NoteError(phrase("В записи не нашлось речи"))
    wanted, length = sections(), max(1, lecture["duration_ms"])
    names = [s["name"] for s in wanted]
    report(0.0, TOPICS)

    def topics_seen(blocks):
        at = max((parse_time(b["arg"]) or 0 for b in blocks if b["kind"] == "topic"), default=0)
        report(TOPICS_PART * min(1.0, at / length), TOPICS)

    def items_seen(blocks):
        now = max((names.index(b["arg"]) for b in blocks if b["arg"] in names), default=0)
        report(TOPICS_PART + (1 - TOPICS_PART) * now / len(names), names[now])

    text = "\n".join(f"[{stamp(c['start_ms'])}] {HOLE if c['text'] is None else ' '.join(c['text'].split())}"
                     for c in chunks if c["text"] is None or c["text"].strip())
    blocks = ask(talk, note_request(lecture["subject"], text, _marks(lecture_id)), topics_seen, spare="fix")
    title, summary = (next((" ".join(" ".join(split_block(b)).split()) for b in blocks if b["kind"] == k), "") for k in ("title", "summary"))
    topics = _topics(blocks, chunks)
    if not title or not topics:
        raise NoteError(phrase("ИИ ответил не по форме"))
    offered, fixes, items = sum(b["kind"] == "fix" for b in blocks), pick_fixes(blocks, chunks), []
    if wanted:
        report(TOPICS_PART, names[0])
        items = _items(ask(talk, note_sections_request(wanted), items_seen), names, Said(chunks))
    if talk.closed.is_set():
        raise Cancelled
    note_id, fixed = memory.save_whole_note(lecture_id, talk.model, title, summary, topics, items, fixes)
    print(f"[конспект] виправлення розшифровки: запропоновано {offered}, прийнято {fixed}, відкинуто {offered - fixed}")
    return note_id
