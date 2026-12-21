# -*- coding: utf-8 -*-
"""Знакомство при первом запуске: три шага (страница app/web/welcome.html, макет design/mockups/05-welcome).
Пока окно открыто, F7, F8, F9 и F10 не выполняются, а нажимаются на картинке — их можно спокойно попробовать."""

import threading

from .config import S
from .hotkeys import display as key_display
from .webwin import PageBridge, PageWindow, WELCOME_TITLE


class WelcomeBridge(PageBridge):
    def close(self):
        self._post(self._window.close)


class WelcomeWindow(PageWindow):
    page, title, size = "welcome.html", WELCOME_TITLE, (680, 600)
    min_w, min_h = 680, 600
    bridge = WelcomeBridge

    def on_ready(self):
        from . import i18n
        self.send("init", {"i18n": {"lang": i18n.lang(), "dict": i18n.catalog(i18n.lang())},
                           "theme": self.app._theme_payload(), "protect": bool(S.protect),
                           "keys": {"listen": key_display(S.hotkey_listen), "talk": key_display(S.hotkey_talk),
                                    "region": key_display(S.hotkey_region), "toggle": key_display(S.hotkey_toggle)}})
        self.mark_ready()

    def on_key(self, action):
        """Нажата клавиша программы. → True, если окно знакомства её забрало."""
        if self.closed or not self.ready:
            return False
        self.send("key", {"action": action})
        return True

    def _on_closed(self):
        super()._on_closed()
        S.update(welcome_seen=True)

    def close(self):
        self.closed = True
        S.update(welcome_seen=True)
        threading.Thread(target=self.destroy, daemon=True).start()
