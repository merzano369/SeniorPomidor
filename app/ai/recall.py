# -*- coding: utf-8 -*-
"""«Мои пары» в «Спросить»: что Claude получает о парах пользователя вместе с вопросом. Ищет сама программа (db/memory_search.py),
до запроса к модели. Правила, дата и перечень пар уходят один раз за разговор, найденные отрывки — с каждым вопросом.

Подписка: всё отправленное помнит сессия Claude Code. Ключ и другие сервисы: переписку каждый раз шлём мы, поэтому перечень и
последние отрывки Recall держит рядом с ней (extras). В окно, историю и базу ничего из этого не попадает."""

import datetime

from . import prompts
from ..db import memory
from ..db.memory_search import ENOUGH, query_words


class Recall:
    def __init__(self):
        self.on = False         # кнопка; между запусками не хранится
        self.told = None        # (разговор, перечень): что уже знает сессия Claude Code
        self.asked = None       # то же для вопроса, на который ещё не ответили
        self.kept = []          # [(сообщение переписки, перечень, отрывки)] — для ключа и других сервисов

    def look(self, question, session, talk):
        """Что поставить перед вопросом → (перечень, отрывки, пометка «ничего не нашлось»). session — номер разговора у Claude Code,
        None — переписку шлём сами, talk — та её часть, которая уйдёт с вопросом. База не сработала — вопрос идёт без неё."""
        try:
            about = prompts.classes_about(datetime.date.today(), memory.recent())
            found = memory.context(question) if query_words(question) else None
        except Exception as e:
            print("[мои пары] без них:", e)
            return "", "", ""
        if found is None:
            print("[мои пары] поиска нет: в вопросе нечего искать")
        else:
            print(f"[мои пары] покрытие {found.best:.2f}, порог {ENOUGH}, отрывков {found.count}")
        if session is None:
            known = next((a for m, a, _ in reversed(self.kept) if a and any(m is x for x in talk)), "")
        else:
            known = self.told[1] if self.told and self.told[0] == session else ""
            self.asked = (session, about)
        return ("" if known == about else about, prompts.classes_found(found.text) if found and found.text else "",
                prompts.CLASSES_NOTHING if found and not found.text else "")

    def answered(self, ok):
        """Ответ на вопрос закончился. Не ok — неизвестно, запомнила ли его сессия: перечень уйдёт ещё раз."""
        if ok and self.asked:
            self.told = self.asked
        self.asked = None

    def keep(self, message, about, found, history):
        self.kept = [k for k in self.kept if any(k[0] is m for m in history)] + [(message, about, found)]

    def extras(self, talk):
        """{номер сообщения в talk: что поставить перед его текстом}: последний перечень и последние отрывки, прежние не нужны."""
        out = {}
        for part in (1, 2):
            at = [(n, k[part]) for n, m in enumerate(talk) for k in self.kept if k[0] is m and k[part]]
            if at:
                n, text = at[-1]
                out[n] = out.get(n, "") + text
        return out
