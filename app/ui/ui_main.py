# -*- coding: utf-8 -*-
"""Главное окно оверлея: интерфейс — на движке Edge (app/web, app/ui/webwin.py), логика — здесь.

Потоки: главный поток — цикл окна pywebview; поток «logic» — эта логика + служебные окна Tk (настройки, выделение
куска экрана; корень Tk скрыт). Все остальные потоки общаются с логикой только через очередь ui_q (_poll каждые 30 мс),
окно получает события через self.web.send(...)."""

import base64
import io
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk

from ..system import winsys
from ..speech.audio import QUIET_END, Listener, SystemAudio, prepare_audio, level_fraction, save_wav
from ..ai.claude import ClaudeSession, cli_ask, api_ask, explain_error, find_claude, is_login_error
from ..config import S, WORKDIR, HERE, LAST_F7_WAV, load_api_key
from ..system.hotkeys import HotkeyManager, display as key_display, ACTIONS as HK_ACTIONS, current_binds, move_binds
from ..materials import Materials, extract_material, material_terms
from ..ai.prompts import system_prompt, listen_prompt, analyze_prompt, HINT_FOLLOWUP, MATERIALS_INTRO, FILE_IMAGE_RULE
from ..system.screen import grab_ahead, grab_screen, encode_image
from ..speech import live, stt
from ..speech.services import router
from ..ai import ai_models, antigravity, providers
from ..ai.recall import Recall
from .. import commands
from .. import history
from .. import i18n
from .. import notes
from ..db import memory
from ..textfmt import last_code_block, split_wake, is_junk, thousands
from .ui_pair import PairControl
from .ui_theme import T, init_fonts, apply_theme
from ..phrase import join, phrase

BRAND = "Senior Pomidor"
CSS_KEYS = {"BG": "bg", "BG2": "bg2", "BG3": "bg3", "BG4": "bg4", "FG": "fg", "MUTED": "muted", "FAINT": "faint",
            "ACCENT": "accent", "ACCENT2": "accent2", "CODE_BG": "code-bg", "CODE_FG": "code-fg",
            "ERR": "err", "OK": "ok", "WARN": "warn", "INFO": "info", "BORDER": "border", "SEL": "sel",
            "PURPLE": "purple", "TEAL": "teal", "REC": "rec", "Q_BG": "qbg"}
# кнопки под ответом → что уходит Claude (всё, что читает модель, — на английском; язык ответа — прежний)
QUICK = {"Короче": "Say the same thing shorter, in one or two sentences.",
         "Подробнее": "Explain in more detail, step by step.",
         "Объясни проще": "Explain it more simply, as if I have only just started learning the topic.",
         "Пример": "Give a clear example."}
RESTARTS = {"wizard": ["--wizard", "--from-overlay"], "settings": ["--settings"]}      # перезапуск: что открыть
QUICK_LANGUAGE = " Keep the language of your previous answer."


def theme_vars(theme):
    out = {css: theme[k] for k, css in CSS_KEYS.items()}
    dark = theme.get("DARK_TITLE")
    out["on-accent"] = theme["ON_ACCENT"]
    fg, muted = ([int(theme[k][i:i + 2], 16) for i in (1, 3, 5)] for k in ("FG", "MUTED"))
    out["ic"] = "#" + "".join(f"{round(a * .7 + b * .3):02x}" for a, b in zip(fg, muted))     # значки и пояснения
    ink = "255,255,255" if dark else "24,27,34"        # заливки кнопок и карточек поверх полупрозрачного фона
    out.update({"well": "rgba(15,17,20,.5)" if dark else "rgba(24,27,34,.07)",
                "well2": "rgba(15,17,20,.35)" if dark else "rgba(24,27,34,.05)",
                "fill": f"rgba({ink},.14)" if dark else f"rgba({ink},.09)",
                "fill-on": f"rgba({ink},.18)" if dark else "rgba(255,255,255,.9)",
                "fill-low": f"rgba({ink},.1)" if dark else f"rgba({ink},.055)",
                "line": f"rgba({ink},.12)", "scrim": "rgba(15,17,20,.4)" if dark else "rgba(24,27,34,.25)"})
    return out

SHOT_WAIT = 5       # снимок экрана, сделанный заранее, не готов дольше — вопрос уйдёт без него, с
PREVIEW = 160       # сколько последних знаков услышанного показать в полоске записи


def data_url(img, side, quality=82):
    from PIL import Image
    im = img.copy()
    im.thumbnail((side, side), Image.LANCZOS)
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def mat_icon(title):
    t = title.lower()
    if t.endswith(".pdf"):
        return "file"
    if t.endswith((".doc", ".docx", ".rtf")):
        return "file"
    if t.endswith((".ppt", ".pptx")):
        return "slides"
    if t.endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")):
        return "image"
    return "paste"


