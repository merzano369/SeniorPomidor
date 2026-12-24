# -*- coding: utf-8 -*-
"""Документ → список блоков по порядку: заголовки, текст, таблицы, формулы.

Блок: {"kind": "heading" | "text" | "table" | "formula",
       "level": 1..9 — у заголовка, у остальных 0,
       "text": заголовок — вместе с номером; таблица — строки через перевод строки, клетки через " | "; формула — LaTeX без $,
       "page": страница PDF, слайд PowerPoint, у остальных None}

read_blocks — для больших документов, blocks_text — тот же документ сплошным текстом (обычные материалы).
Word — reading_word.py, формулы и XML Office — ooxml.py."""

import math
import os
import posixpath
import re
import traceback
import zipfile
from collections import Counter
from xml.etree.ElementTree import ParseError

from .ooxml import A, M, P, R, child, kids, latex, load, main_part, rels
from .phrase import phrase
from .reading_word import lone_formula, read_word
from .textfmt import plural

TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".xml", ".html", ".htm", ".tex", ".log", ".ini",
            ".py", ".js", ".ts", ".java", ".c", ".h", ".cpp", ".hpp", ".cs", ".go", ".rs", ".kt", ".swift", ".php",
            ".rb", ".sql", ".sh", ".bat", ".ps1", ".yaml", ".yml", ".srt", ".vtt"}
