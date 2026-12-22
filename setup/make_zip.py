# Собирает Zip/senior_pomidor.zip: только исходники для друзей (без .venv, workspace, tests, документов для разработки).
import os
import sys
import zipfile

ROOT = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "Zip", "senior_pomidor.zip")
FILES = ["overlay.py", "requirements.txt", "Установить.bat", "Удалить.bat", "start.bat", "README.md", "README.ru.md", "README.uk.md",
         "КАК ЗАПУСТИТЬ.txt", "Промпт для конспекта.txt"]
os.makedirs(os.path.dirname(OUT), exist_ok=True)
tmp = OUT + ".tmp"
with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
    for f in FILES:
        z.write(os.path.join(ROOT, f), "senior_pomidor/" + f)
    z.write(os.path.join(ROOT, "setup", "install.ps1"), "senior_pomidor/setup/install.ps1")
    for name in sorted(os.listdir(os.path.join(ROOT, "app"))):
        p = os.path.join(ROOT, "app", name)
        if os.path.isfile(p) and name.endswith((".py", ".sql", ".ico", ".png")):
            z.write(p, "senior_pomidor/app/" + name)
    for name in sorted(os.listdir(os.path.join(ROOT, "app", "locales"))):   # переводы (украинский, английский)
        z.write(os.path.join(ROOT, "app", "locales", name), "senior_pomidor/app/locales/" + name)
    web = os.path.join(ROOT, "app", "web")      # окно программы: страница, стили, шрифты значков, формулы
    for dirpath, _dirs, files in os.walk(web):
        for name in sorted(files):
            p = os.path.join(dirpath, name)
            z.write(p, "senior_pomidor/" + os.path.relpath(p, ROOT).replace(os.sep, "/"))
os.replace(tmp, OUT)
with zipfile.ZipFile(OUT) as z:
    for i in z.infolist():
        print(f"{i.file_size:>8}  {i.filename}")
    print("проверка архива:", z.testzip() or "ок")
print("архив:", OUT, os.path.getsize(OUT), "байт")