class App:
    def __init__(self, inst=None, web=None):
        self.inst = inst
        self.ui_q = queue.Queue()
        self.audio_q = queue.Queue()

        self.history = []
        self.talk = []                          # [(вопрос, ответ)] этого чата — для другой модели, если её сменили посреди чата
        self.rid = 0
        self.ans_no = 0
        self.busy = False
        self.cancel_ev = None
        self.cur_question = ""
        self.cur_answer = ""
        self.last_answer = ""
        self.dirty = False
        self.last_render = 0.0
        self.followup_until = 0.0
        self.forced_until = 0.0
        self.ready = False
        self.fatal = False
        self.visible = True
        self.compact = bool(S.compact)
        self.click_through = False              # клики сквозь окно; после перезапуска всегда выключено
        self.chat_id = new_chat_id()
        self.carry = ""                         # переписка открытого старого чата — уйдёт со следующим вопросом
        self.sys_paused = False                 # «Пауза» на вкладке «Слушать»
        self.expanded_for_answer = False
        self.mic_on = False
        self.stt_on = False
        self.state = ("loading", "Запуск…")
        self.math_cache = {}                    # (для совместимости с окном настроек)
        self.error_hint = ""
        self.pending_shot = None
        self.shots = {}                         # номер ответа → скриншот (для увеличения по щелчку)
        self.next_source = "voice"
        self.next_icon = None
        self._status_last = None
        self._rec_shown = False
        self._quitting = False

        # вопросы со звука компьютера (F7)
        self.models = stt.Models()
        self.listen_pause = threading.Event()  # пока пишем/распознаём вопрос — фразы с микрофона не распознаём
        self.sysaudio = None
        self.listen_tr = None
        self.listen_session = None
        self.rec = None                         # идёт запись: {"id", "t0", "press"}
        self.listen_jobs = {}                   # id → задание, которое дослушиваем или распознаём
        self.listen_seq = 0
        self.listen_model_state = ("loading", "")
        self.mic_model_info = ""
        self.download_info = ""
        self.via_listen = False
        self.cur_is_listen = False
        self.pair = PairControl(self)           # запись пары (app/ui/ui_pair.py)
        self.cur_moment = (None, None)          # на каком месте пары задан вопрос
        self.note = None                        # готовый конспект на экране «Конспект готов» (app/notes.py)
        self.note_path = ""                     # куда он сохранён
        self.note_saving = False
        self.hints = {}                         # номер подсказки → [услышанный вопрос, подсказка, номер в истории] — для уточнений
        self._sys_announced = False
        self._sys_err_shown = False
        self.last_f7_audio = None
        self.f7_told = None                     # вопрос F7, о времени которого ещё не записано в журнал (_f7_times)

        self.client = None
        self.cli = None
        self.agy = None                         # путь к agy: отвечает Antigravity
        self.ask_session = None                 # его постоянный разговор в «Спросить»
        self.via_ask = False
        self.provider = None
        self.session_id = None
        self.session_gen = 0
        self.proc = None
        self.shot_no = 0
        self.materials = Materials()
        self.recall = Recall()                  # «Мои пары»: отвечать по записанным парам
        self.api_system = ""
        self.attach_busy = 0
        self.settings_win = None
        self.welcome_win = None
        self.tray = None
        self.listener = None
        self.transcriber = None
        self.root = None
        self.guard = None
        self._logic_ready = threading.Event()

        if web is None:
            from .webwin import WebWindow
            web = WebWindow(self)
        self.web = web

    @property
    def connected(self):
        """Есть кому отвечать."""
        return bool(self.cli or self.agy or self.client or self.provider)

    @property
    def remembers(self):
        """Тот, кто отвечает, сам помнит разговор: переписку с каждым вопросом не шлём."""
        return bool(self.cli or self.agy)

    # ------------------------------------------------------------ запуск
    def run(self):
        """Логика — в своём потоке, окно — в главном (так требует движок окна)."""
        threading.Thread(target=self._logic_main, daemon=True, name="logic").start()
        self._logic_ready.wait(30)
        try:
            self.web.start()
        finally:
            self._quit()

    def _logic_main(self):
        try:
            self._setup()
        except Exception:
            import traceback
            print("[ошибка] запуск:\n" + traceback.format_exc())
            self._logic_ready.set()
            raise
        self._logic_ready.set()
        self.root.mainloop()

    def _setup(self):
        """Всё, что раньше было в __init__: служебный корень Tk, невидимость, звук, распознавание, клавиши."""
        r = self.root = tk.Tk()
        r.withdraw()          # корень Tk не показывается: он нужен только для окон настроек и выделения куска экрана
        r.title(BRAND)
        init_fonts(r)
        r.report_callback_exception = self._tk_error
        # Невидимость на демонстрации экрана: хук защищает каждое новое окно программы в момент создания —
        # и главное окно (его создаёт поток окна уже после этого), и окна настроек, и окна выбора файлов
        from .webwin import is_own_window
        self.guard = winsys.CaptureGuard(enabled=S.protect)
        self.guard.tool_check = is_own_window
        self.guard.install()

        history.import_old()
        backend_ok, problem = self._init_backend()
        self._write_prompts()
        print("[запуск] режим:", self._mode_name() if backend_ok else "не настроен")
        if not backend_ok:
            self._write([(problem, ("err",))])
        self._warm_ask()
        if S.load_error:
            self._write([(join(" ", ["⚠", S.load_error]), ("err",))])
        if self.materials.items:
            print("[материалы] с прошлого раза:", self.materials.summary())

        self.transcriber = stt.Transcriber(self.audio_q, self.ui_q, self.models, self.listen_pause)
        self.transcriber.start()
        self.listener = Listener(self.audio_q, self.ui_q)
        self.listener.start()
        self.listen_tr = stt.ListenTranscriber(self.ui_q, self.models)
        self.listen_tr.hotwords = self._hotwords()
        self.listen_tr.start()
        self.pair.start_stt()
        self.sysaudio = SystemAudio(self.ui_q)
        self.sysaudio.start()
        self.hk = HotkeyManager(lambda ev: self.ui_q.put((ev,)), esc_active=lambda: self.rec is not None)
        self.hk.start(self._hotkey_actions())
        if S.tray:
            self._start_tray()
        S.on_change(lambda changed: self.ui_q.put(("settings_changed", changed)))
        r.after(30, self._poll)
        r.after(1500, self._refresh_shield)

    def web_ready(self):
        """Страница окна загрузилась (или перезагрузилась): всё состояние — заново."""
        w = self.web
        w.send("init", self._init_payload(), key="init")
        self._place_window()
        if self.compact:
            self._apply_compact()
        self._update_mat_bar()
        self._send_classes()
        self._status_last = None
        self._refresh_status()
        self._shield_last = None
        self._refresh_shield(again=False)
        if self.pending_shot is not None:
            self.set_pending_shot(self.pending_shot)
        self._send_listen_state()
        self.pair.page_ready()
        self._send_past()
        w.mark_ready()
        if not S.welcome_seen:
            self.open_welcome()

    def _init_payload(self):
        return {"brand": BRAND, "i18n": i18n.page_payload(),
                "theme": self._theme_payload(), "fs": int(S.text_px), "hotkeys": self._hotkey_labels(),
                "mode": self._mode_payload(), "protect": bool(S.protect), "math": bool(S.math_render),
                "alpha": float(S.alpha), "ghost": bool(S.ghost), "ghost_fade": float(S.ghost_fade), "text_input": bool(S.text_input),
                "compact": self.compact and not self.expanded_for_answer, "click_through": self.click_through}

    @staticmethod
    def _theme_payload():
        return {"name": S.theme, "vars": theme_vars(T)}

    @staticmethod
    def _hotkey_labels():
        return {"listen": key_display(S.hotkey_listen), "talk": key_display(S.hotkey_talk),
                "toggle": key_display(S.hotkey_toggle), "region": key_display(S.hotkey_region),
                "type": key_display(S.hotkey_type), "click": key_display(S.hotkey_click)}

    def _mode_payload(self):
        ok = self.connected
        return {"name": self._short_mode() if ok else "не настроено", "ok": ok}

    def _short_mode(self):
        if self.provider:
            return f"{self.provider['title'].split(' (')[0].split(' —')[0]} · {self.provider['model']}"
        if self.agy:
            name = (antigravity.known_models()[1] or {}).get(S.agy_model, (S.agy_model,))[0]
            return f"Antigravity · {name}" if name else "Antigravity"
        if self.cli:
            return f"Claude {str(S.cli_model).capitalize()}"
        name = str(S.api_model).replace("claude-", "").split("-")
        return "Claude " + (name[0].capitalize() + " " + ".".join(name[1:])).strip()

    def _tk_error(self, exc, val, tb):
        import traceback
        print("[ошибка окна]\n" + "".join(traceback.format_exception(exc, val, tb)))
        try:
            self._write([(phrase("Внутренняя ошибка: {err}. Подробности — в журнале (настройки → «Система» → "
                                 "«Открыть журнал»).",
                                 err=val), ("err",))])
        except Exception:
            pass

    # ------------------------------------------------------------ окно: положение, размер, компактный режим
    def initial_rect(self):
        """Положение для создания окна (в логических пикселях: движок окна сам умножит на масштаб экрана)."""
        try:
            sc = ctypes_dpi() / 96.0
        except Exception:
            sc = 1.0
        x, y, w, h = self._wanted_rect()
        if self.compact:
            h = int(HEAD_PX() * sc)
        return int(x / sc), int(y / sc), int(w / sc), int(h / sc)

    def _wanted_rect(self):
        from .webwin import WIN_W, WIN_H
        sw, sh = screen_size()
        sc = ctypes_dpi() / 96.0
        w = int(S.width or WIN_W * sc)
        h = int(S.height or min(WIN_H * sc, sh * 0.88))
        x = S.pos_x if S.pos_x is not None else sw - w - 24
        y = S.pos_y if S.pos_y is not None else 40
        # положение могло остаться от второго монитора, которого больше нет — проверяем, что окно видно
        vx, vy, vw, vh = virtual_screen()
        if not (vx - w + 80 <= x <= vx + vw - 80 and vy <= y <= vy + vh - 60):
            x, y = sw - w - 24, 40
        return int(x), int(y), w, h

    def _place_window(self):
        x, y, w, h = self._wanted_rect()
        self._full_h = h
        if self.compact and not self.expanded_for_answer:
            h = self._head_h()
        self.web.set_rect(x, y, w, h)

    def _head_h(self):
        return int(round(HEAD_PX() * self.web.scale()))

    def window_height(self):
        rc = self.web.rect()
        return (rc[3] - rc[1]) if rc else int(S.height or 600)

    def _save_geometry(self):
        """Положение и размер запоминаются между запусками."""
        rc = self.web.rect()
        if not rc or not S.remember_geometry:
            return
        x, y, r, b = rc
        vals = {"pos_x": x, "pos_y": y, "width": r - x}
        if not self.compact or self.expanded_for_answer:
            vals["height"] = b - y
            self._full_h = b - y
        S.update(**vals)

    def _geometry_matches(self):
        rc = self.web.rect()
        if not rc or S.pos_x is None or S.pos_y is None:
            return False
        x, y, r, b = rc
        same = (x, y, r - x) == (S.pos_x, S.pos_y, int(S.width))
        if not self.compact or self.expanded_for_answer:
            same = same and (not S.height or b - y == int(S.height))
        return same

    def toggle_compact(self):
        if self.compact:
            self.expanded_for_answer = not self.expanded_for_answer   # развернуть на время / свернуть обратно
            self._apply_compact()
            return
        S.update(compact=True)

    def _apply_compact(self):
        """Компактный режим: только заголовок со статусом; при ответе окно разворачивается само."""
        small = self.compact and not self.expanded_for_answer
        rc = self.web.rect()
        if rc:
            x, y, r, b = rc
            if small:
                if b - y > self._head_h() + 20:
                    self._full_h = b - y
                self.web.set_rect(x, y, r - x, self._head_h())
            else:
                self.web.set_rect(x, y, r - x, max(220, int(getattr(self, "_full_h", 0) or self._wanted_rect()[3])))
        self.web.send("compact", {"on": small}, key="compact")
        self._update_mat_bar()

    def _expand_for_answer(self):
        if self.compact and not self.expanded_for_answer:
            self.expanded_for_answer = True
            self._apply_compact()

    # ------------------------------------------------------------ вывод в окно
    def _write(self, segments, at_end=True):
        """Служебные строки в ленту: [(текст, (тег,…)), …] — теги err/errhint/meta определяют вид."""
        for text, tags in segments:
            text = (text or "").strip()
            if not text:
                continue
            kind = "err" if "err" in tags else "hint" if "errhint" in tags else ""
            self.web.send("sys", {"text": text, "kind": kind})

    def heard(self, text, kind="", sticky=False):
        self.web.send("heard", {"text": text, "kind": kind, "sticky": sticky}, key="heard")

    def toast(self, text, icon="check"):
        self.web.send("toast", {"text": text, "icon": icon})

    def _init_backend(self):
        self.client = self.cli = self.provider = self.agy = None
        if S.backend == "antigravity":
            self.agy = antigravity.find_agy()
            return bool(self.agy), "" if self.agy else antigravity.ERRORS["missing"]
        if S.backend == "provider":
            cfg = providers.current()
            bad = providers.problem(cfg)
            if bad:
                return False, bad
            self.provider = cfg
            return True, ""
        if S.backend == "api":
            key = load_api_key()
            if not key:
                return False, ("Нет API-ключа Anthropic. Впиши его: настройки → «Модели ИИ», или переключись "
                               "на подписку (Claude Code).")
            try:
                import anthropic
                self.client = anthropic.Anthropic(api_key=key)
            except Exception as e:
                return False, phrase("Не удалось подключиться через API-ключ: {err}", err=e)
            return True, ""
        self.cli = find_claude()
        if not self.cli:
            return False, ("Не найден Claude Code — через него оверлей работает по твоей подписке. "
                           "Открой мастер: настройки → «Система» → «Проверить и починить» — он установит Claude Code и поможет войти.")
        os.makedirs(os.path.join(WORKDIR, "shots"), exist_ok=True)
        return True, ""

    def _mode_name(self):
        if self.provider:
            return f"{self.provider['title'].split(' (')[0].split(' —')[0]} · {self.provider['model']}"
        if self.agy:
            return "Antigravity (аккаунт Google)"
        return "подписка (Claude Code)" if self.cli else "API-ключ Anthropic"

    def _write_prompts(self):
        """Инструкции для Claude (обычный режим и F7) — вместе с материалами пользователя, если они есть."""
        mats, _ = self.materials.full_text()
        extra = MATERIALS_INTRO.format(text=mats) if mats else ""
        main = system_prompt()
        self.api_system = main + extra  # для режима API
        self.api_listen_system = listen_prompt() + extra  # F7 в режиме API — тоже «Скажи:»
        if S.cli_image_mode == "file":
            main += FILE_IMAGE_RULE
        os.makedirs(WORKDIR, exist_ok=True)
        with open(os.path.join(WORKDIR, "system_prompt.txt"), "w", encoding="utf-8") as f:
            f.write(main + extra)
        with open(os.path.join(WORKDIR, "listen_prompt.txt"), "w", encoding="utf-8") as f:
            f.write(listen_prompt() + extra)

    def _render_answer(self, final=False):
        self.web.send("answer", {"id": self.ans_no, "md": self.cur_answer, "final": final}, key=f"ans{self.ans_no}")
        self.dirty = False
        self.last_render = time.time()

    def _to_clipboard(self, text):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update()   # чтобы буфер сразу видели другие программы
        except tk.TclError as e:
            print("[буфер] не удалось скопировать:", e)
            return False
        return True

    def _copy_text(self, text, what):
        if self._to_clipboard(text):
            self.toast(phrase("Скопировано: {what}", what=phrase(what)), "copy")

    def _begin_exchange(self, question, img=None, region=False, src="voice", listen=False):
        self.ans_no += 1
        meta = ("кусок экрана" if region else "со скриншотом") if img is not None else ("" if listen else "без скриншота")
        thumb = None
        if img is not None:
            try:
                thumb = data_url(img, 240, 75)
                self.shots[self.ans_no] = img
                for k in sorted(self.shots)[:-20]:
                    self.shots.pop(k, None)
            except Exception as e:
                print("[окно] миниатюра:", e)
        self.web.send("begin", {"id": self.ans_no, "question": question, "src": src, "meta": meta, "thumb": thumb,
                                "tab": "listen" if self.cur_source in history.LISTEN_KINDS else "ask", "t": time.strftime("%H:%M")})
        self.cur_question, self.cur_answer = question, ""
        if self.cur_source in history.LISTEN_KINDS:
            self.hints[self.ans_no] = [question, "", None]

    def shot_preview(self, sid):
        img = self.shots.get(sid)
        return data_url(img, 1600, 88) if img is not None else None

    # ------------------------------------------------------------ строка состояния
    def set_state(self, state, msg):
        self.state = (state, msg)
        self._refresh_status()

    def _refresh_status(self):
        state, msg = self.state
        step = None
        stages = {j.get("stage") for j in self.listen_jobs.values()}
        if self.rec:
            step, msg = "hear", "Запись вопроса со звука компьютера"
        elif "tail" in stages:
            step, msg = "hear", "Дослушиваю секунду…"
        elif "stt" in stages:
            step, msg = "stt", ("Распознаю вопрос…" if self.listen_model_state[0] == "ready" else
                                "Распознаю вопрос… (точная модель ещё загружается)")
        elif self.busy:
            step = "answer" if state == "answer" else "think"
        elif self.mic_on:
            step, msg = "hear", "Слышу…"
        elif self.stt_on:
            step, msg = "stt", "Распознаю команду…"
        payload = {"step": step, "text": msg, "state": state}
        if payload != self._status_last:
            self._status_last = payload
            self.web.send("status", payload, key="status")

    def _refresh_rec(self):
        stages = {j.get("stage") for j in self.listen_jobs.values()}
        if self.rec:
            el = int(time.time() - self.rec["press"])
            lvl = self._listen_level()
            say = self.rec["live"].preview if self.rec["live"] else ""
            self.web.send("rec", {"on": True, "time": f"{el // 60}:{el % 60:02d}", "level": lvl, "say": say[-PREVIEW:]}, key="rec")
            self._rec_shown = True
        elif "tail" in stages:
            lvl = self._listen_level()
            say = next((j["live"].preview for j in self.listen_jobs.values() if j["stage"] == "tail" and j["live"]), "")
            self.web.send("rec", {"on": True, "tail": True, "time": "", "level": lvl, "say": say[-PREVIEW:]}, key="rec")
            self._rec_shown = True
        elif self._rec_shown:
            self._rec_shown = False
            self.web.send("rec", {"on": False}, key="rec")

    def _listen_level(self):
        if S.listen_source == "mic":
            return level_fraction(self.listener.level) if self.listener else 0.0
        return level_fraction(self.sysaudio.level(0.15)) if self.sysaudio else 0.0

    def _idle(self):
        if not self.ready or self.fatal:
            return
        now = time.time()
        if now < self.forced_until:
            self.set_state("await", phrase("Слушаю вопрос… ({n} с)", n=int(self.forced_until - now) + 1))
        elif now < self.followup_until:
            self.set_state("followup", phrase("Можно дополнить без «Клод» ({n} с)",
                                              n=int(self.followup_until - now) + 1))
        elif self.download_info:
            self.set_state("download", phrase("Качаю модель распознавания: {info}", info=self.download_info))
        elif self.error_hint:
            self.set_state("error", self.error_hint)
        else:
            self.set_state("idle", phrase("Жду «Клод, …» или {key}", key=key_display(S.hotkey_listen)))

    # ------------------------------------------------------------ главный цикл
    def _poll(self):
        try:
            while True:
                self._handle(self.ui_q.get_nowait())
        except queue.Empty:
            pass
        except Exception as e:
            import traceback
            print("[ошибка] обработка события:\n" + traceback.format_exc())
            self._write([(phrase("Внутренняя ошибка: {err}", err=e), ("err",))])
        if self.dirty and time.time() - self.last_render > 0.06:
            self._render_answer()
        if self.rec and time.time() - self.rec["press"] > S.listen_max_seconds:
            self.listen_finish()
        if not self.busy and self.ready:
            self._idle()
        else:
            self._refresh_status()
        now = time.time()
        if now - getattr(self, "_rec_tick", 0) > 0.06:
            self._rec_tick = now
            self._refresh_rec()
        if now - getattr(self, "_slow_tick", 0) > 0.25:
            self._slow_tick = now
            self.web.unminimize()
            self._check_hover()
        self.root.after(30, self._poll)

    def _check_hover(self):
        """Над окном ли мышка (для призрачного режима). Спрашиваем Windows: событиям страницы о том, что мышка ушла,
        верить нельзя — движок окна их не присылает."""
        rc = self.web.rect()
        if not rc:
            return
        x, y = cursor_xy()
        inside = rc[0] <= x < rc[2] and rc[1] <= y < rc[3]
        if inside != getattr(self, "_hover", None):
            self._hover = inside
            self.web.send("hover", {"on": inside}, key="hover")

    def _handle(self, msg):
        kind = msg[0]
        if kind == "status":
            self.set_state(msg[1], msg[2])
        elif kind == "ready":
            self.ready = True
            self.fatal = False
            self._idle()
        elif kind == "fatal":
            self.fatal = True
            self.set_state("error", "Ошибка — подробности в окне")
            self._write([(msg[1], ("err",))])
        elif kind == "mic_error":
            self.error_hint = "Микрофон не работает — настройки → «Распознавание речи»"
            self._write([(phrase("Микрофон: {err} Вопросы со звука компьютера работают и без микрофона.", err=msg[1]), ("err",))])
        elif kind == "mic":
            self.mic_on = msg[1]
            self._refresh_status()
        elif kind == "stt":
            self.stt_on = msg[1]
            self._refresh_status()
        elif kind == "heard":
            self.on_heard(msg[1])
        elif kind == "delta":
            if msg[1] == self.rid and self.busy:
                if not self.cur_answer:
                    self.set_state("answer", "Отвечаю…")
                    self._f7_times(time.time())
                self.cur_answer += msg[2]
                self.dirty = True
        elif kind == "done":
            if msg[1] == self.rid and self.busy:
                self._finish(error=None)
        elif kind == "error":
            if msg[1] == self.rid and self.busy:
                self._finish(error=msg[2])
        elif kind == "interrupted":
            if msg[1] == self.rid and self.busy:
                self._finish(note="Прервано: поменялись материалы или настройки — спроси ещё раз.")
        elif kind == "session":
            if msg[1] == self.session_gen:
                self.session_id = msg[2]
        elif self.welcome_win is not None and kind in ("listen", "talk", "region", "toggle") \
                and self.welcome_win.on_key(kind):
            pass                                # окно знакомства: клавиши пробуют, а не выполняют
        elif kind in ("ptt", "talk"):
            self.forced_until = time.time() + 10
            self._idle()
        elif kind.startswith("move_"):
            self.move_window(kind[5:])
        elif kind == "click":
            self.set_click_through(not self.click_through)
        elif kind == "listen":
            self.listen_key()
        elif kind == "region":
            self.pick_region()
        elif kind == "type":
            self.focus_entry(force=True)
        elif kind == "listen_cancel":
            self.listen_cancel()
        elif kind == "listen_text":
            self.on_listen_text(*msg[1:])
        elif kind == "live_end":
            self.on_live_end(msg[1])
        elif kind == "listen_model":
            self.on_listen_model(msg[1], msg[2])
        elif kind == "stt_notice":     # облачный сервис выключился или распознаёт компьютер
            self._write([(msg[1], ("meta",))])
        elif kind == "mic_model":
            self.on_mic_model(msg[1], msg[2])
        elif kind == "sys_audio":
            self.on_sys_audio()
        elif kind == "mat_status":
            self.heard(msg[1], sticky=True)
        elif kind == "mat_add":
            self.materials.add(msg[1], msg[2], msg[3])
            self._write([(phrase("Материал добавлен: {title} ({kind}, {n} знаков)",
                                 title=msg[1], kind=msg[3], n=thousands(len(msg[2]))), ("meta",))])
        elif kind == "mat_err":
            self._write([(phrase("{name}: {err}", name=msg[1], err=msg[2]), ("err",))])
        elif kind == "mat_done":
            self.attach_busy = max(0, self.attach_busy - 1)
            self.heard("")
            if msg[1]:
                self._apply_materials(analyze=True)
        elif kind == "toggle":
            self.toggle()
        elif kind == "show":
            self.show()
        elif kind == "settings_changed":
            self._on_settings(msg[1])
        elif kind == "tray":
            {"toggle": self.toggle, "settings": self.open_settings, "wizard": self.open_wizard,
             "quit": self.leave}.get(msg[1], lambda: None)()
        elif kind == "call":   # выполнить функцию в потоке логики (окно, настройки, проверки)
            msg[1]()
        elif kind == "quit":   # мастер попросил закрыться на время настройки
            self.leave()

    # ------------------------------------------------------------ голосовые команды
    def on_heard(self, text):
        text = (text or "").strip()
        if not text or is_junk(text):
            return
        now = time.time()
        body = split_wake(text)
        if body is None:
            if now < self.forced_until or now < self.followup_until:
                body = text
            else:
                self.heard(phrase("Не мне: {text}", text=text), "notme")
                print(f"[микрофон] фраза без «Клод» ({len(text.split())} слов) — не мне")  # чужую речь не пишем
                return
        print(f"[микрофон] команда: {text}")
        self.heard(phrase("Услышал: {text}", text=text))
        self.forced_until = 0.0
        self.followup_until = 0.0
        self.command(body.strip(" ,.:;!?-—…"))

    def command(self, body):
        """Выполнить команду (слова команд — app/commands.py) или задать вопрос."""
        action, rest = commands.parse(body, i18n.command_language())
        if action == "listen":              # просто «Клод» — ждём вопрос следующей фразой
            self.forced_until = time.time() + 8
            self._idle()
        elif action == "ask":
            self.ask(rest, screen=S.screen_question)
        elif action == "new_chat":
            self.reset()
            if rest:
                self.ask(rest)
        elif action == "no_screen":
            if rest:
                self.ask(rest, screen=False)
        else:
            {"paste": self.paste_material, "clear_materials": self.clear_materials, "cancel": self.cancel,
             "hide": self.hide, "show": self.show, "copy": self.copy, "copy_code": lambda: self.copy(code_only=True),
             "down": lambda: self.web.send("scroll", {"dir": "down"}),
             "up": lambda: self.web.send("scroll", {"dir": "up"})}[action]()

    def quick(self, kind, card=None):
        """Кнопки под ответом: «Короче», «Подробнее», «Объясни проще», «Пример» — уточнение в том же диалоге;
        под подсказкой (card — её номер) ответ приходит туда же, в «Подсказки»."""
        prompt = QUICK.get(kind)
        if not prompt:
            return
        if card in self.hints:
            self.ask_hint(card, kind, prompt)
            return
        self.next_source, self.next_icon = "text", "quick"
        self.ask(kind, screen=False, prompt=prompt + QUICK_LANGUAGE)

    def ask_hint(self, card, text, request=None):
        """Уточнение к подсказке: кнопкой (request — что просить у Claude) или своими словами."""
        text = (text or "").strip()
        if not text or card not in self.hints:
            return
        heard, hint, _ = self.hints[card]
        before = self.ans_no
        self.ask(text, screen=False, listen=True, source="hint", parent=card,
                 prompt=HINT_FOLLOWUP.format(question=heard, hint=hint or "(no answer)", request=request or text))
        if self.ans_no != before:
            self.hints[self.ans_no][0] = heard      # следующее уточнение — всё о том же услышанном вопросе

    # ------------------------------------------------------------ вопрос
    def ask(self, question, screen=True, prompt=None, listen=False, icon="🎧", source=None, parent=None, moment=None,
            shot=None, context=""):
        """shot — снимок экрана, сделанный заранее (grab_ahead); context — что говорили на паре: уходит модели перед вопросом,
        но ни в чате, ни в переписке не остаётся."""
        if self.busy:
            self.cancel(note="Прервано новым вопросом.")
        if not self.connected:
            self._write([("Не настроено подключение к ИИ (см. сообщение выше). Открой мастер: "
                          "настройки → «Система» → «Проверить и починить».\n", ("err",))])
            return
        use_session = bool(listen and self.remembers)
        if self.agy and not listen:
            self._warm_ask()
            if not self.ask_session.turns:      # только что запущен и ничего не помнит
                self.session_gen += 1
                self._resume_talk()
        self.show()
        self._expand_for_answer()
        self.error_hint = ""

        img = encoded = None
        hidden = False
        region = self.pending_shot
        used_region = False
        if screen and region is not None:  # заранее выделенный кусок экрана — вместо всего монитора
            self.set_pending_shot(None)
            img = region.copy()
            side = S.listen_image_side if listen else S.max_image_side
            from PIL import Image
            img.thumbnail((side, side), Image.LANCZOS)
            screen = False
            used_region = True
        if screen:
            self.set_state("think", "Делаю скриншот…")
            xy = cursor_xy()
            hidden = not shot and self._hide_for_capture()
            try:
                if shot:
                    img, encoded = shot.result(SHOT_WAIT)
                else:
                    img = grab_screen(xy, S.listen_image_side if listen else S.max_image_side)
            except Exception as e:
                self._write([(phrase("Не удалось сделать скриншот: {err}", err=e), ("err",))])
            finally:
                self._restore_after_capture(hidden)

        content = []
        plain = prompt or question
        about = found = ""
        if self.recall.on and not listen and prompt is None:
            about, found, nothing = self.recall.look(question, self.session_gen if self.remembers else None,
                                                     self.history[1 - S.max_history_messages:])
            context = about + found + nothing
        text = context + plain
        if self.carry and self.remembers and not (self.agy and listen):     # открыт старый чат: его не помнят — напоминаем переписку
            text = self.carry + "\n\nNew question: " + text
        self.carry = ""
        if img is not None and self.cli and S.cli_image_mode == "file" and not use_session:
            path = self._save_shot(img)
            text = f"Screenshot: {path}\n\nQuestion: {text}"
        elif img is not None:
            b64, media = encoded or encode_image(img)
            content.append({"type": "image", "source": {"type": "base64", "media_type": media, "data": b64}})
        content.append({"type": "text", "text": text})

        if not source:
            source = "f7" if listen and icon == "🎧" else "materials" if icon == "📎" else self.next_source
        src_icon = self.next_icon
        self.next_source, self.next_icon = "voice", None
        self.cur_source = source
        self.cur_parent = parent         # карточка подсказки, к которой это уточнение
        self.cur_moment = moment or self.pair.moment()
        self._begin_exchange(question, img, used_region, src=src_icon or self.cur_source, listen=listen)
        self.ask_t0 = time.time()
        print(f"[вопрос] {self.cur_source}, "
              + ("без скриншота" if img is None else "выделенный кусок экрана" if used_region else
                 ("скриншот — окно не пряталось (оно и так невидимо)" if not hidden else
                  "скриншот — окно на миг пряталось (невидимость недоступна)")))
        self.set_state("think", "Думаю…")
        self.busy = True
        self.rid += 1
        self.cancel_ev = threading.Event()
        self.via_listen = use_session
        self.via_ask = bool(self.agy and not listen)
        self.cur_is_listen = listen
        if use_session:
            self._ensure_listen_session()
            self.listen_session.send(self.rid, content)
        elif self.agy:
            self.ask_session.send(self.rid, content)
        elif self.cli:
            args = (self.ui_q, self.cli, self.rid, content, self.session_id, self.session_gen, self.cancel_ev,
                    lambda p: setattr(self, "proc", p))
            threading.Thread(target=cli_ask, args=args, daemon=True).start()
        elif self.provider:
            messages = self._messages_with(content, plain, listen, about, found)
            system = self.api_listen_system if listen else self.api_system
            model = self.provider["listen_model"] if listen else self.provider["model"]
            threading.Thread(target=providers.provider_ask, args=(self.ui_q, self.provider, self.rid, model, system,
                                                                  messages, self.cancel_ev),
                             daemon=True).start()
        else:
            messages = self._messages_with(content, plain, listen, about, found)
            system = self.api_listen_system if listen else self.api_system
            threading.Thread(target=api_ask, args=(self.ui_q, self.client, self.rid, system,
                                                   messages, self.cancel_ev), daemon=True).start()
        self.sent_at = time.time()

    def _messages_with(self, content, plain, listen, about="", found=""):
        """Новый вопрос — в переписку, без сказанного на паре: следующим вопросам оно не нужно. → сообщения для этого запроса.
        about, found — «Мои пары»: их следующие вопросы (кроме F7) получат снова."""
        self.history.append({"role": "user", "content": [*content[:-1], {"type": "text", "text": plain}]})
        if about or found:
            self.recall.keep(self.history[-1], about, found, self.history)
        messages = self._messages(classes=not listen)
        messages[-1]["content"][-1] = content[-1]
        return messages

    def _save_shot(self, img):
        self.shot_no += 1
        shots = os.path.join(WORKDIR, "shots")
        os.makedirs(shots, exist_ok=True)
        path = os.path.join(shots, f"shot_{int(time.time())}_{self.shot_no}.png")
        img.save(path, "PNG")
        try:  # держим только последние 30 скриншотов
            files = sorted(os.listdir(shots))
            for name in files[:-30]:
                os.remove(os.path.join(shots, name))
        except OSError:
            pass
        return path

    def _in_the_way(self):
        """Окно попадёт на снимок экрана. Обычно его и так нет в захвате — прятать не нужно, ничего не мигает."""
        return self.web.visible and not (self.guard is not None and self.guard.fully_hidden())

    def _hide_for_capture(self):
        if not self._in_the_way():
            return False
        self.web.hide()
        time.sleep(0.2)
        return True

    def _restore_after_capture(self, hidden):
        if hidden:
            self.web.show()

    def _messages(self, classes=True):
        hist = self.history[-S.max_history_messages:]
        while hist and hist[0]["role"] != "user":
            hist = hist[1:]
        extras = self.recall.extras(hist) if classes else {}
        out, seen_images = [], 0
        for n, msg in reversed(list(enumerate(hist))):
            if msg["role"] == "user" and isinstance(msg["content"], list):
                blocks = []
                for blk in msg["content"]:
                    if blk["type"] == "image":
                        seen_images += 1
                        if seen_images > S.keep_last_images:
                            blocks.append({"type": "text", "text": "[an earlier screenshot was here]"})
                            continue
                    blocks.append(blk)
                if n in extras:
                    blocks[-1] = {"type": "text", "text": extras[n] + blocks[-1]["text"]}
                out.append({"role": "user", "content": blocks})
            else:
                out.append(msg)
        return list(reversed(out))

    def _finish(self, error=None, note=None):
        """Закрывает текущий обмен и поддерживает историю в порядке user/assistant."""
        self.busy = False
        self._f7_times()
        if self.cancel_ev:
            self.cancel_ev.set()
        if self.via_listen and note and self.listen_session:
            self.listen_session.interrupt()
        if self.via_ask and note and self.ask_session:
            self.ask_session.interrupt()
        self.via_listen = self.via_ask = False
        was_listen, self.cur_is_listen = self.cur_is_listen, False
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.kill()
            except Exception:
                pass
        self.proc = None
        self.rid += 1  # поздние куски старого ответа игнорируются
        answer = self.cur_answer.strip()
        self.recall.answered(bool(answer) and not error and not note)
        if error and answer and (answer in str(error) or str(error).strip() in answer):
            answer = self.cur_answer = ""   # Claude Code прислал текст ошибки как ответ — не показываем его дважды
        print(f"[ответ] {len(answer)} знаков за {time.time() - getattr(self, 'ask_t0', time.time()):.1f} с"
              + (f", ошибка: {str(error)[:200]}" if error else "") + (f", {note}" if note else ""))
        if answer:
            self.last_answer = self.cur_answer
            self.talk.append((self.cur_question, answer))
            if self.ans_no in self.hints:
                self.hints[self.ans_no][1] = answer
        if not self.remembers:  # Claude Code и Antigravity хранят историю сами
            if answer:
                self.history.append({"role": "assistant", "content": answer + ("\n" + note if note else "")})
            elif self.history and self.history[-1]["role"] == "user":
                self.history.pop()
        hint = ""
        login = False
        if error:
            hint = "" if self.agy else (providers.explain(str(error)) if self.provider else "") or explain_error(error)
            login = bool(self.cli and is_login_error(str(error)))
            print("[claude] ошибка:", error)
            self.error_hint = "Нужно войти в Claude заново" if login else "Ошибка — что делать, написано в окне"
            if login and self.listen_session:   # после нового входа постоянный Claude Code запустится заново
                self.listen_session.stop()
                self.listen_session = None
        self.dirty = False
        self.web.send("finish", {"id": self.ans_no, "md": self.cur_answer, "error": str(error) if error else "",
                                 "hint": hint or "", "note": note or "", "quick": bool(answer and not error),
                                 "fix": bool(error) and not login, "login": login})
        # после ответа на вопрос с компьютера «дополнить без Клод» не включаем: микрофон может слышать колонки
        if not error and not note and S.followup_seconds and not was_listen:
            self.followup_until = time.time() + S.followup_seconds
        self._idle()
        self._save_exchange(answer, error, note)    # последним: ответ виден, даже если база не работает

    def _save_exchange(self, answer, error, note):
        if not S.history_save or not (answer or error) or not self.cur_question:
            return
        parent = self.hints.get(self.cur_parent)
        try:
            number = history.add(self.cur_question, answer + (("\n" + note) if note else ""), kind=self.cur_source,
                                 mode=self._mode_name(), error=str(error or ""), chat=self.chat_id, parent=parent and parent[2],
                                 moment=self.cur_moment)
        except Exception as e:      # что бы ни случилось с базой, программа отвечает дальше
            print("[история] не удалось сохранить:", e)
            return
        if self.ans_no in self.hints:
            self.hints[self.ans_no][2] = number

    # ------------------------------------------------------------ вопросы со звука компьютера (F7)
    def listen_key(self):
        if self.rec:
            self.listen_finish()
        else:
            self.listen_start()

    def listen_start(self):
        sa = self.sysaudio
        if sa is None:
            return
        if self.sys_paused:
            self.listen_toggle()    # нажал F7 на паузе — значит, снова слушаем
        if S.listen_source != "mic":
            if sa.state == "error":
                self._write([(phrase("Звук компьютера: {err}", err=sa.error), ("err",))])
                sa.refresh_if_stale()
                return
            sa.refresh_if_stale()  # переключили наушники/колонки — откроем устройства заново
        now = time.time()
        self.listen_seq += 1
        self.rec = {"id": self.listen_seq, "t0": now - S.listen_pre_seconds, "press": now, "moment": self.pair.moment(),
                    "tail": self.pair.hear(S.listen_pre_seconds)}     # что говорили перед вопросом — распознаётся, пока его слушают
        self.listen_pause.set()
        self._live_start(self.rec)
        self.rec["tried"] = bool(self.rec["live"])
        if self.remembers:
            self._ensure_listen_session()  # Claude прогревается, пока идёт запись
        self.show()
        self._expand_for_answer()
        self._refresh_status()
        self._refresh_rec()

    def listen_finish(self):
        job, self.rec = self.rec, None
        if not job:
            return
        job["press2"] = time.time()
        # снимок — сразу, пока распознаётся вопрос; окно пришлось бы прятать или уже выбран кусок экрана — в ask(), как обычно
        job["screen"] = S.get(ai_models.screen_key())
        job["shot"] = (grab_ahead(cursor_xy(), S.listen_image_side)
                       if job["screen"] and self.pending_shot is None and not self._in_the_way() else None)
        job["t1"] = job["press2"] + S.listen_post_seconds
        job["stage"] = "tail"
        if job["live"]:
            job["live"].finish(job["t1"])
        self.listen_jobs[job["id"]] = job
        self._refresh_status()
        self._listen_wait(job["id"])

    def _listen_wait(self, job_id):
        """Вопрос закончился, когда стало тихо (тишина до нажатия тоже считается); говорят дальше — через listen_post_seconds."""
        job = self.listen_jobs.get(job_id)
        if not job:
            return
        src, now = self.listener if S.listen_source == "mic" else self.sysaudio, time.time()
        if src and now < job["t1"] and src.quiet(job["t0"], now) >= QUIET_END:
            job["t1"] = now - live.TAIL         # весь звук до этого мига уже пришёл — ждать нечего
            if job["live"]:
                job["live"].finish(job["t1"])
        elif now < job["t1"] + live.TAIL:
            self.root.after(30, lambda: self._listen_wait(job_id))
            return
        job["ended"] = now
        self._listen_cut(job_id)

    def listen_toggle(self):
        """«Пауза» / «Продолжить» на вкладке «Слушать»: на паузе звук не хранится даже в памяти. Идёт запись пары —
        устройства остаются открытыми, она берёт звук с них же."""
        if self.rec:
            self.listen_cancel()
        self.sys_paused = not self.sys_paused
        if self.sysaudio and self.pair.live:
            self.sysaudio.paused = self.sys_paused
            self.sysaudio.update_keep()
        elif self.sysaudio:
            if self.sys_paused:
                self.close_sound()
            else:
                self.sysaudio.start()
        self._send_listen_state()

    def close_sound(self):
        self.sysaudio.paused = False
        threading.Thread(target=self.sysaudio.close, daemon=True).start()

    def _send_listen_state(self):
        sa = self.sysaudio
        bad = bool(sa and sa.state == "error" and S.listen_source != "mic")
        self.web.send("listen", {"paused": self.sys_paused, "source": S.listen_source, "error": sa.error if bad else "",
                                 "screen": S.get(ai_models.screen_key())},
                      key="listen")

    def listen_ui(self, action, value=None):
        """Кнопки вкладки «Слушать»: action и value присылает web/pair.js, показать состояние — self.web.send("pair", {…}).
        Запись пары и расшифровка — ui_pair.py, создание конспекта — ui_note.py; здесь — прошлые пары и готовый конспект (note_…, данные
        — app/db/memory.py)."""
        if self.pair.act(action, value):
            return
        if action == "screen":              # кнопка «Снимок экрана» у F7
            return S.update(**{ai_models.screen_key(): value == "1"})
        if action == "note":
            return self.note_open(int(value), make=True)
        if action == "seen":
            return self.pair.note.opened(int(value))
        if action == "cancel_note":
            return self.note_cancel()
        if action == "back":
            return self.pair.back()
        fn = {"copy": self.note_copy, "save": self.note_save, "folder": self.pick_notes_folder,
              "reveal": self.note_reveal, "again": self.note_again}.get(action)
        if fn and self.note:
            fn()
        else:
            self.toast("Эта кнопка пока не работает", "info")

    # --- прошлые пары и готовый конспект
    def _send_past(self):
        """Список прошлых пар: экраны «До пары» и «Все пары»."""
        try:
            rows = memory.past_lectures()
        except memory.LectureError as e:
            print("[память лекций]", e)
            return
        self.web.send("pair", {"past": [
            {"id": str(r["id"]), "title": self.pair_title(r), "subject": r["subject"] or "", "date": r["started_at"][:10],
             "secs": r["duration_ms"] // 1000, "note": r["note"], "saved": r["saved"], "text": r["text_ms"] > 0,
             "wait": [r["text_ms"] // 60000, max(1, round(r["duration_ms"] / 60000))] if r["queue"] else None} for r in rows]})

    @staticmethod
    def pair_title(lecture):
        return ": ".join(x for x in (lecture["subject"], lecture["title"]) if x) or phrase("Без названия")

    def note_open(self, lecture_id, make=False):
        """Показать конспект пары; его ещё нет: делается — показать, как; make — поставить в очередь."""
        try:
            note = notes.from_memory(lecture_id)
            if note:
                self.show_note(note)
            elif str(lecture_id) in S.notes_queue:
                self.note = None
                self.pair.note.open(lecture_id)
            elif make:
                self.pair.note.add(lecture_id)
        except memory.LectureError as e:
            self.toast(e.args[0], "warn")

    def note_again(self):
        """«Сделать заново»: прежний конспект остаётся на экране, пока не готов новый."""
        self.pair.note.add(self.note["lecture_id"])

    def note_cancel(self):
        """Не делать конспект, экран которого открыт. Прежний конспект этой пары остаётся."""
        making = self.pair.note.shown
        if making or self.note:
            self.pair.note.cancel(making or self.note["lecture_id"])
        if making:
            self.note_close()

    def note_close(self):
        """Обратно к прошлым парам."""
        self.note = self.pair.note.shown = None
        self.pair.show()
        self._send_past()

    def show_note(self, note):
        """Показать «Конспект готов» (словарь — в начале app/notes.py)."""
        self.note, self.pair.note.shown = note, None
        self.web.send("pair", {"stage": "ready", "subject": note.get("subject") or "", "secs": note.get("secs", 0),
                               "doc": {"id": str(note.get("lecture_id", "")), "title": note.get("title") or "", "sections": note["sections"]}})
        self._note_where()

    def _note_where(self):
        """Строка «Куда сохранить»: папка из настроек и название, под которым файл появится."""
        self.note_path = ""
        self.web.send("pair", {"path": notes.shown(notes.free_path(notes.folder(), notes.file_name(self.note))),
                               "saved": False, "error": ""})

    def note_copy(self):
        if self._to_clipboard(notes.markdown(self.note)):
            self.web.send("pair", {"copied": True})
        else:
            self.toast("Не получилось скопировать, попробуй ещё раз", "warn")

    def note_save(self):
        if self.note_saving:
            return
        self.note_saving, note, where = True, self.note, notes.folder()

        def work():         # папка может быть на медленном или отключённом диске
            path = err = ""
            try:
                path = notes.save(note, where)
                if note.get("id"):
                    memory.save_export(note["id"], path)
            except memory.LectureError as e:        # файл на месте, не отметилось только в списке пар
                print("[конспект] сохранён, но не отмечен в памяти лекций:", e)
            except notes.SaveError as e:
                err = e.args[0]
                print("[конспект] не сохранился:", err)
            except Exception as e:
                err = phrase("Файл не записался: {err}", err=e)
                print("[конспект] ошибка при сохранении:", repr(e))
            self.ui_q.put(("call", lambda: done(path, err)))

        def done(path, err):
            self.note_saving = False
            if note is self.note:
                self.note_path = path
                self.web.send("pair", {"saved": True, "error": "", "path": notes.shown(path)} if path else
                              {"saved": False, "error": err})
            if path:
                self._send_past()
        threading.Thread(target=work, daemon=True, name="note-save").start()

    def note_reveal(self):
        if os.path.isfile(self.note_path):
            winsys.show_in_folder(self.note_path)
        else:
            self.toast("Этого файла уже нет: его перенесли или удалили", "info")

    def pick_notes_folder(self, win=None):
        """Окно выбора папки для конспектов; win — окно, над которым его показать (настройки)."""
        win = win or self.web.win

        def work():
            import webview
            try:
                kind = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
                path = win.create_file_dialog(kind, directory=notes.folder())
            except Exception as e:
                print("[конспект] окно выбора папки:", e)
                return
            if isinstance(path, (list, tuple)):
                path = path[0] if path else None
            if path:
                self.ui_q.put(("call", lambda: self.set_notes_folder(str(path))))
        threading.Thread(target=work, daemon=True).start()

    def set_notes_folder(self, path):
        S.update(notes_folder="" if notes.same_folder(path, notes.default_folder()) else path)
        if self.note:
            self._note_where()

    def listen_cancel(self):
        if not self.rec:
            return
        self._live_drop(self.rec, "отменили")
        self.rec = None
        self._listen_update_pause()
        self.toast("Запись вопроса отменена", "close")
        self._idle()
        self._refresh_status()

    def _listen_cut(self, job_id):
        job = self.listen_jobs.get(job_id)
        if not job:
            return
        src = self.listener if S.listen_source == "mic" else self.sysaudio
        audio, rate, dev = src.segment(job["t0"], job["t1"]) if src else (None, 0, "")
        if audio is None or len(audio) < rate * 0.3:
            self.listen_jobs.pop(job_id, None)
            self._live_drop(job, "звука не было")
            self._listen_update_pause()
            self._write([(("Микрофон за эти секунды ничего не записал. Проверь его в настройках → «Распознавание речи».\n"
                           if S.listen_source == "mic" else
                           "За эти секунды компьютер не играл звук — распознавать нечего. Если звук был, проверь "
                           "устройство в настройках → «Распознавание речи».\n"), ("err",))])
            self._idle()
            self._refresh_status()
            return
        job["stage"], job["dur"], job["dev"] = "stt", len(audio) / rate, dev
        prepared = prepare_audio(audio, rate)
        self.last_f7_audio = prepared
        threading.Thread(target=self._save_last_f7, args=(prepared,), daemon=True).start()
        job["audio"] = prepared
        q = job["live"]
        if q and q.device != dev:           # самым громким оказалось другое устройство: наживо слушали не то
            self._live_drop(job, "вопрос звучал на другом устройстве")
        if job["live"]:
            wait = max(job["press2"] + live.WAIT_TEXT, job["t1"] + live.WAIT_AFTER_END) - time.time()
            self.root.after(max(0, int(wait * 1000)), lambda: self._listen_plain(job_id))
            if q.over:
                self.on_live_end(job_id)
        else:
            self._listen_plain(job_id)
        self._refresh_status()

    # --- распознавание, пока человек ещё говорит (app/speech/live.py); записанный кусок — запасной путь
    def _live_start(self, job):
        src = self.listener if S.listen_source == "mic" else self.sysaudio
        job["live"] = live.ask(src, job["t0"], self.listen_tr.hotwords, lambda: self.ui_q.put(("live_end", job["id"]))) if src else None

    @staticmethod
    def _live_drop(job, why):
        q, job["live"] = job["live"], None
        if q:
            if not q.over:
                print("[F7] распознавание наживо остановлено:", why)
            q.cancel()

    def on_live_end(self, job_id):
        job = self.listen_jobs.get(job_id)
        if not job or not job["live"] or job["stage"] == "tail":    # tail: какое устройство громче, станет ясно в _listen_cut
            return
        q = job["live"]
        if q.text:
            self.on_listen_text(job_id, q.text, q.lang, time.time() - job["t1"], service=q.service)
            return
        job["live"] = None
        if job.get("plain") is True:
            return                          # записанный кусок уже распознаётся
        if job.get("plain"):                # он уже распознан, но пусто или с ошибкой — ждали только этого
            self.on_listen_text(job_id, *job["plain"])
        else:
            self._listen_plain(job_id)

    def _listen_plain(self, job_id):
        """Распознать записанный кусок обычным способом. Кто ответит первым, тот и прав."""
        job = self.listen_jobs.get(job_id)
        if job and not job.get("plain"):
            job["plain"] = True
            self.listen_tr.q.put((job_id, job["audio"]))

    @staticmethod
    def _save_last_f7(audio):
        try:
            save_wav(LAST_F7_WAV, audio)
        except Exception as e:
            print("[F7] не удалось сохранить запись для сравнения моделей:", e)

    def on_listen_text(self, job_id, text, lang, secs, err=None, service=None):
        job = self.listen_jobs.get(job_id)
        if job is None:                     # второй ответ на тот же вопрос
            return
        if not service and job["live"] and (err or not (text or "").strip()):
            job["plain"] = (text, lang, secs, err)      # наживо ещё может получиться
            return
        self.listen_jobs.pop(job_id)
        self._live_drop(job, "записанный кусок распознан раньше")
        self._listen_update_pause()
        if err:
            self._write([(phrase("Звук компьютера: {err}", err=err), ("err",))])
            self._idle()
            return
        text = (text or "").strip()
        waited = time.time() - job["press2"]
        if service:
            router.live_answered(service, waited)
            spare = "запасной путь запускали, но наживо вышло быстрее" if job.get("plain") else "запасной путь не понадобился"
        else:
            spare = "сработал запасной путь" if job["tried"] else "наживо не пробовали"
        job.update(got=waited, lang=lang or "?", by=f"{service.id} live" if service else "—", spare=spare, chars=len(text))
        self.f7_told = job
        if not text or is_junk(text):
            self._f7_times()
            self._write([("В записи не нашлось речи.\n", ("meta",))])
            self._idle()
            return
        prompt = (f"Audio fragment from the computer ({job['dur']:.0f} s" + (f", language: {lang}" if lang else "")
                  + "). Automatic transcript:\n«" + text + "»")
        self.f7_told, job["context"] = None, self.pair.context(job["tail"])
        job["tail_ready"] = bool(job["tail"] and job["tail"].ready.is_set())
        self.sent_at = None
        # выделенный кусок экрана (F10) прикладывается и при выключенном снимке
        self.ask(text, screen=job["screen"] or self.pending_shot is not None, prompt=prompt, listen=True, moment=job["moment"], shot=job["shot"], context=job["context"])
        job["sent"], self.f7_told = self.sent_at, job
        if not self.busy:
            self._f7_times()

    def _f7_times(self, first=None):
        """Одна строка журнала на вопрос F7: куда ушло время от второго нажатия до первого слова ответа (без самого текста)."""
        job, self.f7_told = self.f7_told, None
        if not job:
            return
        tail, since = job["tail"], lambda t: f"{t - job['press2']:.2f}" if t else "—"
        print(f"[F7] {job['dur']:.1f} с звука («{job['dev']}»), язык {job['lang']}, {job['by']}, {job['spare']}, {job['chars']} знаков; секунд от второго "
              f"нажатия: конец звука {since(job['ended'])}, текст {job['got']:.2f}, запрос {since(job.get('sent'))}, первое слово {since(first)}; "
              + ("пары нет" if not tail else "хвост пары не успел" if not job.get("tail_ready") else "хвост пары не вышел" if tail.error else "хвост пары успел")
              + f", контекст {len(job.get('context', ''))} знаков")

    def _listen_update_pause(self):
        if self.rec or self.listen_jobs:
            self.listen_pause.set()
        else:
            self.listen_pause.clear()

    def on_mic_model(self, state, info):
        if state == "progress":
            self.download_info = info.get("text", "") if isinstance(info, dict) else str(info)
            if not self.ready:
                self.set_state("download", phrase("Скачиваю модель распознавания команд: {info}",
                                                  info=self.download_info))
            return
        if state == "loading":
            print(f"[whisper] команды: загружаю {info}")
        elif state == "ready":
            self.download_info = ""
            self.mic_model_info = info
            if self.ready and getattr(self, "_mic_model_switch_shown", False):
                self._write([(phrase("Команды: теперь распознаёт {info}.", info=info), ("meta",))])
            self._mic_model_switch_shown = True
        elif state == "error":
            self.download_info = ""
            self._write([(phrase("Модель для команд не загрузилась ({info}) — осталась прежняя.", info=info), ("err",))])

    def on_listen_model(self, state, info):
        if state == "progress":
            self.download_info = info.get("text", "") if isinstance(info, dict) else str(info)
            if not self.busy:
                self._idle()
            return
        if state == "download":
            now = self.listen_model_state[1] if self.listen_model_state[0] == "ready" else ""
            size = stt.fmt_size(stt.model_size_bytes(info))
            said = [phrase("В фоне качаю модель распознавания {name} (~{size}, один раз).", name=info, size=size)]
            if now:
                said.append(phrase("{key} пока работает на {name}.", key=key_display(S.hotkey_listen), name=now.split(" ·")[0]))
            self._write([(join(" ", said), ("meta",))])
            return
        if state == "upgraded":
            self.download_info = ""
            self.listen_model_state = ("ready", info)
            self._write([(phrase("{key}: теперь распознаёт {info}.", key=key_display(S.hotkey_listen), info=info), ("meta",))])
            return
        if state == "upgrade_fail":
            self.download_info = ""
            self._write([(phrase("Модель не загрузилась ({info}) — {key} работает на прежней.",
                                 info=info, key=key_display(S.hotkey_listen)),
                          ("meta",))])
            return
        self.listen_model_state = (state, info)
        if state == "ready":
            print(f"[whisper] звук компьютера готов: {info}")
        elif state == "fallback":
            self._write([(phrase("Точная модель не загрузилась ({info}) — будет модель микрофона.", info=info), ("err",))])
        elif state == "error":
            self._write([(phrase("Вопросы со звука компьютера не будут работать: {info}", info=info), ("err",))])

    def on_sys_audio(self):
        sa = self.sysaudio
        if sa is None:
            return
        if sa.state == "ok" and not self._sys_announced:
            self._sys_announced = True
            print(f"[звук] слушаю устройств: {len(sa.devices)} (основное: {sa.default_name or '—'})")
        self._send_listen_state()
        if sa.state == "error" and not self._sys_err_shown:
            self._sys_err_shown = True
            self._write([(phrase("Звук компьютера: {err}", err=sa.error), ("err",))])

    def _warm_ask(self):
        """Antigravity в «Спросить» — один процесс на весь разговор; запускаем заранее."""
        if self.agy:
            self.ask_session = antigravity.session(self.ask_session, self.ui_q, self.agy, "ask", self.api_system, S.agy_model, S.agy_effort,
                                                   float("inf"))

    def _stop_sessions(self):
        """Разговор закончен: постоянные процессы забывают его."""
        for s in (self.listen_session, self.ask_session):
            if s:
                s.stop()

    def _ensure_listen_session(self):
        if self.agy:
            self.listen_session = antigravity.session(self.listen_session, self.ui_q, self.agy, "f7", self.api_listen_system,
                                                      S.agy_listen_model, S.agy_listen_effort, S.listen_max_turns)
            return
        if self.listen_session is None:
            self.listen_session = ClaudeSession(self.ui_q, self.cli, os.path.join(WORKDIR, "listen_prompt.txt"),
                                                S.listen_model, S.listen_effort, S.listen_max_turns)
        if not self.listen_session.alive():
            self.listen_session.start()

    # ------------------------------------------------------------ материалы (📎)
    def pick_files(self):
        """Окно выбора файлов (стандартное окно Windows; хук невидимости прячет его от захвата в момент создания)."""
        from .webwin import Bridge
        threading.Thread(target=Bridge(self).pick_files, daemon=True).start()

    def paste_material(self):
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            text = ""
        lines = [x.strip().strip('"') for x in text.strip().splitlines() if x.strip()]
        if lines and all(os.path.isfile(x) for x in lines):  # в буфере пути к файлам
            self.attach_files(lines)
        elif text.strip():
            self.attach_text(text, i18n.tr("Текст из буфера"))
        else:
            self.toast("В буфере обмена нет текста — скопируй текст (Ctrl+C) и попробуй ещё раз", "paste")

    def attach_files(self, paths):
        self.show()
        self._expand_for_answer()
        self.attach_busy += 1
        cli = self.cli or find_claude()  # сканы и картинки читает Claude Code — даже если отвечает другой ИИ

        def work():
            added = 0
            for path in paths:
                name = os.path.basename(path)
                self.ui_q.put(("mat_status", phrase("Читаю «{name}»…", name=name)))
                try:
                    text, kind = extract_material(path, cli)
                    if not text.strip():
                        raise ValueError(phrase("в файле не нашлось текста"))
                    self.ui_q.put(("mat_add", name, text, kind))
                    added += 1
                except Exception as e:
                    self.ui_q.put(("mat_err", name, str(e)))
            self.ui_q.put(("mat_done", added))

        threading.Thread(target=work, daemon=True).start()

    def attach_text(self, text, title):
        self.show()
        self._expand_for_answer()
        self.materials.add(title, text.strip(), "текст")
        self._write([(phrase("Материал добавлен: {title} ({n} знаков)", title=title, n=thousands(len(text.strip()))),
                      ("meta",))])
        self._apply_materials(analyze=True)

    def clear_materials(self):
        if not self.materials.items:
            return
        self.materials.clear()
        self._apply_materials(analyze=False)
        self.toast("Материалы убраны", "trash")

    def remove_material(self, mid):
        it = next((x for x in self.materials.items if x["id"] == mid), None)
        if it and self.materials.remove(mid):
            self._apply_materials(analyze=False)
            self.toast(phrase("Убрано: {title}", title=it['title']), "trash")

    def _hotwords(self):
        terms = []
        if S.materials_hotwords and self.materials.items:
            terms = material_terms(self.materials.full_text()[0], S.materials_hotwords)
        hint = [t.strip() for t in (S.listen_hint or "").split(",") if t.strip()]
        out = ", ".join(dict.fromkeys(hint + terms))
        return out or None

    def _update_mat_bar(self):
        items = [{"id": it["id"], "title": it["title"], "icon": mat_icon(it["title"]),
                  "size": phrase("{n} знаков", n=thousands(it["chars"]))} for it in self.materials.items]
        cut = self.materials.full_text()[1] if items else False
        self.web.send("mats", {"items": items, "cut": bool(cut)}, key="mats")

    def _send_classes(self):
        self.web.send("classes", {"on": self.recall.on}, key="classes")

    def use_classes(self, on):
        """Кнопка «Мои пары»: отвечать по расшифровкам и конспектам. Новый и другой чат начинаются с выключенной."""
        if on and not self.recall.on:
            try:
                ready = memory.searchable()
            except memory.LectureError as e:
                self._history_failed(e)
                ready = on = False
            if on and not ready:
                self.toast("Расшифрованных пар пока нет. Запиши пару: «Слушать» → «Пара»", "book")
                on = False
        self.recall.on = bool(on)
        self._send_classes()

    def _apply_materials(self, analyze):
        """Материалы поменялись: новые инструкции, новый диалог, новые подсказки для распознавания."""
        self._write_prompts()
        self.session_id = None
        self.session_gen += 1
        self.history.clear()
        self.talk.clear()
        if self.busy and self.via_listen:  # шёл разбор прошлых материалов — новый важнее
            self._finish(note="Прервано: добавились новые материалы.")
        self._stop_sessions()       # перезапустятся с новыми материалами при следующем вопросе
        self._warm_ask()
        if self.listen_tr:
            self.listen_tr.hotwords = self._hotwords()
        self._update_mat_bar()
        if analyze and self.materials.items and self.connected and not self.busy:
            titles = ", ".join(it["title"] for it in self.materials.items[-3:])
            self.ask(i18n.tr(phrase("Материалы: {titles}", titles=titles)), screen=False, prompt=analyze_prompt(), listen=True, icon="📎")

    def cancel(self, note="Остановлено."):
        if self.busy:
            self._finish(note=note)

    def reset(self):
        self.cancel(note="Остановлено.")
        self._stop_sessions()       # и вопросы с компьютера начинаем с чистого листа
        self._warm_ask()
        self.history.clear()
        self.talk.clear()
        self.session_id = None
        self.session_gen += 1
        self.followup_until = 0.0
        self.error_hint = ""
        self.carry = ""
        self.hints.clear()
        self.chat_id = new_chat_id()
        self.use_classes(False)
        self.web.send("clear", {})
        self.toast("Новый чат", "plus")

    def open_chat(self, chat):
        """Открыть чат из меню и продолжить его: переписка — в ленту, следующий вопрос Claude получит вместе с ней."""
        if chat == self.chat_id:
            return
        try:
            recs = history.chat_records(chat)
        except memory.LectureError as e:
            self._history_failed(e)
            return
        if not recs:
            return
        self.cancel(note="Остановлено.")
        self._stop_sessions()
        self._warm_ask()
        self.session_id = None
        self.session_gen += 1
        self.followup_until = 0.0
        self.error_hint = ""
        self.chat_id = chat
        self.use_classes(False)
        self.talk, heard = [], {}       # heard: номер записи → услышанный вопрос; у уточнения — тот же, что у его подсказки
        for r in recs:
            heard[r["id"]] = heard.get(r["parent"]) or r["q"]
        self.hints.clear()
        self.web.send("clear", {})
        for r in recs[-40:]:
            self.ans_no += 1
            q, a, kind = r.get("q", ""), r.get("a", ""), r.get("kind", "voice")
            self.web.send("begin", {"id": self.ans_no, "question": q, "src": kind, "meta": "", "thumb": None,
                                    "tab": "listen" if kind in history.LISTEN_KINDS else "ask", "t": r.get("t", "")[11:16], "old": True})
            self.web.send("finish", {"id": self.ans_no, "md": a, "error": r.get("error", ""), "hint": "", "note": "",
                                     "quick": bool(a), "fix": False, "login": False, "old": True})
            if kind in history.LISTEN_KINDS:
                self.hints[self.ans_no] = [heard[r["id"]], a, r["id"]]
            if a:
                self.talk.append((q, a))
                self.last_answer = a
        self.cur_answer = ""
        self._resume_talk()
        self._idle()

    def _history_failed(self, e):
        print("[история]", e)
        self.toast(e.args[0], "warn")

    def clear_history(self):
        """Удалить все чаты. Номера записей у подсказок на экране больше ничего не значат: база раздаст их заново."""
        for h in self.hints.values():
            h[2] = None
        history.clear()

    def _resume_talk(self):
        """Тот, кто будет отвечать, этого чата не помнит (открыт старый чат, другой сервис) — напоминаем переписку."""
        self.history = [m for q, a in self.talk for m in ({"role": "user", "content": [{"type": "text", "text": q}]},
                                                          {"role": "assistant", "content": a})]
        talk = "\n\n".join(f"Question: {q}\nAnswer: {a}" for q, a in self.talk)
        self.carry = ("This continues an earlier conversation. Here it is:\n" + talk[-12000:]) if talk and self.remembers else ""

    def copy(self, code_only=False):
        src = self.cur_answer or self.last_answer
        if not src:
            return
        text = (last_code_block(src) if code_only else None) or src
        self._copy_text(text, "код" if code_only and last_code_block(src) else "ответ")

    def hide(self):
        if self.visible:
            self.web.hide()
            self.visible = False

    def hide_by_button(self):
        """Кнопка «спрятать»: в первый раз объясняем, как вернуть окно (клавишей и голосом прячется сразу)."""
        if S.hide_hint_seen:
            self.hide()
            return
        self._expand_for_answer()
        self.web.send("hidehint", {"key": key_display(S.hotkey_toggle)})

    def hide_confirmed(self):
        S.update(hide_hint_seen=True)
        self.hide()

    def move_window(self, where):
        rc = self.web.rect()
        if not rc or not self.visible:
            return
        step = int(40 * self.web.scale())
        dx, dy = {"left": (-step, 0), "right": (step, 0), "up": (0, -step), "down": (0, step)}[where]
        x, y, x1, y1 = rc
        vx, vy, vw, vh = virtual_screen()
        x2 = min(max(x + dx, vx - (x1 - x) + 80), vx + vw - 80)
        y2 = min(max(y + dy, vy), vy + vh - 60)
        self.web.set_rect(x2, y2, x1 - x, y1 - y)
        if getattr(self, "_move_job", None):
            self.root.after_cancel(self._move_job)
        self._move_job = self.root.after(600, self._save_geometry)

    def set_click_through(self, on):
        """Клики сквозь окно; вернуть — клавишей или в настройках (само окно мышку уже не ловит)."""
        self.click_through = bool(on)
        if self.click_through:
            self.show()
        self.web.set_click_through(self.click_through)
        self.web.send("click", {"on": self.click_through, "key": key_display(S.hotkey_click)}, key="click")
        if self.settings_win is not None:
            self.settings_win.refresh()

    def show(self):
        if not self.visible:
            self.web.show()
            self.visible = True

    def toggle(self):
        self.hide() if self.visible else self.show()

    def _hotkey_actions(self):
        return {**current_binds(S), **move_binds(S)}

    def _start_tray(self):
        from ..system.tray import Tray
        if self.tray is None:
            self.tray = Tray(lambda ev: self.ui_q.put(("tray", ev)))
        if not self.tray.start():
            self._write([(phrase("Значок в трее не запустился: {err}", err=self.tray.error), ("err",))])

    # ------------------------------------------------------------ невидимость на демонстрации экрана
    def _refresh_shield(self, again=True):
        self.web.refresh_backdrop()
        if self.guard is not None:
            level, text = self.guard.status()
            if (level, text) != getattr(self, "_shield_last", None):
                self._shield_last = (level, text)
                self.web.send("shield", {"level": level, "text": phrase(text)}, key="shield")
                print("[невидимость]", self.guard.status_line(), "| окна:", [(hex(h), a) for h, a in self.guard.window_states()])
        if again:
            self.root.after(3000, self._refresh_shield)

    def capture_check(self):
        """Снимок экрана тем же способом, что у программ демонстрации. → (картинка, прямоугольник окна, ок, текст)."""
        hwnd = self.web.hwnd
        shot, rect = winsys.grab_monitor_of(hwnd)
        seen = winsys.region_looks_like(shot, rect, [T["BG"], T["BG2"]]) if self.visible else 0.0
        level, status = self.guard.status()
        # решает защита окна (Windows сама сообщает, что окно исключено из захвата); сравнение цветов —
        # только для журнала: на тёмном фоне за окном оно давало ложную тревогу
        ok = level == "ok"
        print(f"[невидимость] проверка: {status}; доля цветов окна в снимке {seen:.2f}")
        if ok:
            msg = ("Окна оверлея на снимке нет. Так тебя видят в Zoom, Teams, Discord, Google Meet, OBS и на "
                   "скриншотах. Оранжевая рамка — где окно стоит на самом деле (на демонстрации её нет).")
        else:
            msg = join(" ", [status, "Оранжевая рамка — где стоит окно."])
        return shot, rect, ok, msg

    def capture_check_web(self):
        shot, rect, ok, msg = self.capture_check()
        return {"img": data_url(shot, 1100, 80), "rect": [int(v) for v in rect], "w": shot.width, "h": shot.height,
                "ok": ok, "msg": i18n.tr(msg)}

    def show_capture_check(self):
        self.show()
        self._expand_for_answer()
        self.web.send("check", {})

    # ------------------------------------------------------------ настройки, справка, история, мастер
    def open_settings(self, tab=None):
        from .ui_settings import SettingsWindow
        if self.settings_win is not None and not self.settings_win.closed:
            self.settings_win.focus(tab)
            return
        self._open_page("settings_win", SettingsWindow, tab)

    def open_welcome(self):
        from .ui_welcome import WelcomeWindow
        if self.welcome_win is None or self.welcome_win.closed:
            self._open_page("welcome_win", WelcomeWindow)

    def _open_page(self, attr, cls, *args):
        """Новое окно на движке Edge создаётся в рабочем потоке: создание ждёт поток окон, логика стоять не должна."""
        if getattr(self, "_opening", None) == attr:
            return
        self._opening = attr

        def work():
            try:
                win = cls(self, *args)
                self.ui_q.put(("call", lambda: setattr(self, attr, win)))
            except Exception as e:
                print("[окно] не открылось:", e)
            finally:
                self._opening = None
        threading.Thread(target=work, daemon=True, name="web-open").start()

    def focus_entry(self, force=False):
        """Курсор — в поле вопроса. force: по горячей клавише из другой программы (окно становится активным)."""
        if not S.text_input:
            S.update(text_input=True)
        self.show()
        self._expand_for_answer()
        self.web.focus()

    def login(self):
        """«Войти в Claude»: окно Claude Code для /login (после входа — просто спросить ещё раз)."""
        from ..system.setup_tools import open_login_console
        cli = self.cli or find_claude()
        if not cli:
            self._write([("Не найден Claude Code — открой мастер: настройки → «Система» → «Проверить и починить».\n", ("err",))])
            return
        open_login_console(cli)
        self.error_hint = ""
        self.toast("Открыл окно входа: введи /login и войди в браузере", "login")

    def submit_text(self, text):
        text = (text or "").strip()
        if not text:
            return
        self.heard("")
        print(f"[текст] вопрос ({len(text.split())} слов)")
        self.forced_until = self.followup_until = 0.0
        self.next_source = "text"
        body = split_wake(text)  # «Клод, …» в тексте тоже можно — лишнее слово уберём
        self.command((body if body is not None else text).strip(" ,.:;-—…") or text)
        self.next_source = "voice"

    def pick_region(self):
        """Выделить мышкой кусок экрана — он приложится к следующему вопросу (голосом, текстом или F7)."""
        if getattr(self, "_picker", None) is not None:
            return
        from .region import RegionPicker

        def done(img):
            self._picker = None
            if img is None:
                return
            self.set_pending_shot(img)
            self.show()
            self._expand_for_answer()
            if S.text_input:
                self.focus_entry(force=True)

        try:
            self._picker = RegionPicker(self, done)
        except Exception as e:
            self._picker = None
            self._write([(phrase("Не удалось выделить кусок экрана: {err}", err=e), ("err",))])

    def set_pending_shot(self, img):
        self.pending_shot = img
        if img is None:
            self.web.send("shot", None, key="shot")
            self.heard("")
        else:
            self.web.send("shot", {"w": img.width, "h": img.height}, key="shot")
            self.heard(phrase("Кусок экрана выбран — задай вопрос голосом, текстом или {key}",
                              key=key_display(S.hotkey_listen)), sticky=True)
            print(f"[кусок экрана] {img.width}×{img.height}")

    def export_history(self, query=""):
        """Сохранить историю в файл .md (окно «Сохранить как» — от главного окна)."""
        try:
            recs = history.load(query)
        except memory.LectureError as e:
            self._history_failed(e)
            return
        if not recs:
            self.toast("Сохранять нечего — история пуста", "info")
            return

        def work():
            import webview
            try:
                kind = webview.FileDialog.SAVE if hasattr(webview, "FileDialog") else webview.SAVE_DIALOG
                path = self.web.win.create_file_dialog(kind, save_filename="История Senior Pomidor.md",
                                                       file_types=("Текст с разметкой (*.md)", "Текст (*.txt)"))
            except Exception as e:
                print("[история] окно сохранения:", e)
                return
            if isinstance(path, (list, tuple)):
                path = path[0] if path else None
            if path:
                history.export_markdown(recs, path)
                self.ui_q.put(("call", lambda: self.toast(phrase("Сохранено записей: {n}", n=len(recs)), "check")))
        threading.Thread(target=work, daemon=True).start()

    def open_help(self):
        from .ui_dialogs import help_sections
        self.show()
        self._expand_for_answer()
        self.web.send("help", {"sections": help_sections(), "mode": phrase(self._mode_name())
                               if self.connected else ""})

    def open_wizard(self):
        """«Проверить и починить» = мастер первого запуска. Оверлей закрывается, мастер потом запустит его снова."""
        self.leave("wizard")

    def may_close(self):
        """Окно закрывают мимо кнопки «Выйти» (Alt+F4) → можно ли сразу. Зовётся из потока окна."""
        if self._quitting or not self.pair.live or winsys.shutting_down():
            return True
        self.ui_q.put(("call", self.leave))
        return False

    def leave(self, restart=None):
        """Выйти или перезапуститься (RESTARTS). Любой выход — отсюда: идёт запись пары — сначала вопрос в окне."""
        if self.pair.live:
            self.show()
            self._expand_for_answer()
            self.web.send("ask_quit", {"restart": restart})
        elif restart in RESTARTS:
            self._restart(RESTARTS[restart])
        else:
            self._quit()

    def _restart(self, args):
        self.pair.stop("leave")
        if self.inst is not None:
            self.inst.release()
        pyw = sys.executable
        if pyw.lower().endswith("python.exe") and os.path.isfile(pyw[:-10] + "pythonw.exe"):
            pyw = pyw[:-10] + "pythonw.exe"
        subprocess.Popen([pyw, os.path.join(HERE, "overlay.py"), *args], cwd=HERE, **winsys.NO_WINDOW)
        self._quit()

    def _on_settings(self, changed):
        """Настройки поменялись в окне ⚙ — применяем сразу, без перезапуска."""
        if changed <= {"pos_x", "pos_y", "width", "height"} and self._geometry_matches():
            return  # это мы сами запомнили положение после перетаскивания
        if changed <= {"notes_queue", "notes_new"}:
            return  # очередь конспектов, а не настройка
        w = self.web
        if changed & {"prompt_system", "prompt_listen", "student_style", "math_render", "listen_style",
                      "cli_image_mode", "materials_max_chars", "answer_length",
                      "answer_tone", "answer_language", "answer_wishes", "ui_language"}:
            self._write_prompts()
            if self.listen_session:
                self.listen_session.stop()      # «Спросить» через Antigravity перезапустится сам: инструкции другие (_warm_ask)
        if changed & {"listen_model", "listen_effort", "listen_max_turns"} and self.listen_session:
            self.listen_session.stop()
            self.listen_session = None
        if changed & {"backend", "claude_cmd", "cli_model", "api_model", "provider", "provider_base_url", "provider_model",
                      "provider_listen_model", "provider_vision", "api_key_saved",
                      "agy_cmd", "agy_model"}:
            if changed & {"backend", "provider"}:      # ответ прежнего сервиса не должен попасть в переписку нового
                self.cancel(note="Прервано: поменялись материалы или настройки — спроси ещё раз.")
            had_cli, had_memory = bool(self.cli), self.remembers
            ok, problem = self._init_backend()
            if not (had_cli and self.cli and changed <= {"cli_model"}):     # другая модель Claude продолжает тот же диалог
                self.session_id = None
                self.session_gen += 1
                self._stop_sessions()
                self.listen_session = self.ask_session = None
                if had_memory or self.remembers:
                    self._resume_talk()
                self._warm_ask()
            w.send("mode", self._mode_payload(), key="mode")
            if ok:
                self.toast(phrase("Отвечает: {name}", name=phrase(self._short_mode())))
            else:
                self._write([(problem, ("err",))])
        if changed & {"backend", "listen_screen", "agy_listen_screen"}:
            self._send_listen_state()
        if "notes_folder" in changed and self.note:
            self._note_where()
        if changed & ({k for _, k in HK_ACTIONS} | {"hotkey_move"}):
            self.hk.set_binds(self._hotkey_actions())
            w.send("hotkeys", self._hotkey_labels(), key="hotkeys")
        prefs = {}
        if "alpha" in changed:
            prefs["alpha"] = float(S.alpha)
        if "ghost" in changed:
            prefs["ghost"] = bool(S.ghost)
        if "ghost_fade" in changed:
            prefs["ghost_fade"] = float(S.ghost_fade)
        if "math_render" in changed:
            prefs["math"] = bool(S.math_render)
        if "protect" in changed:
            self.guard.set_enabled(S.protect)
            self._shield_last = None
            self._refresh_shield(again=False)
            prefs["protect"] = bool(S.protect)
        if prefs:
            w.send("prefs", prefs)
        if "tray" in changed:
            if S.tray:
                self._start_tray()
            elif self.tray:
                self.tray.stop()
        if "text_px" in changed:
            w.send("font", {"fs": int(S.text_px)}, key="font")
        if "text_input" in changed:
            w.send("textinput", {"on": bool(S.text_input)}, key="textinput")
        if "compact" in changed:
            self.compact = bool(S.compact)
            self.expanded_for_answer = False
            self._apply_compact()
        if changed & {"width", "height", "pos_x", "pos_y"} and not self._geometry_matches():
            self._place_window()
        cloud = changed & {"listen_stt_engine", "stt_services", "api_key_saved", "stt_key_saved"}
        if (cloud or "mic_stt_engine" in changed) and self.transcriber:
            self.transcriber.engine_changed()
        if cloud and self.listen_tr:
            self.listen_tr.engine_changed()
        if "whisper_model" in changed and self.transcriber:
            self.transcriber.request_model(S.whisper_model)
        if "listen_whisper_model" in changed and self.listen_tr:
            self.listen_tr.request_model(stt.listen_model_name(stt.whisper_device()))
        if "mic_device" in changed:
            self.restart_mic()
        if changed & {"listen_pre_seconds", "listen_max_seconds", "listen_post_seconds"} and self.sysaudio:
            self.sysaudio.update_keep()
        if "listen_source" in changed:
            self._send_listen_state()
        if "listen_device" in changed and self.sysaudio and not self.rec and (self.pair.live or not self.sys_paused):  # во время F7 — нет
            self._sys_announced = self._sys_err_shown = False
            self.sysaudio.start()
        if changed & {"listen_hint", "materials_hotwords"} and self.listen_tr:
            self.listen_tr.hotwords = self._hotwords()
        if self.pair.stt:
            self.pair.stt.settings_changed()
        if "theme" in changed:
            self.retheme()
        if self.settings_win is not None and not self.settings_win.closed:
            self.settings_win.on_settings(changed)

    def retheme(self):
        """Новая тема — сразу и в главном окне, и в окнах настроек."""
        apply_theme(S.theme, self.root)
        self.web.send("theme", self._theme_payload(), key="theme")
        print("[тема]", S.theme)

    def restart_mic(self):
        if self.listener:
            self.listener.stop()
        self.error_hint = ""
        self.listener = Listener(self.audio_q, self.ui_q)
        self.listener.start()

    def _quit(self):
        if self._quitting:
            return
        self._quitting = True
        try:
            print("[выход] закрываю оверлей")
            self.pair.stop("leave")
            for job in [self.rec, *self.listen_jobs.values()]:
                if job:
                    self._live_drop(job, "выход")
            self.pair.note.close()
            self._stop_sessions()
            if self.tray:
                self.tray.stop()
            try:
                self._save_geometry()
            except Exception:
                pass
            self.web.destroy()
        finally:
            os._exit(0)


def new_chat_id():
    return f"c{time.time_ns() // 1_000_000}"


# ---------------------------------------------------------------- экран
def HEAD_PX():
    from .webwin import HEAD_H
    return HEAD_H


def ctypes_dpi():
    import ctypes
    try:
        return ctypes.windll.user32.GetDpiForSystem()
    except Exception:
        return 96


def screen_size():
    import ctypes
    gm = ctypes.windll.user32.GetSystemMetrics
    return gm(0), gm(1)


def virtual_screen():
    import ctypes
    gm = ctypes.windll.user32.GetSystemMetrics
    return gm(76), gm(77), gm(78), gm(79)


def cursor_xy():
    from .webwin import cursor_pos
    try:
        return cursor_pos()
    except Exception:
        return 0, 0
