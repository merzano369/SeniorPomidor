# -*- coding: utf-8 -*-
"""Фраза с подставленными значениями, которую ещё можно перевести: phrase("Не скачалась: {err}", err=e).

Внутри программы это обычная русская строка (сравнения, журнал, поиск по тексту работают как всегда), но она помнит
шаблон и значения — поэтому i18n.tr переводит её точно, без угадывания. Значение-фраза переводится вместе с ней,
обычная строка (имя файла, ответ, ошибка чужой программы) остаётся как есть."""


class Phrase(str):
    def __new__(cls, src, vals):
        vals = {k: str(v) if isinstance(v, BaseException) else v for k, v in vals.items()}
        self = super().__new__(cls, src.format(**vals) if vals else src)
        self.src, self.vals = src, vals
        return self

    def __str__(self):          # str(ошибка) не должна терять шаблон
        return self

    def strip(self, *chars):
        out = super().strip(*chars)
        return self if out == self else out

    def __getitem__(self, i):   # сокращение msg[:300], которое ничего не отрезало, тоже
        out = super().__getitem__(i)
        return self if out == self else out


def phrase(src, **vals):
    return Phrase(src, vals)


def join(sep, parts):
    """Несколько текстов программы в одну фразу: каждый переводится отдельно, пустые пропускаются."""
    vals = {f"p{i}": p if isinstance(p, Phrase) else phrase(p) for i, p in enumerate(p for p in parts if p)}
    return Phrase(sep.join("{" + k + "}" for k in vals), vals)
