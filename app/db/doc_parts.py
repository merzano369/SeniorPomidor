# -*- coding: utf-8 -*-
"""Поділ документа на частини для пошуку. Без моделі й без бази: блоки -> заголовки й частини за порядком.

Блок: {"kind": "heading" | "text" | "table" | "formula", "level": 0..9, "text": str, "page": int | None}.
Текст не змінюється: частини, склеєні за порядком, - це текст блоків, після кожного з яких стоїть новий рядок (joined).
Зайве в них одне: перший рядок довгої таблиці, повторений на початку кожного її шматка."""

import collections
import re

TARGET, MAX = 800, 1200                      # бажаний і найбільший розмір частини, знаків
SMALL = 200                                  # такий короткий залишок розділу приєднується до попередньої частини
CAPTION = 300                                # довший абзац - уже не підпис таблиці
PATH = " › "                                 # між заголовками в шляху розділу

Heading = collections.namedtuple("Heading", "level text page")
Part = collections.namedtuple("Part", "section text page")

_CAPTION = re.compile(r"\s*(?:таблиц[яіюа]|табл\.|table)\s*(?:№\s*)?(?:\w{1,2}\.\s?)?\d", re.I)
_BREAK = re.compile(r"\n+|[.!?…]+[»”\")\]]*\s+")
_LINE = re.compile(r"[^\n]*\n|[^\n]+")


class _Atom:
    """Те, що не варто ділити: абзац, речення, формула з реченням перед нею, шматок таблиці."""

    def __init__(self, kind, text, page, alone=False):
        self.kind, self.text, self.page = kind, text, page
        self.alone = alone                   # продовження таблиці: до попередньої частини не приєднується


def joined(blocks):
    """Увесь текст документа. За ним рахується й відбиток."""
    return "".join(b["text"] + "\n" for b in blocks if b["text"].strip())


def nest(stack, level, item):
    """Поставити заголовок на його місце серед відкритих: stack - [(рівень, item)] від верхнього до найближчого."""
    while stack and stack[-1][0] >= level:
        stack.pop()
    stack.append((level, item))


def split(blocks):
    """-> [Heading | Part] за порядком документа. Частина ніколи не переходить через заголовок."""
    out, stack, section = [], [], []

    def close():
        out.extend(Part(PATH.join(t for _, t in stack), text, page) for text, page in _pack(_atoms(section)))
        section.clear()

    for b in blocks:
        if not b["text"].strip():
            continue
        if b["kind"] == "heading":
            close()
            out.append(Heading(b["level"], b["text"], b["page"]))
            nest(stack, b["level"], " ".join(b["text"].split()))
        else:
            section.append(b)
    close()
    return out


def _sentences(text):
    """Речення разом із пробілами після них. Крапка в «рис. 2», «т. д.», «О. Іваненко» речення не закінчує."""
    out, start = [], 0
    for m in _BREAK.finditer(text):
        after, word = text[m.end():m.end() + 1], re.search(r"\w*$", text[max(start, m.start() - 20):m.start()]).group()
        if m.group()[0] == "\n" or not (after.islower() or after.isdigit() or m.group()[0] == "." and len(word) == 1 and word.isalpha()):
            out.append(text[start:m.end()])
            start = m.end()
    return out + [text[start:]] if text[start:] else out


def _pieces(text, size=MAX):
    """Довгий текст -> речення; речення, довше за size, - між словами, а коли й пробілів немає, то просто за розміром."""
    out = []
    for s in _sentences(text):
        while len(s) > size:
            cut = max(s.rfind(" ", 0, size), s.rfind("\n", 0, size)) + 1 or size
            out.append(s[:cut])
            s = s[cut:]
        out.append(s)
    return [s for s in out if s]


def _atoms(section):
    """Блоки одного розділу -> неподільні шматки, кожен не довший за MAX."""
    out, i = [], 0
    kind = lambda n: section[n]["kind"] if n < len(section) else ""
    caption = lambda n: kind(n) == "text" and len(section[n]["text"]) <= CAPTION and bool(_CAPTION.match(section[n]["text"]))
    while i < len(section):
        text, page = section[i]["text"] + "\n", section[i]["page"]
        if kind(i) == "table" or caption(i) and kind(i + 1) == "table":
            before, after = "", ""
            if kind(i) != "table":
                before, i = text, i + 1
            table = section[i]["text"] + "\n"
            if not before and caption(i + 1) and kind(i + 2) != "table":         # підпис під таблицею, а не над наступною
                after, i = section[i + 1]["text"] + "\n", i + 1
            out += [_Atom("table", t, page, alone=n > 0) for n, t in enumerate(_table(before, table, after))]
        elif kind(i) == "formula":
            _add_formula(out, text, page)
        elif len(text) <= MAX:
            out.append(_Atom("text", text, page))
        else:
            out += [_Atom("text", t, page) for t in _pieces(text)]
        i += 1
    return out


def _add_formula(atoms, text, page):
    """Формула йде разом із попереднім абзацом, а якщо він задовгий, - з його останнім реченням."""
    last = atoms[-1] if atoms and atoms[-1].kind != "table" else None
    if last and last.kind == "text" and len(last.text) + len(text) > MAX:
        sentences = _sentences(last.text)
        if len(sentences) > 1 and len(sentences[-1]) + len(text) <= MAX:
            last.text = "".join(sentences[:-1])
            last = _Atom("text", sentences[-1], last.page)
            atoms.append(last)
    if last and len(last.text) + len(text) <= MAX:
        last.kind, last.text = "formula", last.text + text
    else:
        atoms += [_Atom("formula", t, page) for t in ([text] if len(text) <= MAX else _pieces(text))]


def _table(before, text, after):
    """Таблиця з підписом -> шматки по цілих рядках; перший рядок (назви стовпців) - у кожному. Ділиться лише рядок, який сам
    довший за частину (текст у рамці з однієї клітинки): інакше він не вліз би в жоден запит."""
    if len(before) + len(text) + len(after) <= MAX:
        return [before + text + after]
    rows = _LINE.findall(text)
    head = rows[0] if len(rows[0]) <= MAX // 2 else ""      # такий довгий перший рядок - уже не назви стовпців
    room = MAX - len(head) - len(after)
    out, now, empty = [], before, not before
    for n, row in enumerate(rows):
        for piece in [row] if row is head or len(row) <= room else _pieces(row, room):
            if not empty and len(now) + len(piece) + len(after) > (TARGET if n > 1 else MAX):
                out.append(now)
                now = head if n else ""
            now += piece
            empty = head != "" and n == 0 and not before    # самі назви стовпців окремою частиною не стають
    return out + [now + after]


def _pack(atoms):
    """Сусідні шматки -> частини [(текст, сторінка)], якомога ближчі до TARGET."""
    parts = []
    for a in atoms:
        size = len(parts[-1][0]) if parts else 0
        both = size + len(a.text)
        if parts and not a.alone and both <= MAX and abs(both - TARGET) <= abs(size - TARGET):
            parts[-1][0] += a.text
        else:
            parts.append([a.text, a.page, a.alone])
    if len(parts) > 1 and not parts[-1][2] and len(parts[-1][0]) < SMALL and len(parts[-2][0]) + len(parts[-1][0]) <= MAX:
        parts[-2][0] += parts.pop()[0]
    return [(text, page) for text, page, _ in parts]
