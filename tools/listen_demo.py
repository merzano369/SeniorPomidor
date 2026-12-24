# -*- coding: utf-8 -*-
"""Посмотреть вкладку «Слушать» с данными из макета, без записи и без ИИ: настоящее окно, кнопки ведут по экранам.
Запуск: tools\\listen_demo.bat (или python tools/listen_demo.py [экран]). Саму программу не трогает.
SCREENS — заодно образец того, что программа должна присылать событием "pair" (поля — в начале app/web/pair.js)."""

import os
import queue
import sys
import threading
import time
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.phrase import phrase  # noqa: E402
from app.speech.recorder import SILENCE_STOP  # noqa: E402

BEFORE = {"stage": "before", "paused": False, "silent": 0, "badge": 0, "secs": 0, "subject": "Бази даних",
          "subjects": ["Бази даних", "Алгоритми", "Теорія ймовірностей"],
          "job": "5", "progress": .4, "now": "Теми", "offline": False, "queue": ["6"], "fails": {"3": phrase("Закончился лимит Claude, попробуй позже")},
          "levels": [.2, .4, .65, .35, .8, .55, .3, .7, .95, .5, .3, .55, .8, .4, .2, .55, .7, .35, .65, .3, .4, .8, .4, .55, .3, .7, .5, .2],
          "past": [{"id": "5", "title": "Бази даних: нормалізація", "subject": "Бази даних", "date": "2026-12-22", "secs": 5692, "note": False, "saved": False, "text": True},
                   {"id": "1", "title": "Алгоритми: мінімакс", "subject": "Алгоритми", "date": "2026-12-21", "secs": 5580, "note": True, "saved": True},
                   {"id": "2", "title": "Теорія ймовірностей: дисперсія", "subject": "Теорія ймовірностей", "date": "2026-12-18", "secs": 5340, "note": False, "saved": False,
                    "wait": [35, 89], "text": True},
                   {"id": "3", "title": "Бази даних: ключі", "subject": "Бази даних", "date": "2026-12-15", "secs": 5460, "note": True, "saved": False},
                   {"id": "4", "title": "Алгоритми: графи", "subject": "Алгоритми", "date": "2026-11-30", "secs": 5400, "note": True, "saved": True}]}
LIVE = {"stage": "live", "paused": False, "note": "", "silent": 0, "badge": 0, "subject": "Бази даних", "secs": 2530, "done": 2522, "device": "Навушники",
        "aboutNote": "", "aboutSpan": [2345, 2530], "aboutFull": True,
        "about": ["Викладач пояснює, як прибрати з таблиці зайві повтори. Кожен стовпець має залежати **від усього ключа**, а не від його частини.",
                  "Приклад: у таблиці (студент, предмет, оцінка, викладач) викладач залежить лише від предмета, тому його виносять окремо."],
        "lines": [{"t": 2495, "text": "А викладач залежить тільки від предмета. Це і є часткова залежність."},
                  {"t": 2522, "text": "Отже, викладача виносимо в окрему таблицю."}]}
READY = {"stage": "ready", "subject": "Бази даних", "secs": 5692, "badge": 0, "saved": False, "error": "",
         "path": "Завантаження / 2026-12-22 Бази даних - Нормалізація 2НФ і 3НФ.md",
         "job": "", "queue": [], "fails": {},
         "doc": {"id": "5", "title": "Нормалізація: 2НФ і 3НФ", "sections": [
             {"title": "Часткова залежність", "md": "Ключ таблиці може складатися з двох стовпців. Якщо інший стовпець залежить лише від одного з них, "
              "це часткова залежність. Через неї дані повторюються.\n\nПриклад: у таблиці оцінок викладач залежить тільки від предмета, тому його "
              "виносять в окрему таблицю."},
             {"title": "Важливо", "md": "- **Лабораторна 3**: здати до п’ятниці"},
             {"title": "Терміни", "md": "- **Часткова залежність**: стовпець залежить від частини складеного ключа"},
             {"title": "Формули", "md": "- $A \\to B, B \\to C \\Rightarrow A \\to C$ \ue000: транзитивна залежність"},
             {"title": "Питання для повторення", "md": "- **Чим 3НФ відрізняється від 2НФ?** Немає транзитивних залежностей"}]}}
TEXT = {"stage": "text", "subject": "Бази даних", "secs": 5460, "doc": {"id": "3", "title": "Бази даних: ключі", "sections": []},
        "lines": [{"id": 1, "t": 0, "fixed": False, "text": "Добрий день. Сьогодні говоримо про ключі: первинний, зовнішній і складений."},
                  {"id": 2, "t": 68, "fixed": True, "text": "Первинний ключ однозначно визначає рядок таблиці. Двох однакових значень у ньому бути не може."},
                  {"id": 3, "t": 3725, "fixed": False, "text": "На наступній парі розберемо нормальні форми."}]}