MARKDOWN_EXT = {".md", ".markdown"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
OLD_OFFICE = {".doc": ".docx", ".ppt": ".pptx", ".xls": ".pdf", ".xlsx": ".pdf", ".odt": ".docx", ".rtf": ".docx"}


def _block(kind, text, level=0, page=None, **about):
    return {"kind": kind, "level": level, "text": text, "page": page, **about}


def _clean(blocks):
    """Только то, что обещано снаружи: служебные пометки (жирный, код…) — для поиска заголовков."""
    return [{k: b[k] for k in ("kind", "level", "text", "page")} for b in blocks if b["text"].strip()]


# ---------------------------------------------------------------- заголовки в документе, где их никто не разметил

_CAP = re.compile("[A-ZА-ЯЁІЇЄҐ]").pattern
_INTRO = re.compile(r"вступ|реферат|анотація|зміст|введение|аннотация|содержание|introduction|abstract|(table of )?contents", re.I)
_NAME = re.compile(r"(загальні )?висновки|висновок|заключение|выводы|conclusions?|references|bibliography|додатки|приложения|appendices|"
                   r"(перелік|список|перечень) (використан|використ|літератур|джерел|посилан|умовн|скорочен|использован|литератур|источник|сокращ|условн)[^.]*", re.I)
_CHAPTER_END = re.compile(r"(висновки|выводы) (до|з|по|к) .{1,40}", re.I)
_PART = re.compile(r"(розділ|раздел|глава|chapter|додаток|приложение|appendix)\s+(\d{1,2}|[IVX]{1,5}|%s)(?!\w)\.?\s*(.*)" % _CAP, re.I)
_NUMBER = re.compile(r"([1-9]\d?(?:\.\d{1,2}){0,4})\.?\s+(\S.*)")
_CAPTION = re.compile(r"(рис|рисунок|табл|таблиця|таблица|лістинг|листинг|схема|fig|figure|table|listing)\b\.?\s*\d", re.I)
_TOC_LINE = re.compile(r".*(\.{3,}|…|(\. ){3,}|\t)\s*\d{1,3}\s*")


def _looks(b, bold):
    """Похож ли абзац на заголовок → (почему, уровень) или None. Лучше пропустить заголовок, чем порезать текст."""
    t = b["text"].strip()
    letters = re.findall(r"[^\W\d_]", t)
    if len(t) > 120 or "\n" in t or len(letters) < 3 or t[-1] in ".,;:…" or _CAPTION.match(t) or _TOC_LINE.fullmatch(t):
        return None
    caps = t == t.upper() and len(letters) >= 5 and re.search(r"[^\W\d_]{4}", t) and (bold or re.search("[А-ЯІЇЄҐ]", t))
    if _INTRO.fullmatch(t):
        return "intro", 1
    if _NAME.fullmatch(t) and (caps or bold or len(t) < 60):
        return "name", 1
    if _CHAPTER_END.fullmatch(t):
        return "name", 2
    m = _PART.fullmatch(t)
    if m and (m[2] == m[2].upper()) and (not m[3] or m[3][0] in ":—–-(«\"" or re.match(_CAP, m[3])):
        return "part", 1
    m = _NUMBER.fullmatch(t)
    if m and re.match(r"[«\"]?" + _CAP, m[2]) and int(m[1].split(".")[0]) <= 30:
        deep = "." in m[1] and not b["numbered"] and re.match(r"[^\W\d_]{3}|\S{6}", m[2])     # «2.5 МБ» — не заголовок
        if bold or caps or deep:
            return "number", m[1].count(".") + 1
    if m and not (bold or caps):
        return None
    if caps:
        return "caps", 1
    if bold:
        return ("bold" if re.match(r"\d|[«\"]?" + _CAP, t) else "tail"), 0
    return None


def _guess_headings(blocks):
    """Заголовки по виду: жирный, большие буквы, «РОЗДІЛ 2», «2.3 Назва», «ВСТУП». Смотрит только на блоки с пометкой free."""
    free = [b for b in blocks if b.get("free")]
    bold_chars = sum(len(b["text"]) for b in free if b["bold"])
    trust = bold_chars * 2 <= sum(len(b["text"]) for b in free)             # жирным набрано почти всё — это ничего не значит
    found = {}
    for i, b in enumerate(blocks):
        look = _looks(b, trust and b["bold"]) if b.get("free") else None
        if look and not (b.get("glued") and not (trust and b["bold"]) and i - 1 not in found):
            found[i] = look
    # строка оглавления, набранного руками: «ВСТУП 3», а дальше есть сам «ВСТУП»
    names = {_compact(blocks[i]["text"]) for i in found}
    for i in list(found):
        m = re.fullmatch(r"(.*[^\d.\s])\s+\d{1,3}", blocks[i]["text"].strip())
        if m and _compact(m[1]) in names:
            del found[i]
    # титульный лист: «МІНІСТЕРСТВО…», «КУРСОВА РОБОТА» — всё, что до «ВСТУП», и три таких абзаца подряд
    loose = {i for i, (why, _) in found.items() if why in ("caps", "bold", "tail")}
    intro = next((i for i in sorted(found) if found[i][0] == "intro" or found[i] == ("part", 1)), 0)
    drop = {i for i in loose if i < intro}
    for i in loose:
        if i + 1 in loose and i + 2 in loose:
            drop |= {i, i + 1, i + 2}
    for i in drop:
        del found[i]
    sizes = sorted({round(blocks[i].get("size", 0), 1) for i in found}, reverse=True)      # заголовки разной величины (PDF): крупнее — главнее
    out, last, structure = [], None, 0                                      # last — предыдущий блок, если он заголовок
    for i, b in enumerate(blocks):
        why, level = found.get(i, ("", 0))
        text = re.sub(r"\s+", " ", b["text"]).strip()
        if last and why in ("caps", "bold", "tail"):
            bare = _PART.fullmatch(last["text"])
            if bare and not bare[3] or why == "tail" or b.get("glued") and why == last["why"] == "caps":
                last["text"] += " " + text                                  # «РОЗДІЛ 2» + название; название в две строки
                continue
        if not why or why == "tail":
            out.append(b)
            last = None
            continue
        if len(sizes) > 1 and (why == "bold" or why == "number" and level == 1):
            level = min(sizes.index(round(b["size"], 1)) + 1, 9)
        elif why == "bold":
            level = structure + 1
        else:
            structure = level
        last = _block("heading", text, level, b["page"], why=why)
        out.append(last)
    return out


def _compact(s):
    return re.sub(r"[\W_]+", "", s).casefold()


# ---------------------------------------------------------------- PDF

_BOLD_FONT = re.compile(r"bold|black|heavy|demi|cmbx|sfbx", re.I)
_MONO_FONT = re.compile(r"courier|consol|mono|menlo|cmtt|sftt|typewriter", re.I)


def _pdf_lines(page):
    """Страница → строки {text, bold, mono, size}: каким шрифтом набраны, говорит сам pypdf по ходу чтения."""
    seen = []

    def visit(text, cm, tm, font, size):
        if text:
            real = float(size or 0) * math.hypot(tm[2], tm[3]) * math.hypot(cm[2], cm[3])
            seen.append((text, str((font or {}).get("/BaseFont", "")), real))

    try:
        text = page.extract_text(visitor_text=visit) or ""
    except Exception as e:                                                  # одна испорченная страница — не весь файл
        print("[документ] страница не прочиталась:", type(e).__name__)
        return []
    if "".join(x[0] for x in seen) != text:
        seen = [(text, "", 0)]
    new = {"text": "", "bold": True, "mono": True, "size": math.inf}
    lines = [dict(new)]
    for piece, font, size in seen:
        bold, mono = bool(_BOLD_FONT.search(font)), bool(_MONO_FONT.search(font))
        for n, part in enumerate(piece.split("\n")):
            if n:
                lines.append(dict(new))
            line = lines[-1]
            line["text"] += part
            if part.strip():
                line["bold"], line["mono"], line["size"] = line["bold"] and bold, line["mono"] and mono, min(line["size"], size)
    for line in lines:
        line["text"] = line["text"].rstrip()
    return lines


def _edge_keys(text, page):
    """Чем строка вверху или внизу страницы может повторяться: сама собой или с номером, который растёт вместе со страницами."""
    text = re.sub(r"\s+", " ", text).strip()
    return [text] + [(text[:m.start()] + "#" + text[m.end():], int(m[0]) - page) for m in re.finditer(r"\d{1,4}", text)]


def _drop_running(pages):
    """Убрать колонтитулы и номера страниц: крайние строки, повторяющиеся хотя бы на трети страниц (и не меньше чем на трёх)."""
    enough = max(3, -(-len(pages) // 3))

    def edges(lines, last):
        full = [i for i, x in enumerate(lines) if x["text"].strip()]
        return full[::-1][:3] if last else full[:3]

    for last in (False, True):
        count = Counter()
        for n, lines in enumerate(pages):
            count.update({k for i in edges(lines, last) for k in _edge_keys(lines[i]["text"], n)})
        for n, lines in enumerate(pages):
            gone = set()
            for i in edges(lines, last):
                if max(count[k] for k in _edge_keys(lines[i]["text"], n)) < enough:
                    break
                gone.add(i)
            pages[n] = [x for i, x in enumerate(lines) if i not in gone]
    return pages


def _bookmarks(reader):
    """Закладки PDF → [(название, уровень, номер страницы с нуля)]."""
    out = []

    def walk(items, level):
        for it in items:
            if isinstance(it, list):
                walk(it, level + 1)
                continue
            page = reader.get_destination_page_number(it)
            title = re.sub(r"\s+", " ", str(it.title or "")).strip()
            if title and page is not None and page >= 0:
                out.append((title, min(level, 9), page))

    try:
        walk(reader.outline, 1)
    except Exception as e:
        print("[документ] закладки PDF не прочитались:", type(e).__name__)
        return []
    return out


def _find_title(lines, title, start):
    """Где на странице это название (оно бывает в несколько строк, а номер в закладке — не всегда) → (строка, сколько строк)."""
    want = _compact(title)
    for i in [*range(start, len(lines)), *range(min(start, len(lines)))]:
        got = ""
        for n in range(1, 5):
            if i + n > len(lines) or not lines[i + n - 1]["text"].strip() or "level" in lines[i + n - 1]:
                break
            got += _compact(lines[i + n - 1]["text"])
            if want and (got == want or got.endswith(want) and re.fullmatch(r"(розділ|раздел|глава|chapter)?\d{1,6}", got[:-len(want)])):
                return i, n
            if len(got) > len(want) + 12:
                break
    return None


def _apply_bookmarks(pages, marks):
    """Отметить в строках страниц заголовки из закладок; закладки не про этот текст — False."""
    marks = [m for m in marks if m[2] < len(pages)]
    places, hits, pos = [], 0, {}
    for title, level, n in marks:
        at = _find_title(pages[n], title, pos.get(n, 0))
        if at:
            hits += 1
            text = " ".join(x["text"].strip() for x in pages[n][at[0]:at[0] + at[1]])
            for x in pages[n][at[0]:at[0] + at[1]]:
                x["level"] = 0                                              # занята заголовком
            pages[n][at[0]].update(level=level, title=re.sub(r"\s+", " ", text))
            pos[n] = at[0] + at[1]
        else:
            places.append((title, level, n, pos.get(n, 0)))
    if not marks or hits * 2 < len(marks):
        for lines in pages:
            for x in lines:
                x.pop("level", None)
                x.pop("title", None)
        return False
    for title, level, n, i in reversed(places):                             # названия нет в тексте — ставим туда, куда ведёт закладка
        pages[n].insert(i, {"text": "", "bold": False, "mono": False, "level": level, "title": title})
    return True


def _pdf_blocks(pages, marks):
    pages = _drop_running(pages)
    marked = _apply_bookmarks(pages, marks)
    sizes = sorted(len(x["text"]) for lines in pages for x in lines if x["text"].strip())
    wide = sizes[len(sizes) * 9 // 10] if sizes else 0
    fonts = Counter()
    for x in (x for lines in pages for x in lines if x["text"].strip()):
        fonts[x.get("size", 0)] += len(x["text"])
    usual = fonts.most_common(1)[0][0] if fonts else 0                      # каким размером набран сам текст
    items, gap = [], 0
    for n, lines in enumerate(pages, 1):
        before = ""
        for x in lines:
            text = x["text"]
            if x.get("title"):
                items.append(_block("heading", x["title"], x["level"], n))
            elif "level" not in x and not text.strip():
                gap += 1
                continue
            elif "level" not in x:
                items.append(_block("text", text, 0, n, gap=gap, size=x["size"], bold=x["bold"] or x["size"] > 1.1 * usual > 0, numbered=False, free=not x["mono"] and not marked,
                                    glued=len(before) > 0.6 * wide and before[-1] not in ".:;!?"))
            before, gap = text.strip(), 0
    if not marked:
        items = _guess_headings(items)
    out = []
    for b in items:                                                         # строки одной страницы — снова одним текстом
        last = out[-1] if out else None
        if b["kind"] == "text" and last and last["kind"] == "text" and last["page"] == b["page"]:
            last["text"] += ("\n\n" if b["gap"] else "\n") + b["text"]
        else:
            out.append(dict(b))
    return out


def _read_pdf(path, cli):
    from pypdf import PdfReader
    from .ai.claude import claude_read_file
    try:
        reader = PdfReader(path)
        pages = [_pdf_lines(p) for p in reader.pages]
    except OSError:
        raise
    except Exception as e:                                                  # pypdf на испорченных файлах падает чем угодно
        raise _broken(e)
    n = len(pages)
    if sum(len(re.sub(r"\s+", "", x["text"])) for lines in pages for x in lines) >= 40 * max(1, n):
        return _pdf_blocks(pages, _bookmarks(reader)), phrase("PDF, {n} стр.", n=n)
    if not cli:
        raise ValueError(phrase("PDF без текстового слоя (скан) — такой может прочитать только Claude Code"))
    return _from_claude(claude_read_file(cli, path)), phrase("PDF-скан, {n} стр., прочитал Claude", n=n)


# ---------------------------------------------------------------- PowerPoint

def _slide_text(p):
    """Абзац слайда → куски, как у абзаца Word: текст и формулы."""
    parts = []

    def walk(el):
        for c in kids(el):
            if c.tag == A + "t":
                parts.append(("text", c.text or ""))
            elif c.tag == A + "br":
                parts.append(("text", "\n"))
            elif c.tag == M + "oMath":
                parts.append(("math", latex(c)))
            else:
                walk(c)

    walk(p)
    return parts


def _slide_blocks(root, page):
    titles, out = [], []

    def text_of(el):
        lines = ["".join(t if k == "text" else f"${t}$" for k, t in _slide_text(p)).strip() for p in el.iter(A + "p")]
        return "\n".join(x for x in lines if x)

    def walk(el):
        texts = []

        def flush():
            if texts:
                out.append(_block("text", "\n".join(texts), page=page))
                texts.clear()

        for c in kids(el):
            if c.tag == A + "p":
                parts = _slide_text(c)
                formula = lone_formula(parts)
                line = "".join(t if k == "text" else f"${t}$" for k, t in parts).strip()
                if formula:
                    flush()
                    out.extend(_block("formula", t, page=page) for t in formula)
                elif line:
                    texts.append(line)
            elif c.tag == A + "tbl":
                rows = [[re.sub(r"\s+", " ", text_of(tc)) for tc in r if tc.tag == A + "tc"] for r in c if r.tag == A + "tr"]
                out.append(_block("table", "\n".join(" | ".join(r) for r in rows if any(r)), page=page))
            elif c.tag == P + "sp":
                holder = child(child(child(c, P + "nvSpPr"), P + "nvPr"), P + "ph")
                role = holder.get("type") if holder is not None else None
                if role in ("title", "ctrTitle"):
                    titles.append(_block("heading", re.sub(r"\s+", " ", text_of(c)), 1, page))
                elif role not in ("sldNum", "ftr", "dt"):                    # номер слайда, колонтитул, дата
                    walk(c)
            else:
                walk(c)
        flush()

    walk(root)
    return titles + out


def _read_pptx(path):
    with zipfile.ZipFile(path) as z:
        main = main_part(z, "ppt/presentation.xml")
        links, root = rels(z, main), load(z, main)
        ids = child(root, P + "sldIdLst")
        names = [links[s.get(R + "id")][1] for s in (ids if ids is not None else ()) if s.get(R + "id") in links]   # порядок показа
        if not names:
            names = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                           key=lambda n: int(re.findall(r"\d+", posixpath.basename(n))[-1]))
        if root is None and not names:
            raise KeyError(main)
        slides = [load(z, n) for n in names]
    blocks = [b for i, s in enumerate(slides, 1) if s is not None for b in _slide_blocks(s, i)]
    n = len(slides)
    return blocks, phrase("PowerPoint, {n} {slides}", n=n, slides=phrase(plural(n, "слайд", "слайда", "слайдов")))


# ---------------------------------------------------------------- текст, код, Markdown

def _decode_text(raw):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1251", "replace")


def _looks_textual(path):
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return False
    return b"\x00" not in head or head[:2] in (b"\xff\xfe", b"\xfe\xff")


def _plain_blocks(text):
    """Блоки — через пустую строку; отступы (код) остаются."""
    return [_block("text", t.rstrip()) for t in re.split(r"\n(?:[ \t]*\n)+", text.strip("\n")) if t.strip()]


def _cells(line):
    line = re.sub(r"^\s*\|", "", line.rstrip())
    line = re.sub(r"(?<!\\)\|$", "", line)
    return [c.strip().replace(r"\|", "|") for c in re.split(r"(?<!\\)\|", line)]


_RULE_ROW = re.compile(r"\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*")


def _markdown_blocks(text, pages=False):
    """Markdown → блоки. pages — это ответ claude_read_file: строки [Page N] там отмечают страницы."""
    out, para, page = [], [], None

    def flush():
        if any(x.strip() for x in para):
            out.append(_block("text", "\n".join(para).strip("\n").rstrip(), page=page))
        para.clear()

    lines, i = text.split("\n"), 0
    while i < len(lines):
        line = lines[i]
        fence = re.match(r"\s{0,3}(`{3,}|~{3,})", line)
        heading = re.match(r"\s{0,3}(#{1,6})\s+(.*?)(\s+#+)?\s*$", line)
        mark = pages and re.fullmatch(r"\W*page (\d+)\W*", line.strip(), re.I)
        if fence:                                                           # код — целиком, что бы в нём ни было
            end = next((k for k in range(i + 1, len(lines)) if lines[k].strip().startswith(fence[1])), len(lines) - 1)
            para += lines[i:end + 1]
            i = end + 1
            continue
        if mark:
            flush()
            page = int(mark[1])
        elif heading and heading[2]:
            flush()
            out.append(_block("heading", re.sub(r"\*\*|__", "", heading[2]), len(heading[1]), page))
        elif "|" in line and i + 1 < len(lines) and "|" in lines[i + 1] and _RULE_ROW.fullmatch(lines[i + 1]):
            flush()
            rows = [_cells(line)]
            i += 2
            while i < len(lines) and "|" in lines[i]:
                rows.append(_cells(lines[i]))
                i += 1
            out.append(_block("table", "\n".join(" | ".join(r) for r in rows), page=page))
            continue
        elif line.strip().startswith("$$"):
            end = i if line.strip().endswith("$$") and len(line.strip()) > 4 else \
                next((k for k in range(i + 1, len(lines)) if lines[k].strip().endswith("$$")), None)
            if end is None:
                para.append(line)
            else:
                flush()
                out.append(_block("formula", " ".join(x.strip() for x in lines[i:end + 1]).strip("$ "), page=page))
                i = end
        elif line.strip():
            para.append(line)
        else:
            flush()
        i += 1
    flush()
    return out


def _from_claude(text):
    blocks = _markdown_blocks(text.replace("\r\n", "\n"), pages=True)
    if any(b["kind"] == "heading" for b in blocks):
        return blocks
    return _guess_headings([dict(b, bold=False, numbered=False, free=b["kind"] == "text") for b in blocks])


# ---------------------------------------------------------------- снаружи

def _broken(e):
    print("[документ] файл не открылся:", type(e).__name__, traceback.format_exc(limit=-1).strip().splitlines()[-1][:200])
    return ValueError(phrase("файл повреждён или закрыт паролем — открой его, сохрани заново и добавь ещё раз"))


def read_blocks(path, cli):
    """Файл → (блоки по порядку, короткое описание файла). cli — Claude Code: картинки и сканы читает он."""
    from .ai.claude import claude_read_file
    ext = os.path.splitext(path)[1].lower()
    if ext in OLD_OFFICE:
        raise ValueError(phrase("формат {ext} не читается — сохрани файл как {other} или PDF",
                                ext=ext, other=OLD_OFFICE[ext]))
    if ext in (".docx", ".pptx"):
        try:
            if ext == ".pptx":
                blocks, kind = _read_pptx(path)
            else:
                blocks, kind = read_word(path), "Word"
                if not any(b["kind"] == "heading" for b in blocks):
                    blocks = _guess_headings(blocks)
        except (zipfile.BadZipFile, ParseError, KeyError, EOFError, RuntimeError, NotImplementedError) as e:
            raise _broken(e)
    elif ext == ".pdf":
        blocks, kind = _read_pdf(path, cli)
    elif ext in TEXT_EXT or (ext not in IMAGE_EXT and _looks_textual(path)):
        with open(path, "rb") as f:
            text = _decode_text(f.read()).replace("\r\n", "\n")
        blocks, kind = (_markdown_blocks if ext in MARKDOWN_EXT else _plain_blocks)(text), phrase("текст")
    elif cli:
        blocks = _from_claude(claude_read_file(cli, path))
        kind = phrase("картинка, прочитал Claude" if ext in IMAGE_EXT else "прочитал Claude")
    else:
        raise ValueError(phrase("этот формат не поддерживается"))
    return _clean(blocks), kind


def blocks_text(blocks, slides=False):
    """Блоки → сплошной текст для ИИ: заголовки с #, формулы в $$, отметки страниц (или слайдов)."""
    out, page = "", None
    for b in blocks:
        if b["page"] is not None and b["page"] != page:
            page = b["page"]
            out += ("\n\n" if out else "") + (f"[Слайд {page}]" if slides else f"[Стр. {page}]") + "\n"
        elif out:
            out += "\n\n"
        text = b["text"]
        out += "#" * min(b["level"], 6) + " " + text if b["kind"] == "heading" else f"$${text}$$" if b["kind"] == "formula" else text
    return out
