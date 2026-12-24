# -*- coding: utf-8 -*-
"""Word (.docx) → блоки (см. reading.py): заголовки с номерами, которые Word ставит сам, таблицы, формулы, рамки,
сноски, код. Оглавление пропускается: иначе каждое название нашлось бы дважды."""

import re
import zipfile

from .ooxml import M, W, child, flag, kids, latex, load, main_part, rels, val

_MONO = re.compile(r"courier|consol|mono\b|monospace|menlo|monaco|lucida console|fixedsys|cascadia|fira code|source code|inconsolata|jetbrains", re.I)
_CODE_STYLE = re.compile(r"\bcode\b|source|listing|preformatted|\bкод\b|код програм|код програ|л[иі]стинг(?!.*(?:назва|підпис|название|подпись))", re.I)
_TOC_STYLE = re.compile(r"toc \d|toc heading|table of figures", re.I)      # встроенные стили в файле всегда названы по-английски
_TOC_TITLE = re.compile(r"\W*(зміст|содержание|оглавление|(table of )?contents)\W*", re.I)
_NUMBER_ONLY = re.compile(r"[\s.,;]*(?:\(([\w.\-–]{1,8})\))?[\s.,;]*")     # что может стоять в строке рядом с формулой: «, (2.1)»
_SKIP = {W + t for t in ("pPr", "rPr", "tblPr", "tblGrid", "trPr", "tcPr", "sdtPr", "sdtEndPr", "sectPr", "del", "moveFrom")}
_ROMAN = list(zip((1000, 900, 500, 400, 100, 90, 50, 40, 10, 9, 5, 4, 1), "M CM D CD C XC L XL X IX V IV I".split()))
_LETTERS = {"Letter": "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "russian": "АБВГДЕЖЗИКЛМНОПРСТУФХЦЧШЩЭЮЯ"}


def _attr(el, name):
    return el.get(W + name) if el is not None else None


def _int(s, default=0):
    try:
        return int(s)
    except (TypeError, ValueError):
        return default


def _format_number(n, fmt):
    if fmt == "none":
        return ""
    if fmt == "decimalZero":
        return f"{n:02d}"
    if fmt in ("upperRoman", "lowerRoman") and n > 0:
        out = ""
        for size, sign in _ROMAN:
            out += sign * (n // size)
            n %= size
        return out if fmt == "upperRoman" else out.lower()
    for key, abc in _LETTERS.items():
        if key in fmt and n > 0:
            s = abc[(n - 1) % len(abc)] * ((n - 1) // len(abc) + 1)
            return s if "pper" in fmt else s.lower()
    return str(n)


class _Numbering:
    """Номера, которые Word ставит сам (numbering.xml): в тексте абзаца их нет."""

    def __init__(self, root, style_num):
        self.abstract, self.links, self.nums = {}, {}, {}
        self.counters, self.seen = {}, set()
        for el in root if root is not None else ():
            if el.tag == W + "abstractNum":
                key = _attr(el, "abstractNumId")
                self.abstract[key] = dict(self._level(x) for x in kids(el) if x.tag == W + "lvl")
                self.links[key] = val(el, W + "numStyleLink")
            elif el.tag == W + "num":
                starts, levels = {}, {}
                for o in kids(el):
                    if o.tag != W + "lvlOverride":
                        continue
                    k = _int(_attr(o, "ilvl"))
                    if child(o, W + "lvl") is not None:
                        levels[k] = self._level(child(o, W + "lvl"))[1]
                    if val(o, W + "startOverride") is not None:
                        starts[k] = _int(val(o, W + "startOverride"))
                self.nums[_attr(el, "numId")] = (val(el, W + "abstractNumId"), starts, levels)
        for num, (key, starts, levels) in list(self.nums.items()):          # список описан в стиле — берём оттуда
            linked = self.nums.get(style_num(self.links.get(key)))
            if self.links.get(key) and linked:
                self.nums[num] = (linked[0], starts, levels)

    @staticmethod
    def _level(el):
        return _int(_attr(el, "ilvl")), {"start": _int(val(el, W + "start"), 0), "fmt": val(el, W + "numFmt", "decimal"), "text": val(el, W + "lvlText", ""),
                                         "restart": val(el, W + "lvlRestart"), "style": val(el, W + "pStyle"), "legal": flag(el, W + "isLgl")}

    def levels(self, num):
        key, _starts, own = self.nums.get(num, (None, {}, {}))
        return {**self.abstract.get(key, {}), **own}

    def level_of(self, num, style):
        return next((k for k, lv in self.levels(num).items() if lv["style"] == style), None)

    def next(self, num, k):
        """Следующий номер списка num на уровне k → (текст номера, это маркер?)."""
        levels = self.levels(num)
        if k not in levels:
            return "", False
        key, starts, _own = self.nums[num]
        counts = self.counters.setdefault(key, {})                          # списки одного вида считают вместе
        first = {i: starts.get(i, lv["start"]) for i, lv in levels.items()}
        if num not in self.seen:
            self.seen.add(num)
            for i in starts:
                counts.pop(i, None)
        for i in range(k):                                                  # пропущенный уровень Word считает начатым
            counts.setdefault(i, first.get(i, 1))
        counts[k] = counts[k] + 1 if k in counts else first[k]
        for i in [i for i in counts if i > k]:
            after = levels.get(i, {}).get("restart")                        # 0 — не начинать заново, N — только после уровня N и выше
            if after is None or k < _int(after):
                del counts[i]
        lv = levels[k]
        if lv["fmt"] == "bullet":
            return "", True

        def number(m):
            i = int(m[1]) - 1
            if i > k or i not in levels:
                return ""
            return _format_number(counts[i], "decimal" if lv["legal"] and i < k else levels[i]["fmt"])

        return re.sub(r"%(\d)", number, lv["text"]).strip(), False


class _Styles:
    def __init__(self, root):
        self.els, self.cache, self.default = {}, {}, None
        for el in root if root is not None else ():
            if el.tag == W + "style":
                self.els[_attr(el, "styleId")] = el
                if _attr(el, "type") == "paragraph" and _attr(el, "default") in ("1", "true"):
                    self.default = _attr(el, "styleId")
        base = child(child(child(root, W + "docDefaults"), W + "rPrDefault"), W + "rPr")
        self.base = {"outline": None, "num": None, "lvl": None, "bold": bool(flag(base, W + "b")), "mono": font_is_mono(base) or False,
                     "code": False, "toc": False, "from": None}
        self.usual = self.get(self.default)                                 # обычный текст этого документа

    def get(self, sid):
        """Всё, что стиль говорит об абзаце, — с учётом стилей, на которых он основан."""
        if sid not in self.els:
            return self.base
        if sid in self.cache:
            return self.cache[sid]
        self.cache[sid] = self.base                                         # стиль, основанный сам на себе, — не зациклиться
        el = self.els[sid]
        info = dict(self.get(val(el, W + "basedOn")))
        name, ppr, rpr = val(el, W + "name", ""), child(el, W + "pPr"), child(el, W + "rPr")
        outline = val(ppr, W + "outlineLvl")
        if outline is not None:
            info["outline"] = _int(outline, 9)
        elif re.fullmatch(r"heading [1-9]", name, re.I):                    # Google Документы уровень не пишут, только имя
            info["outline"] = int(name[-1]) - 1
        num = child(ppr, W + "numPr")
        if val(num, W + "numId") is not None:
            info.update(num=val(num, W + "numId"), **{"from": sid})
        if val(num, W + "ilvl") is not None:
            info["lvl"] = _int(val(num, W + "ilvl"))
        for key, found in (("bold", flag(rpr, W + "b")), ("mono", font_is_mono(rpr))):
            if found is not None:
                info[key] = found
        info["code"] = info["code"] or bool(_CODE_STYLE.search(name))
        info["toc"] = bool(_TOC_STYLE.fullmatch(name)) or info["toc"]
        self.cache[sid] = info
        return info


def font_is_mono(rpr):
    fonts = child(rpr, W + "rFonts")
    name = _attr(fonts, "ascii") or _attr(fonts, "hAnsi") or _attr(fonts, "cs")
    return bool(_MONO.search(name)) if name else None


class _Para:
    """Содержимое абзаца: куски ("text" | "math" | "row" — формула отдельной строкой | "note"), рамки внутри него."""

    def __init__(self):
        self.parts, self.boxes, self.bold, self.mono = [], [], [], []

    def add(self, kind, text):
        self.parts.append((kind, text))

    def join(self, parts=None, notes=True):
        out = ""
        for kind, text in self.parts if parts is None else parts:
            if kind in ("math", "row"):
                text = (" " if out.endswith("$") else "") + f"${text}$"
            elif kind == "note" and not notes:
                continue
            out += text
        return out


def lone_formula(parts):
    """Строка, где кроме формулы только её номер, → [LaTeX]; иначе None."""
    maths = [t for k, t in parts if k in ("math", "row")]
    rest = _NUMBER_ONLY.fullmatch("".join(t for k, t in parts if k == "text"))
    if not maths or not rest:
        return None
    if len(maths) > 1 and all(k == "row" for k, t in parts if k != "text" or t.strip()):
        return maths
    if len(maths) > 1:
        maths = ["".join(t for k, t in parts if k != "note").strip()]
        return maths if not rest[1] else None
    return [maths[0] + (r" \tag{%s}" % rest[1] if rest[1] and r"\tag" not in maths[0] else "")]


class _Reader:
    def __init__(self, z, skip_toc=True):
        part = main_part(z, "word/document.xml")
        parts = {kind: path for kind, path in rels(z, part).values()}

        def other(kind):
            return load(z, parts.get(kind, f"word/{kind}.xml"))

        self.root = load(z, part)
        if self.root is None:
            raise KeyError(part)
        self.styles = _Styles(other("styles"))
        self.numbering = _Numbering(other("numbering"), lambda sid: self.styles.get(sid)["num"])
        self.notes = {}
        for kind in ("footnote", "endnote"):
            root = other(kind + "s")
            for el in root if root is not None else ():
                self.notes[kind, _attr(el, "id")] = el
        self.skip_toc = skip_toc
        self.out, self.fields, self.pending, self.noted = [], [], [], 0
        self.inner = self.cell = 0                                          # внутри рамки или таблицы; внутри клетки
        self.gap = 0                                                        # пустых строк после кода

    # ---- оглавление

    def in_toc(self):
        return any(f["toc"] for f in self.fields)

    def toc_starts(self):
        if self.out and _TOC_TITLE.fullmatch(self.out[-1]["text"]):          # само слово «Зміст» перед ним
            self.out.pop()

    # ---- абзац

    def inline(self, el, para, style):
        for c in kids(el):
            if c.tag in _SKIP:
                continue
            if c.tag == W + "r":
                self.run(c, para, style)
            elif c.tag == M + "oMathPara":
                for x in kids(c):
                    if x.tag == M + "oMath" and not self.in_toc() and latex(x):
                        para.add("row", latex(x))
            elif c.tag == M + "oMath":
                if not self.in_toc() and latex(c):
                    para.add("math", latex(c))
            elif c.tag == W + "fldSimple" and self.is_toc(_attr(c, "instr")):
                self.toc_starts()
            else:
                self.inline(c, para, style)

    def is_toc(self, instr):
        return self.skip_toc and bool(re.match(r"\s*TOC\b", instr or "", re.I))

    def run(self, r, para, style):
        rpr = child(r, W + "rPr")
        own = self.styles.get(val(rpr, W + "rStyle"))
        for c in kids(r):
            if c.tag == W + "fldChar":
                kind = _attr(c, "fldCharType")
                if kind == "begin":
                    self.fields.append({"instr": "", "toc": False})
                elif kind == "end" and self.fields:
                    self.fields.pop()
            elif c.tag == W + "instrText" and self.fields:
                f = self.fields[-1]
                f["instr"] += c.text or ""
                if not f["toc"] and self.is_toc(f["instr"]):
                    f["toc"] = True
                    self.toc_starts()
            elif self.in_toc():
                continue
            elif c.tag == W + "t" and c.text:
                para.add("text", c.text)
                if c.text.strip():
                    for key, tag_value, marks in (("bold", flag(rpr, W + "b"), para.bold), ("mono", font_is_mono(rpr), para.mono)):
                        if tag_value is None:
                            tag_value = own[key] or style[key]
                        marks.append(tag_value)
            elif c.tag == W + "tab":
                para.add("text", "\t")
            elif c.tag in (W + "br", W + "cr"):
                para.add("text", "\n")
            elif c.tag == W + "noBreakHyphen":
                para.add("text", "-")
            elif c.tag in (W + "footnoteReference", W + "endnoteReference"):
                note = self.notes.get((c.tag[len(W):-len("Reference")], _attr(c, "id")))
                if note is not None:
                    self.noted += 1
                    self.pending.append((self.noted, note))
                    para.add("note", f"[^{self.noted}]")
            elif c.tag in (W + "drawing", W + "pict", W + "object"):
                self.boxes(c, para)
                if any("equation" in (x.get("ProgID") or "").lower() for x in c.iter()):
                    para.add("text", "[formula: picture]")                  # формула старого редактора: внутри только картинка

    def boxes(self, el, para):
        for c in kids(el):
            if c.tag == W + "txbxContent":
                para.boxes.append(c)
            else:
                self.boxes(c, para)

    def number(self, ppr, sid, style):
        """Номер абзаца, если его ставит Word → (номер, маркер ли это)."""
        own = child(ppr, W + "numPr")
        num, k = val(own, W + "numId"), val(own, W + "ilvl")
        if num is None:
            num = style["num"]
        if num in (None, "0"):
            return "", False
        if k is None:
            k = self.numbering.level_of(num, sid)
        if k is None:
            k = self.numbering.level_of(num, style["from"])
        return self.numbering.next(num, _int(style["lvl"] if k is None else k))

    def paragraph(self, p):
        ppr = child(p, W + "pPr")
        sid = val(ppr, W + "pStyle", self.styles.default)
        style, in_toc = self.styles.get(sid), self.in_toc()
        para = _Para()
        self.inline(p, para, style)
        level = val(ppr, W + "outlineLvl")
        level = style["outline"] if level is None else _int(level, 9)
        if self.skip_toc and style["toc"]:
            self.toc_starts()
            return
        raw = para.join()
        if not raw.strip() and (in_toc or self.in_toc() or flag(child(ppr, W + "rPr"), W + "del") is not None):
            return
        number, bullet = self.number(ppr, sid, style)
        text = raw.strip()
        if text:
            self.gap = 0 if not self.is_code(para, style) else self.gap
            self.emit(para, style, text, raw, number, bullet, level)
        else:
            self.gap += 1
        self.inner += 1
        for box in para.boxes:
            self.body(box)
        self.inner -= 1
        self.flush_notes()

    def is_code(self, para, style):
        usual = self.styles.usual["mono"]                                   # весь документ «печатной машинкой» — это не код
        return style["code"] or bool(para.mono) and all(para.mono) and not usual

    def emit(self, para, style, text, raw, number, bullet, level):
        if level is not None and 0 <= level < 9:
            text = re.sub(r"\s+", " ", para.join(notes=False)).strip()
            self.out.append({"kind": "heading", "level": level + 1, "text": self.numbered(number, text), "page": None})
            return
        if self.is_code(para, style):
            text = raw.strip("\n").rstrip()
            last = self.out[-1] if self.out else None
            if last and last.get("code") and not self.cell:
                last["text"] += "\n" * (self.gap + 1) + text
            else:
                self.add(text, code=True)
            self.gap = 0
            return
        lone = lone_formula(para.parts)
        if lone and len(lone) == 1 and number and r"\tag" not in lone[0]:
            lone = [lone[0] + r" \tag{%s}" % number.strip("()")]             # номер формулы, который ставит Word
        if lone:
            self.out += [{"kind": "formula", "level": 0, "text": t, "page": None} for t in lone]
            return
        pieces, cur = [], []
        for part in para.parts:                                             # формула отдельной строкой посреди абзаца
            if part[0] == "row":
                pieces += [para.join(cur), part]
                cur = []
            else:
                cur.append(part)
        pieces.append(para.join(cur))
        prefix = "- " if bullet else ""
        for piece in pieces:
            if isinstance(piece, tuple):
                self.out.append({"kind": "formula", "level": 0, "text": piece[1], "page": None})
            elif piece.strip():
                self.add(prefix + self.numbered(number, piece.strip()), numbered=bool(number), bullet=bullet, math="$" in piece,
                         bold=bool(para.bold) and all(para.bold))
                prefix = number = ""

    def add(self, text, code=False, numbered=False, bullet=False, math=False, bold=False):
        self.out.append({"kind": "text", "level": 0, "text": text, "page": None, "code": code, "numbered": numbered, "bold": bold,
                         "free": not (self.inner or code or bullet or math)})

    @staticmethod
    def numbered(number, text):
        same = re.escape(number.rstrip(" .)")) + r"(?!\w|\.\d)"
        return text if not number or re.match(same, text, re.I) else f"{number} {text}"      # тот же номер набран руками — один раз

    def flush_notes(self):
        while self.pending and not self.cell:
            n, note = self.pending.pop(0)
            texts = []
            for p in note.iter(W + "p"):
                para = _Para()
                self.inline(p, para, self.styles.base)
                texts.append(para.join().strip())
            self.add(f"[^{n}]: " + " ".join(t for t in texts if t))
            self.out[-1]["free"] = False

    # ---- таблица

    def rows(self, el, tag):
        """Строки или клетки таблицы: они бывают завёрнуты в «элемент управления» или правку."""
        for c in kids(el):
            if c.tag == tag:
                yield c
            elif c.tag not in _SKIP and c.tag not in (W + "tc", W + "p"):
                yield from self.rows(c, tag)

    def table(self, tbl):
        rows = [r for r in self.rows(tbl, W + "tr") if child(child(r, W + "trPr"), W + "del") is None]
        cells = [list(self.rows(r, W + "tc")) for r in rows]
        self.inner += 1
        if sum(len(r) for r in cells) == 1:                                 # одна клетка — просто рамка вокруг текста
            self.body(next(c[0] for c in cells if c))
            self.inner -= 1
            return
        lines, nested, only = [], [], []
        for r, tcs in zip(rows, cells):
            line = [""] * _int(val(child(r, W + "trPr"), W + "gridBefore"))
            for tc in tcs:
                pr = child(tc, W + "tcPr")
                merge = child(pr, W + "vMerge")
                hidden = merge is not None and _attr(merge, "val") != "restart"      # продолжение клетки сверху
                blocks = [] if hidden else self.cell_blocks(tc)
                nested += [b for b in blocks if b["kind"] == "table"]
                own = [b for b in blocks if b["kind"] != "table"]
                only += own
                line.append(re.sub(r"\s+", " ", " ".join(f"${b['text']}$" if b["kind"] == "formula" else b["text"] for b in own)).strip())
                line += [""] * (_int(val(pr, W + "gridSpan"), 1) - 1)
            if any(line):
                lines.append(" | ".join(line))
        self.inner -= 1
        formula = len(rows) == 1 and lone_formula([("row" if b["kind"] == "formula" else "text", b["text"]) for b in only])
        if formula and len(formula) == 1:                                   # таблица без рамок ради номера формулы справа
            self.out.append({"kind": "formula", "level": 0, "text": formula[0], "page": None})
        elif lines:
            self.out.append({"kind": "table", "level": 0, "text": "\n".join(lines), "page": None})
        self.out += nested
        self.flush_notes()

    def cell_blocks(self, tc):
        outer, self.out = self.out, []
        self.cell += 1
        self.body(tc)
        self.cell -= 1
        inside, self.out = self.out, outer
        return inside

    # ---- всё по порядку

    def body(self, el):
        for c in kids(el):
            if c.tag == W + "p":
                self.paragraph(c)
            elif c.tag == W + "tbl":
                self.table(c)
            elif c.tag == W + "sdt" and self.skip_toc and self.toc_gallery(c):
                self.toc_starts()
            elif c.tag in (M + "oMathPara", M + "oMath"):
                self.out.append({"kind": "formula", "level": 0, "text": latex(c), "page": None})
            elif c.tag not in _SKIP:
                self.body(c)

    @staticmethod
    def toc_gallery(sdt):
        doc_part = child(child(sdt, W + "sdtPr"), W + "docPartObj")
        return "table of contents" in (val(doc_part, W + "docPartGallery") or "").lower()


def read_word(path):
    with zipfile.ZipFile(path) as z:
        reader = _Reader(z)
        reader.body(child(reader.root, W + "body"))
        if reader.in_toc():                                                 # у оглавления потерян конец — оно «съело» бы весь документ
            reader = _Reader(z, skip_toc=False)
            reader.body(child(reader.root, W + "body"))
    return reader.out
