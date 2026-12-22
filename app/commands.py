# -*- coding: utf-8 -*-
"""Голосовые команды: фраза → (действие, остаток фразы). Слова команд — в app/locales/<язык>.json, раздел commands.

Группы слов (в каждом языке одни и те же):
  paste + paste_words — «из буфера» и рядом одно из слов;     clear_materials — фраза встречается где угодно;
  cancel — первое слово;                                      hide, show — вся фраза целиком;
  down, up — любое слово, если их не больше трёх;             copy — первое слово, до четырёх слов;
  copy_code — начало слова после copy: скопировать только код;
  new_chat, no_screen — начало фразы, остальное — вопрос."""

from .languages import LANGUAGES

EDGES = " ,.:;!?-—…"
GROUPS = ("paste", "paste_words", "clear_materials", "cancel", "hide", "show", "down", "up", "copy", "copy_code",
          "new_chat", "no_screen")
_SAME = str.maketrans("ё’ʼ`", "е'''")     # длина текста не меняется: по ней отрезается остаток


def _norm(text):
    return text.lower().translate(_SAME)


def _collect(codes):
    out = {g: [] for g in GROUPS}
    for code in codes:
        for g, phrases in LANGUAGES[code]["commands"].items():
            out[g] += [_norm(p) for p in phrases]
    return {g: tuple(sorted(set(v), key=len, reverse=True)) for g, v in out.items()}   # длинные раньше: «забудь всё» → «забудь»


_WORDS = {None: _collect(LANGUAGES), **{code: _collect([code]) for code in LANGUAGES}}


def parse(body, language=None):
    """→ (действие, остаток): "listen" — ничего не сказано, ждём вопрос; "ask" — это вопрос. language=None — все языки."""
    body = body.strip(EDGES)
    low, w = _norm(body), _WORDS[language]
    words = low.split()
    if not words:
        return "listen", ""
    if any(p in low for p in w["paste"]) and any(p in low for p in w["paste_words"]):
        return "paste", ""
    if any(p in low for p in w["clear_materials"]):
        return "clear_materials", ""
    if words[0].strip(EDGES) in w["cancel"]:
        return "cancel", ""
    for action in ("hide", "show"):
        if low in w[action]:
            return action, ""
    for action in ("down", "up"):
        if len(words) <= 3 and any(x in w[action] for x in words):
            return action, ""
    if len(words) <= 4 and words[0] in w["copy"]:
        return ("copy_code" if any(x.startswith(w["copy_code"]) for x in words) else "copy"), ""
    for action in ("new_chat", "no_screen"):
        start = next((p for p in w[action] if low.startswith(p)), None)
        if start:
            return action, body[len(start):].strip(EDGES)
    return "ask", body
