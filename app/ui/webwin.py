# -*- coding: utf-8 -*-
"""Окна на движке Edge (WebView2, через pywebview): без рамки, поверх всех, прозрачен только фон.
PageWindow — общее для всех окон; WebWindow — главное; настройки и знакомство — ui_settings.py, ui_welcome.py.

Потоки:
  * главный поток Python — цикл окна pywebview (webview.start), он требует главный поток;
  * поток «logic» — вся логика программы (ui_main.App) и служебные окна Tk (настройки, выделение куска экрана);
  * поток отправки — события для окна уходят пачками через run_js (порядок сохраняется).
Окно → программа: pywebview.api.* (класс Bridge) — всё пересылается в поток логики через app.ui_q."""

import ctypes
import json
import os
import sys
import threading
import time

from ..system import winsys
from ..config import HERE, S, WORKDIR
from ..i18n import tr, translate

WEB_DIR = os.path.join(HERE, "app", "web")
TITLE = "Senior Pomidor"
SETTINGS_TITLE = TITLE + " · settings"      # заголовков никто не видит — по ним программа узнаёт свои окна
WELCOME_TITLE = TITLE + " · welcome"
OWN_TITLES = {TITLE, SETTINGS_TITLE, WELCOME_TITLE}
HEAD_H = 64                     # высота шапки в CSS-пикселях (свёрнутое окно — только она)
WIN_W, WIN_H = 480, 708         # размер главного окна по макету (CSS-пиксели)
MIN_W, MIN_H = 420, 320

IS_WIN = sys.platform == "win32"
user32 = ctypes.windll.user32 if IS_WIN else None


def available():
    """Можно ли открыть окно на новом движке (есть pywebview)."""
    import importlib.util
    return importlib.util.find_spec("webview") is not None


WEBVIEW2_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"


def webview2_installed():
    """Компонент Microsoft Edge WebView2 (в Windows 11 есть всегда, в Windows 10 — почти всегда)."""
    if not IS_WIN:
        return True
    import winreg
    key = r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, key.replace("SOFTWARE\\", "SOFTWARE\\WOW6432Node\\")),
                       (winreg.HKEY_LOCAL_MACHINE, key), (winreg.HKEY_CURRENT_USER, key)):
        try:
            with winreg.OpenKey(root, path) as k:
                v, _ = winreg.QueryValueEx(k, "pv")
                if v and v != "0.0.0.0":
                    return True
        except OSError:
            pass
    pf = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    return os.path.isdir(os.path.join(pf, "Microsoft", "EdgeWebView", "Application"))


def missing():
    """→ текст «чего не хватает» для окна программы или пустая строка."""
    if not available():
        return ("Не хватает библиотеки для окна программы (pywebview). Запусти «Установить.bat» в папке программы "
                "ещё раз — он докачает недостающее.")
    if not webview2_installed():
        return ("Окну программы нужен компонент Microsoft Edge WebView2 (бесплатный, от Microsoft). Сейчас откроется "
                "страница загрузки: нажми «Download» в блоке «Evergreen Bootstrapper», установи и запусти оверлей снова.")
    return ""


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def system_scale():
    try:
        return user32.GetDpiForSystem() / 96.0 or 1.0
    except Exception:
        return 1.0


