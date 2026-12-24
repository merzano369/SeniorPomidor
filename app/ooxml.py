# -*- coding: utf-8 -*-
"""Файлы Office изнутри (Word, PowerPoint — zip с XML): чтение частей, выбор варианта рамки, формулы Office → LaTeX.
Для чтения документов — reading_word.py и reading.py."""

import posixpath
import re
import unicodedata
import xml.etree.ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
# «Строгий» вид файла (Word: «Документ Strict Open XML») — то же самое, но с другими адресами
_STRICT = [(b"http://purl.oclc.org/ooxml/wordprocessingml/main", W), (b"http://purl.oclc.org/ooxml/officeDocument/math", M),
           (b"http://purl.oclc.org/ooxml/drawingml/main", A), (b"http://purl.oclc.org/ooxml/presentationml/main", P),
           (b"http://purl.oclc.org/ooxml/officeDocument/relationships", R)]
_TEXT = {W + "t", M + "t", A + "t"}


def load(z, name):
    """Часть файла → корень XML; такой части нет → None."""
    if name not in z.namelist():
        return None
    raw = z.read(name)
    if b"purl.oclc.org" in raw:
        for old, new in _STRICT:
            raw = raw.replace(old, new[1:-1].encode())
    return ET.fromstring(raw)


def rels(z, part):
    """Связи части: {id: (вид, путь внутри файла)}."""
    folder, name = posixpath.split(part)
    root = load(z, posixpath.join(folder, "_rels", name + ".rels"))
    out = {}
    for r in root if root is not None else ():
        target = r.get("Target") or ""
        path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
        out[r.get("Id")] = ((r.get("Type") or "").rsplit("/", 1)[-1], path)
    return out


def main_part(z, usual):
    return next((path for kind, path in rels(z, "").values() if kind == "officeDocument"), usual)


def kids(el):
    """Дети элемента; из mc:AlternateContent (одно и то же для нового и старого Office) — только один вариант."""
    for c in el:
        if c.tag != MC + "AlternateContent":
            yield c
            continue
        options = [b for b in c if b.tag == MC + "Choice"] + [b for b in c if b.tag == MC + "Fallback"]
        with_text = (b for b in options if any(t.tag in _TEXT and t.text for t in b.iter()))
        pick = next(with_text, options[-1] if options else None)
        if pick is not None:
            yield from kids(pick)


def child(el, tag):
    return next((c for c in kids(el) if c.tag == tag), None) if el is not None else None


def val(el, tag, default=None):
    """Значение w:val / m:val у ребёнка."""
    c = child(el, tag)
    return default if c is None else c.get(tag[:tag.index("}") + 1] + "val", default)


def flag(el, tag):
    """Да/нет/не сказано (None)."""
    c = child(el, tag)
    if c is None:
        return None
    return c.get(tag[:tag.index("}") + 1] + "val", "1") not in ("0", "false", "off")


# ---------------------------------------------------------------- формулы → LaTeX

_FUNCS = set("sin cos tan cot sec csc arcsin arccos arctan sinh cosh tanh coth log ln lg exp min max sup inf lim limsup liminf "
             "det dim gcd arg deg ker hom".split())
_SYMBOLS = dict(zip("×·⋅∙÷±∓≤≥≠≈≡≅∼∝≪≫∈∉∋⊂⊆⊃⊇⊄∪∩∅∖∀∃∄¬∧∨⊕⊗⊥∥∠→←↔⇒⇐⇔↦↑↓∞∂∇∑∏∐∫∬∭∮⋃⋂⋁⋀√…⋯⋮⋱∘⋈∴∵ℏℓ⟨⟩〈〉⌊⌋⌈⌉∣‖△◊ϵϑϕϖϱςΥ†",
                    r"""\times \cdot \cdot \cdot \div \pm \mp \le \ge \ne \approx \equiv \cong \sim \propto \ll \gg \in \notin \ni
                    \subset \subseteq \supset \supseteq \not\subset \cup \cap \varnothing \setminus \forall \exists \nexists \neg \land \lor
                    \oplus \otimes \perp \parallel \angle \to \leftarrow \leftrightarrow \Rightarrow \Leftarrow \Leftrightarrow \mapsto
                    \uparrow \downarrow \infty \partial \nabla \sum \prod \coprod \int \iint \iiint \oint \bigcup \bigcap \bigvee \bigwedge
                    \surd \ldots \cdots \vdots \ddots \circ \bowtie \therefore \because \hbar \ell \langle \rangle \langle \rangle
                    \lfloor \rfloor \lceil \rceil \mid \| \triangle \diamond \epsilon \vartheta \phi \varpi \varrho \varsigma \Upsilon
                    \dagger""".split()))