SCREENS = {
    "before": BEFORE,
    "live": LIVE,
    "silence": {**LIVE, "silent": 2, "lines": [{"t": 2408, "text": "Зараз покажу це на прикладі."}]},
    "recording": {**LIVE, "secs": 65, "done": 0, "about": [], "aboutSpan": None, "lines": []},
    "paused": {**LIVE, "paused": True, "done": 0, "about": [], "aboutSpan": None, "lines": [],
               "note": phrase("Звука не было {n} минут, поэтому запись сама встала на паузу", n=SILENCE_STOP)},
    "all": {"stage": "all"},
    "writing": {"stage": "writing", "subject": "Бази даних", "secs": 5692, "job": "5", "now": "Терміни", "progress": .7, "offline": False,
                "parts": "Теми, Важливо, Терміни, Формули, Питання для повторення", "doc": {"id": "5", "title": "", "sections": []}},
    "ready": READY,
    "saved": {**READY, "saved": True},
    "text": TEXT,
    "save_error": {**READY, "error": phrase("Папки «{folder}» нет: её удалили, перенесли или отключили диск.", folder="Конспекти")},
}
HINTS = [("Що таке зовнішній ключ і навіщо він потрібен?",
          "**Скажи:** Це стовпець, який посилається на ключ іншої таблиці.\n\nВін пов’язує таблиці й не дає послатися на рядок, якого немає."),
         ("Ключ тут складається з двох стовпців. Чи можлива часткова залежність, якщо ключ з одного стовпця?",
          "**Скажи:** Ні. Вона з’являється лише тоді, коли ключ складений.\n\nЧасткова залежність означає, що стовпець залежить від частини ключа. "
          "В одного стовпця частин немає.")]
HINT_MORE = "**Скажи:** Наприклад, в оцінці є номер студента, а його ім’я лежить в іншій таблиці."
NEXT = {"start": "live", "finish": "writing", "transcript": "text", "save": "saved", "folder": "ready", "note": "ready", "back": "before", "silence_ok": "live"}


def main():
    from app import i18n
    from app.ui import webwin
    from app.config import S
    from app.ui.ui_main import theme_vars
    from app.ui.ui_theme import THEMES
    i18n.load()
    state = SimpleNamespace(rec=0.0, hints=0, small=False, size=None)

    class Demo(webwin.PageBridge):
        def listen_ui(self, action, value=None):
            if action in NEXT:
                win.send("pair", SCREENS[NEXT[action]])
            elif action in ("pause", "resume"):
                win.send("pair", {"paused": action == "pause", "silent": 0})
            elif action == "copy":
                win.send("pair", {"copied": True})
            elif action in ("fix_text", "restore_text"):
                new = {"text": value[2], "fixed": True} if action == "fix_text" else {"fixed": False}
                win.send("pair", {"lines": [{**x, **new} if x["id"] == value[1] else x for x in TEXT["lines"]], "edited": {"id": value[1], "ok": True}})
            elif action == "subject" and value:
                win.send("pair", {"subject": value})
            elif action == "quit":
                win.destroy()

        def listen(self):
            if state.rec:
                state.rec = 0.0
                win.send("rec", {"on": False})
                q, a = HINTS[state.hints % len(HINTS)]
                state.hints += 1
                win.send("begin", {"id": state.hints, "question": q, "src": "f7", "tab": "listen"})
                win.send("finish", {"id": state.hints, "md": a, "quick": True})
            else:
                state.rec = time.time()

        def ask_hint(self, card, text):
            state.hints += 1
            win.send("begin", {"id": state.hints, "question": text, "src": "hint", "tab": "listen"})
            win.send("finish", {"id": state.hints, "md": HINT_MORE, "quick": True})

        def quick(self, kind, card=None):
            self.ask_hint(card, kind)

        def listen_cancel(self):
            state.rec = 0.0
            win.send("rec", {"on": False})

        def toggle_compact(self):
            x, y, r, b = win.rect()
            state.small = not state.small
            state.size = (r - x, b - y) if state.small else state.size
            win.send("compact", {"on": state.small})
            win.set_rect(x, y, state.size[0], int(68 * win.scale()) if state.small else state.size[1])

        def hide(self):
            win.destroy()

        def quit(self):
            win.destroy()

    class Window(webwin.PageWindow):
        page, title, size = "index.html", webwin.TITLE, (480, 732)
        bridge = Demo

        def on_ready(self):
            theme = THEMES[S.theme] if S.theme in THEMES else next(iter(THEMES.values()))
            self.send("init", {"i18n": i18n.page_payload(), "theme": {"vars": theme_vars(theme)}, "fs": 15, "alpha": 1, "text_input": True,
                               "compact": False, "mode": {"name": "Claude Sonnet", "ok": True},
                               "hotkeys": {"listen": "F7", "talk": "F8", "region": "F10", "toggle": "F9"}})
            self.send("status", {"state": "idle", "step": None, "text": ""})
            self.send("pair", SCREENS[sys.argv[1] if len(sys.argv) > 1 else "before"])
            self.mark_ready()
            self.win.run_js("setTab('listen'); setSect('pair')")

    def levels():
        import random
        while not win.closed:
            if state.rec:
                s = int(time.time() - state.rec)
                win.send("rec", {"on": True, "time": f"{s // 60}:{s % 60:02d}", "level": random.random() ** 1.5}, key="rec")
            time.sleep(.09)

    win = Window(SimpleNamespace(ui_q=queue.Queue(), guard=None))
    threading.Thread(target=levels, daemon=True).start()
    win.webview.start(gui="edgechromium", private_mode=True, debug=False)


if __name__ == "__main__":
    main()