def cursor_pos():
    p = POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def _class_name(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _title(hwnd):
    """Заголовок без обмена сообщениями с окном (GetWindowText шлёт окну другого потока сообщение — могло зависнуть)."""
    buf = ctypes.create_unicode_buffer(256)
    user32.InternalGetWindowText(hwnd, buf, 256)
    return buf.value


def is_own_window(hwnd):
    """Это одно из наших окон на движке Edge (WinForms-окно с нашим заголовком)?"""
    try:
        return _title(hwnd) in OWN_TITLES and _class_name(hwnd).startswith("WindowsForms")
    except Exception:
        return False


class _BlurBehind(ctypes.Structure):
    _fields_ = [("flags", ctypes.c_ulong), ("enable", ctypes.c_int), ("region", ctypes.c_void_p), ("max", ctypes.c_int)]


def clear_backdrop(hwnd):
    """Настоящая прозрачность: убрать системную подложку (Mica — pywebview включает её под каждым окном) и попросить
    Windows учитывать прозрачность каждой точки (размытие с пустой областью — самого размытия нет)."""
    try:
        dwm, gdi = ctypes.windll.dwmapi, ctypes.windll.gdi32
        v = ctypes.c_int(1)     # DWMSBT_NONE
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 38, ctypes.byref(v), 4)
        gdi.CreateRectRgn.restype = ctypes.c_void_p
        rgn = gdi.CreateRectRgn(0, 0, -1, -1)
        bb = _BlurBehind(3, 1, rgn, 0)          # DWM_BB_ENABLE | DWM_BB_BLURREGION
        dwm.DwmEnableBlurBehindWindow(ctypes.c_void_p(hwnd), ctypes.byref(bb))
        gdi.DeleteObject(ctypes.c_void_p(rgn))
    except Exception:
        pass


class PageBridge:
    """Общее для всех окон (pywebview.api.*). Всё, что трогает логику, — через очередь в поток логики."""

    def __init__(self, app, window=None):
        self._app = app
        self._window = window

    def _post(self, fn, *a):
        self._app.ui_q.put(("call", lambda: fn(*a)))

    def ready(self):
        self._window.on_ready()

    def log(self, text):
        print("[окно]", str(text)[:2000])

    def open_url(self, url):
        url = str(url or "")
        if url.startswith(("http://", "https://")):
            import webbrowser
            webbrowser.open(url)

    # --- перетаскивание и размер (свой цикл по мышке: у окна без рамки нет краёв Windows)
    def start_move(self):
        self._window.track("move")

    def start_resize(self, edge):
        self._window.track(str(edge))


class Bridge(PageBridge):
    """Что главное окно может попросить у программы."""

    # --- вопросы и ответы
    def submit(self, text):
        self._post(self._app.submit_text, str(text))

    def quick(self, kind, card=None):
        self._post(self._app.quick, str(kind), card)

    def ask_hint(self, card, text):
        self._post(self._app.ask_hint, card, str(text))

    def copy(self, text, what="текст"):
        self._post(self._app._copy_text, str(text or ""), str(what))

    def cancel(self):
        self._post(self._app.cancel)

    def classes(self, on):
        self._post(self._app.use_classes, bool(on))

    def talk(self):
        self._app.ui_q.put(("talk",))

    # --- кто отвечает
    def models(self, load=False):
        """Подключённые сервисы и их модели — для окошка у поля вопроса (load — со списками из интернета)."""
        from ..ai import ai_models
        return translate(ai_models.choices(bool(load)))

    def use_model(self, service, model):
        from ..ai import ai_models
        self._post(ai_models.choose, str(service), str(model))

    # --- слушать
    def listen(self):
        self._app.ui_q.put(("listen",))

    def listen_cancel(self):
        self._post(self._app.listen_cancel)

    def listen_toggle(self):
        self._post(self._app.listen_toggle)

    def listen_ui(self, action, value=None):
        """Остальные кнопки вкладки «Слушать»; действия и данные раздела «Пара» описаны в начале web/pair.js."""
        self._post(self._app.listen_ui, str(action), value)

    # --- чаты
    def chats(self, query=""):
        from .. import history
        from ..db.memory import LectureError
        try:
            items = history.chats(str(query or ""))
        except LectureError as e:
            items = []
            self._app.ui_q.put(("call", lambda e=e: self._app._history_failed(e)))
        return {"items": items, "current": self._app.chat_id, "saving": bool(S.history_save)}

    def open_chat(self, chat):
        self._post(self._app.open_chat, str(chat))

    def reset(self):
        self._post(self._app.reset)

    def shot_full(self, sid):
        return self._app.shot_preview(int(sid))

    # --- материалы
    def pick_files(self):
        import webview
        try:
            paths = self._app.web.win.create_file_dialog(
                webview.FileDialog.OPEN if hasattr(webview, "FileDialog") else webview.OPEN_DIALOG,
                allow_multiple=True,
                file_types=("Документы и картинки (*.pdf;*.docx;*.pptx;*.txt;*.md;*.png;*.jpg;*.jpeg;*.webp)",
                            "Все файлы (*.*)"))
        except Exception as e:
            print("[📎] окно выбора файлов:", e)
            paths = None
        if paths:
            self._post(self._app.attach_files, [str(p) for p in paths])

    def paste_material(self):
        self._post(self._app.paste_material)

    def drop_text(self, text):
        self._post(self._app.attach_text, str(text), tr("Перетащенный текст"))

    def remove_material(self, mid):
        self._post(self._app.remove_material, mid)

    def clear_materials(self):
        self._post(self._app.clear_materials)

    # --- окна и панели
    def open_settings(self, tab=None):
        self._post(self._app.open_settings, tab)

    def login(self):
        self._post(self._app.login)

    def open_wizard(self):
        self._post(self._app.open_wizard)

    def open_help(self):
        self._post(self._app.open_help)

    def capture_check(self):
        try:
            return self._app.capture_check_web()
        except Exception as e:
            print("[невидимость] проверка:", e)
            return None

    def pick_region(self):
        self._post(self._app.pick_region)

    def clear_shot(self):
        self._post(self._app.set_pending_shot, None)

    def toggle_compact(self):
        self._post(self._app.toggle_compact)

    def hide(self):
        self._post(self._app.hide_by_button)

    def hide_ok(self):
        self._post(self._app.hide_confirmed)

    def click_through(self, on):
        self._post(self._app.set_click_through, bool(on))

    def quit(self):
        self._post(self._app.leave)

    def font(self, delta):
        S.update(text_px=int(S.text_px) + (1 if int(delta) > 0 else -1))