_SYMBOLS.update({"−": "-", "∗": "*", "′": "'", "″": "''", "ε": r"\varepsilon", "φ": r"\varphi", "ο": "o", "°": r"^{\circ}", "\xa0": " ",
                 "\\": r"\backslash", "~": r"\sim", "^": r"\hat{}", "\u2061": "", "\u2062": "", "\u2063": "", "\u200b": ""})
_SYMBOLS.update({c: "\\" + c for c in "#%&_${}"})
_SYMBOLS.update({c: r"\mathbb{%s}" % x for c, x in zip("ℝℕℤℚℂℙ", "RNZQCP")})
_GREEK_CAPS = set("GAMMA DELTA THETA LAMDA XI PI SIGMA PHI PSI OMEGA".split())
_ACCENTS = {"\u0302": "hat", "^": "hat", "\u0303": "tilde", "~": "tilde", "\u0304": "bar", "\u0305": "overline", "¯": "bar", "\u20d7": "vec",
            "→": "vec", "\u0307": "dot", "\u0308": "ddot", "\u030c": "check", "\u0306": "breve", "\u0301": "acute", "\u0300": "grave"}
_SCRIPTS = {"double-struck": "mathbb", "script": "mathcal", "fraktur": "mathfrak", "sans-serif": "mathsf", "monospace": "mathtt"}
_CYR = "А-Яа-яЁёІіЇїЄєҐґ"


def _symbol(ch):
    if ch in _SYMBOLS:
        return _SYMBOLS[ch]
    if "\U0001d400" <= ch <= "\U0001d7ff":                          # математический курсив и жирный — те же буквы
        plain = unicodedata.normalize("NFKC", ch)
        return _symbol(plain) if plain != ch else ch
    name = unicodedata.name(ch, "")
    m = re.fullmatch(r"GREEK (SMALL|CAPITAL) LETTER (\w+)", name)
    if m:
        word = m[2].replace("LAMDA", "LAMBDA").lower()
        if m[1] == "SMALL":
            return "\\" + word
        if m[2] in _GREEK_CAPS:
            return "\\" + word.capitalize()
        return unicodedata.normalize("NFKD", name.split()[-1][0])   # Α, Β, Ε… выглядят как латинские
    return ch


def _chars(text):
    out = []
    for ch in text:
        s = _symbol(ch)
        out.append(s + " " if re.search(r"\\[A-Za-z]+$", s) else s)
    return "".join(out)


def _plain_text(text):
    return r"\text{%s}" % re.sub(r"([#%&_${}])", r"\\\1", text)


def _run(r, in_rows):
    text = "".join(t.text or "" for t in r if t.tag in (M + "t", W + "t"))
    if in_rows:
        text = text.replace("&", "")                               # в столбике уравнений & — невидимая метка выравнивания
    br = r"\\ " if child(r, W + "br") is not None else ""
    pr = child(r, M + "rPr")
    if flag(pr, M + "nor") and re.search(r"[^\W\d_]", text):
        return br + _plain_text(text)
    style = val(pr, M + "sty")
    if style == "p" and text.strip() in _FUNCS:
        return br + "\\" + text.strip() + " "
    font = _SCRIPTS.get(val(pr, M + "scr")) or ("mathbf" if style in ("b", "bi") else "mathrm" if style == "p" and len(text) > 1 else "")
    if font and re.fullmatch(r"[A-Za-z]+", text):
        return br + "\\%s{%s}" % (font, text)
    parts = re.split(rf"([{_CYR}](?:[{_CYR}\s'’.\-]*[{_CYR}])?)", text)      # слова кириллицей — обычным текстом
    return br + "".join(_plain_text(p) if i % 2 else _chars(p) for i, p in enumerate(parts))


def _group(s):
    s = s.strip()
    return s if re.fullmatch(r"[^\\{}\s^_]|\\[A-Za-z]+|\d+", s) else "{%s}" % s


def _func_name(s):
    m = re.fullmatch(r"(?:\\mathrm\{)?([A-Za-z]{2,})\}?", s.strip())
    return s if not m else "\\" + m[1] if m[1] in _FUNCS else r"\operatorname{%s}" % m[1]


def _fence(ch, side):
    if ch == "":
        return side + "."
    return side + {"{": r"\{", "}": r"\}", "[": "[", "]": "]"}.get(ch, _symbol(ch)) + " "


def _convert(el, in_rows=False):
    return "".join(_element(c, in_rows) for c in kids(el))


