# Дизайн Senior Pomidor

Макеты, по которым сделаны окна программы. Открываются в браузере двойным щелчком.
Программа эти файлы не использует — это образец.

| Папка | Что показывает | Где в программе |
|---|---|---|
| `mockups/01-main-window` | главное окно: «Спросить», «Слушать», свёрнутое | `app/web/index.html`, `app.css`, `app.js` |
| `mockups/02-chat-menu` | меню чатов | там же (`#chats`) |
| `mockups/03-settings` | настройки | `app/web/settings.*`, содержимое — `app/ui/ui_settings.py` |
| `mockups/04-first-hide` | подсказка при первом прятанье | `app/web/index.html` (`#hideHint`) |
| `mockups/05-welcome` | знакомство при первом запуске | `app/web/welcome.*`, `app/ui/ui_welcome.py` |
| `mockups/06-listen-tab` | вкладка «Слушать»: разделы «Подсказки» и «Пара», выход во время записи | `app/web/pair.js`, `index.html`, `app.css`; посмотреть вживую — `tools/listen_demo.bat` |

`icon/` — значок программы. Поменялся рисунок — `icon_2048.png` и `.ico` сюда, потом
`.venv\Scripts\python.exe setup\make_art.py`: обновятся значок, картинки установщика и рекламные картинки в `branding/`.