_CREATE_LOCK = threading.Lock()


class PageWindow:
    """Окно со страницей из app/web. Можно создавать и до запуска цикла окон, и из рабочего потока после него."""

    page, title = "index.html", TITLE
    min_w, min_h = 360, 200
    bridge = PageBridge

    def __init__(self, app, rect=None):
        import webview
        self.app = app
        self.webview = webview
        self.ready = False
        self.closed = False
        self._q = []
        self._keys = {}
        self._cv = threading.Condition()
        self._hwnd = None
        self._tracking = False
        self.visible = True
        x, y, w, h = rect or self.initial_rect()
        self.win = self._create(webview,
            self.title, url=os.path.join(WEB_DIR, self.page), js_api=self.bridge(app, self), width=w, height=h, x=x, y=y,
            frameless=True, on_top=True, transparent=True, easy_drag=False, min_size=(200, 40),
            background_color="#303339", text_select=True, shadow=False, focus=True)
        threading.Thread(target=self._sender, daemon=True, name="web-send").start()

    def _create(self, webview, *args, **kwargs):
        """create_window с подпиской на события ДО показа. Окно, созданное после запуска цикла окон, create_window
        показывает сразу — подписка после него опаздывает, и на панели задач мелькнула бы кнопка."""
        def make(*a, **k):
            win = self.win = real(*a, **k)
            win.events.before_show += self._before_show
            win.events.loaded += self._on_loaded
            win.events.closed += self._on_closed
            win.events.closing += self._on_closing
            return win
        with _CREATE_LOCK:
            real, webview.Window = webview.Window, make
            try:
                return webview.create_window(*args, **kwargs)
            finally:
                webview.Window = real

    def initial_rect(self):
        """По центру экрана, в логических пикселях (движок окна сам умножит на масштаб)."""
        w, h = self.size
        sc = system_scale()
        sw, sh = user32.GetSystemMetrics(0) / sc, user32.GetSystemMetrics(1) / sc
        w, h = min(w, int(sw) - 40), min(h, int(sh) - 80)
        return int((sw - w) / 2), max(10, int((sh - h) / 2)), int(w), int(h)

    def _before_show(self):
        """В потоке окна, до первого показа: без кнопки на панели задач и в Alt+Tab, невидимо для захвата экрана."""
        try:
            h = self.hwnd
            if h:
                winsys.ensure_tool_window(h)
                clear_backdrop(h)
                self._clear_base()
                g = getattr(self.app, "guard", None)
                if g is not None:
                    g.apply(h)
        except Exception as e:
            print("[окно] подготовка окна:", e)

    def _clear_base(self):
        """Основа окна — чёрная: для Windows это «прозрачно». Иначе под страницей остаётся серый цвет окон Windows,
        и полупрозрачный фон показывает его, а не то, что за окном. Только в потоке окна."""
        from System.Drawing import Color
        form = self.win.native
        if form is not None:
            form.BackColor = Color.Black

    def _on_loaded(self):
        pass

    def _on_closing(self):
        """False — не закрывать. В потоке окна."""
        return True

    def _on_closed(self):
        with self._cv:
            self.closed = True
            self._cv.notify()

    def on_ready(self):
        self.mark_ready()

    def mark_ready(self):
        with self._cv:
            self.ready = True
            self._cv.notify()

    # ---------------------------------------------------------------- события в окно
    def send(self, name, payload=None, key=None):
        """key — заменить ещё не отправленное событие с тем же ключом (строка состояния, печать ответа).
        Фразы (app/phrase.py) здесь переводятся на язык программы."""
        payload = translate(payload)
        with self._cv:
            if key is not None and key in self._keys and self._keys[key] < len(self._q):
                self._q[self._keys[key]] = [name, payload]
            else:
                if key is not None:
                    self._keys[key] = len(self._q)
                self._q.append([name, payload])
            self._cv.notify()

    def _sender(self):
        while True:
            with self._cv:
                while not (self.ready and self._q) and not self.closed:
                    self._cv.wait()
                if self.closed:
                    return
                batch, self._q, self._keys = self._q, [], {}
            js = "window.ui&&ui.recv(" + json.dumps(batch, ensure_ascii=False) + ")"
            try:
                self.win.run_js(js)
            except Exception as e:
                print("[окно] не удалось передать в окно:", e)
            time.sleep(0.012)

    # ---------------------------------------------------------------- окно Windows
    @property
    def hwnd(self):
        h = self._hwnd
        if h and user32.IsWindow(h) and _title(h) == self.title and is_own_window(h):
            return h
        for h in winsys.process_windows(os.getpid(), visible_only=False):
            if _title(h) == self.title and is_own_window(h):
                self._hwnd = h
                return h
        return None

    def scale(self):
        h = self.hwnd
        try:
            return (user32.GetDpiForWindow(h) if h else 96) / 96.0 or 1.0
        except Exception:
            return 1.0

    def rect(self):
        h = self.hwnd
        return winsys.window_rect(h) if h else None

    def set_rect(self, x, y, w, h):
        hw = self.hwnd
        if hw:
            # SWP_NOZORDER | SWP_NOACTIVATE
            user32.SetWindowPos(hw, None, int(x), int(y), int(w), int(h), 0x0004 | 0x0010)

    def show(self):
        self.visible = True
        try:
            self.win.show()
        except Exception as e:
            print("[окно] show:", e)
        h = self.hwnd
        if h:
            user32.SetWindowPos(h, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # HWND_TOPMOST, NOSIZE|NOMOVE|NOACTIVATE

    def hide(self):
        self.visible = False
        try:
            self.win.hide()
        except Exception as e:
            print("[окно] hide:", e)

    def unminimize(self):
        """Win+D / «свернуть все» сворачивают и наше окно — разворачиваем обратно."""
        h = self.hwnd
        if h and self.visible and user32.IsIconic(h):
            user32.ShowWindow(h, 9)  # SW_RESTORE
            user32.SetWindowPos(h, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)

    def focus(self):
        h = self.hwnd
        if h:
            winsys.force_foreground(h)
        self.send("focus", {})

    def destroy(self):
        try:
            self.win.destroy()
        except Exception:
            pass

    # ---------------------------------------------------------------- перетаскивание / размер
    def track(self, kind):
        if self._tracking or not self.hwnd:
            return
        self._tracking = True
        threading.Thread(target=self._track, args=(kind,), daemon=True, name="web-drag").start()

    def _track(self, kind):
        try:
            h = self.hwnd
            x0, y0, x1, y1 = winsys.window_rect(h)
            cx0, cy0 = cursor_pos()
            sc = self.scale()
            mw, mh = int(self.min_w * sc), int(self.min_h * sc)
            moved = False
            while user32.GetAsyncKeyState(0x01) & 0x8000:  # левая кнопка ещё нажата
                cx, cy = cursor_pos()
                dx, dy = cx - cx0, cy - cy0
                if dx or dy:
                    moved = True
                if kind == "move":
                    user32.SetWindowPos(h, None, x0 + dx, y0 + dy, 0, 0, 0x0001 | 0x0004 | 0x0010)
                else:
                    L, T, R, B = x0, y0, x1, y1
                    if "l" in kind:
                        L = min(x0 + dx, x1 - mw)
                    if "r" in kind:
                        R = max(x1 + dx, x0 + mw)
                    if "b" in kind:
                        B = max(y1 + dy, y0 + mh)
                    user32.SetWindowPos(h, None, L, T, R - L, B - T, 0x0004 | 0x0010)
                time.sleep(0.008)
            if moved:
                self.on_moved()
        except Exception as e:
            print("[окно] перетаскивание:", e)
        finally:
            self._tracking = False

    def on_moved(self):
        pass


class WebWindow(PageWindow):
    """Главное окно."""

    min_w, min_h = MIN_W, MIN_H
    bridge = Bridge

    def initial_rect(self):
        return self.app.initial_rect()

    def start(self):
        """Цикл окон — в главном потоке, до закрытия главного окна."""
        storage = os.path.join(WORKDIR, "webview")
        os.makedirs(storage, exist_ok=True)
        self.webview.start(gui="edgechromium", private_mode=True, storage_path=storage, debug=False)

    def _on_loaded(self):
        """Страница загрузилась: файлы, перетащенные в окно, — с полными путями (их даёт только pywebview)."""
        try:
            from webview.dom import DOMEventHandler

            def on_drop(e):
                files = (e.get("dataTransfer") or {}).get("files") or []
                paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
                if paths:
                    self.app.ui_q.put(("call", lambda: self.app.attach_files(paths)))
            self.win.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
        except Exception as e:
            print("[📎] перетаскивание файлов недоступно:", e)

    def _on_closing(self):
        return self.app.may_close()

    def _on_closed(self):
        super()._on_closed()
        self.app.ui_q.put(("call", self.app._quit))

    def on_ready(self):
        first = not self.ready
        self.app.ui_q.put(("call", self.app.web_ready))
        if first:
            print("[окно] новый интерфейс готов")

    def on_moved(self):
        self.app.ui_q.put(("call", self.app._save_geometry))

    def refresh_backdrop(self):
        """Windows возвращает подложку при смене своей темы — убираем снова."""
        h = self.hwnd
        if h:
            clear_backdrop(h)

    def set_click_through(self, on):
        """Клики сквозь окно: мышка действует на программу под ним."""
        h = self.hwnd
        if not h:
            return False
        ex = user32.GetWindowLongW(h, -20)
        if on:
            user32.SetWindowLongW(h, -20, ex | 0x20 | 0x80000)         # WS_EX_TRANSPARENT | WS_EX_LAYERED
            user32.SetLayeredWindowAttributes(h, 0, 255, 2)
        else:
            user32.SetWindowLongW(h, -20, ex & ~(0x20 | 0x80000))
        g = getattr(self.app, "guard", None)
        if g is not None:
            g.apply(h)      # смена вида окна не должна снять невидимость
        return True