def _element(el, in_rows=False):
    tag = el.tag
    if tag in (W + "del", W + "moveFrom") or tag.endswith("Pr"):
        return ""
    if tag == M + "r":
        return _run(el, in_rows)
    if not tag.startswith(M):
        return _chars(el.text or "") if tag in _TEXT else _convert(el, in_rows)
    name = tag[len(M):]
    pr = child(el, tag + "Pr")

    def arg(what):
        c = child(el, M + what)
        return "" if c is None else _convert(c, in_rows).strip()

    if name == "f":
        num, den, kind = arg("num"), arg("den"), val(pr, M + "type", "bar")
        if kind == "noBar":
            return r"{%s \atop %s}" % (num, den)
        return "%s/%s" % (_group(num), _group(den)) if kind in ("lin", "skw") else r"\frac{%s}{%s}" % (num, den)
    if name == "rad":
        deg = "" if flag(pr, M + "degHide") else arg("deg")
        return r"\sqrt%s{%s}" % ("[%s]" % deg if deg else "", arg("e"))
    if name == "sSup":
        return "%s^{%s}" % (_group(arg("e")), arg("sup"))
    if name == "sSub":
        return "%s_{%s}" % (_group(arg("e")), arg("sub"))
    if name == "sSubSup":
        return "%s_{%s}^{%s}" % (_group(arg("e")), arg("sub"), arg("sup"))
    if name == "sPre":
        return "{}_{%s}^{%s}%s" % (arg("sub"), arg("sup"), _group(arg("e")))
    if name == "nary":
        out = _symbol(val(pr, M + "chr", "∫")) if val(pr, M + "chr", "∫") else ""
        for what, sign in (("sub", "_"), ("sup", "^")):
            limit = "" if flag(pr, M + what + "Hide") else arg(what)
            out += "%s{%s}" % (sign, limit) if limit else ""
        return out + " " + arg("e")
    if name == "d":
        parts = [_convert(e, in_rows).strip() for e in kids(el) if e.tag == M + "e"]
        sep = val(pr, M + "sepChr", "|")
        return (_fence(val(pr, M + "begChr", "("), r"\left") + (" %s " % _symbol(sep) if sep else " ").join(parts)
                + _fence(val(pr, M + "endChr", ")"), r"\right"))
    if name == "m":
        rows = [" & ".join(_convert(e, in_rows).strip() for e in kids(r) if e.tag == M + "e") for r in kids(el) if r.tag == M + "mr"]
        return r"\begin{matrix}%s\end{matrix}" % r" \\ ".join(rows)
    if name == "eqArr":
        rows = [_convert(e, True).strip() for e in kids(el) if e.tag == M + "e"]
        if len(rows) == 1:                                         # «формула#(2.1)» — формула с номером справа
            m = re.fullmatch(r"(.*)\\#\s*(?:\\left)?\s*\((.+?)(?:\\right)?\s*\)", rows[0])
            return r"%s \tag{%s}" % (m[1].strip(), m[2].strip()) if m else rows[0]
        return r"\begin{gathered}%s\end{gathered}" % r" \\ ".join(rows)
    if name == "func":
        return "%s %s" % (_func_name(arg("fName")), arg("e"))
    if name in ("limLow", "limUpp"):
        base, lim = _func_name(arg("e")), arg("lim")
        low = name == "limLow"
        if re.match(r"\\(?:%s|underbrace|overbrace|operatorname)\b" % "|".join(_FUNCS), base):
            return "%s%s{%s}" % (base, "_" if low else "^", lim)
        return r"\%s{%s}{%s}" % ("underset" if low else "overset", lim, base)
    if name == "acc":
        chr_ = val(pr, M + "chr", "\u0302")
        return r"\%s{%s}" % (_ACCENTS[chr_], arg("e")) if chr_ in _ACCENTS else r"\overset{%s}{%s}" % (_symbol(chr_), arg("e"))
    if name == "bar":
        return r"\%s{%s}" % ("overline" if val(pr, M + "pos") == "top" else "underline", arg("e"))
    if name == "groupChr":
        chr_, top = val(pr, M + "chr", "⏟"), val(pr, M + "pos") == "top"
        if chr_ in "⏟⏞":
            return r"\%s{%s}" % ("overbrace" if top or chr_ == "⏞" else "underbrace", arg("e"))
        return r"\%s{%s}{%s}" % ("overset" if top else "underset", _symbol(chr_), arg("e"))
    if name == "borderBox":
        return r"\boxed{%s}" % arg("e")
    if name == "phant" and flag(pr, M + "show") is False:
        return ""
    if name == "t":
        return _chars(el.text or "")
    return _convert(el, in_rows)                                   # незнакомое — хотя бы его содержимое


def latex(el):
    """m:oMath → LaTeX без $."""
    s = re.sub(r"\s+", " ", _element(el))
    return re.sub(r" (?=[}^_])", "", s).strip()
