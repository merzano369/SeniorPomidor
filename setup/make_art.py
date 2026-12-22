# -*- coding: utf-8 -*-
"""Все картинки программы из одного значка (запуск: .venv\\Scripts\\python.exe setup\\make_art.py).
Источник — design/icon/senior-pomidor-icon.ico (готовый значок) и icon_2048.png (тот же рисунок из .svg, крупно).
  app/icon.ico, app/icon.png          — значок программы (ярлык, окна)
  design/branding/telegram_avatar_1024.png — аватарка канала (Telegram обрезает кругом)
  design/branding/icon_2048.png, icon_512.png — значок крупно (прозрачный фон)
  setup/wizard_large.png, wizard_small.png — картинки для окна EXE-установщика"""

import os
import shutil

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "design", "icon")
BG = (0x33, 0x37, 0x3D)          # фон значка


def out(*path):
    return os.path.join(ROOT, *path)


def main():
    os.makedirs(out("design", "branding"), exist_ok=True)
    big = Image.open(os.path.join(SRC, "icon_2048.png")).convert("RGBA")

    def icon(n):
        return big.resize((n, n), Image.LANCZOS)

    shutil.copyfile(os.path.join(SRC, "senior-pomidor-icon.ico"), out("app", "icon.ico"))
    icon(256).save(out("app", "icon.png"))
    big.save(out("design", "branding", "icon_2048.png"))
    icon(512).save(out("design", "branding", "icon_512.png"))
    avatar = Image.new("RGBA", (1024, 1024), BG + (255,))
    avatar.alpha_composite(icon(820), (102, 102))
    avatar.convert("RGB").save(out("design", "branding", "telegram_avatar_1024.png"))
    # окно установщика: высокая картинка слева (приветствие) и маленький значок справа вверху
    large = Image.new("RGBA", (328, 628), BG + (255,))
    large.alpha_composite(icon(260), (34, 184))
    large.convert("RGB").save(out("setup", "wizard_large.png"))
    small = Image.new("RGBA", (110, 110), (255, 255, 255, 255))
    small.alpha_composite(icon(104), (3, 3))
    small.convert("RGB").save(out("setup", "wizard_small.png"))
    print("готово")


if __name__ == "__main__":
    main()
