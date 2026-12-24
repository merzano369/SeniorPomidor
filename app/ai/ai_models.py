# -*- coding: utf-8 -*-
"""Кто может отвечать: подключённые сервисы и их модели. Общее для настроек («Модели ИИ») и окошка у поля вопроса.
Номер сервиса: "sub" — Claude по подписке, "api" — Claude по ключу, "antigravity" — аккаунт Google, остальные — providers.PROVIDERS."""

import re
import time
from concurrent.futures import ThreadPoolExecutor

from . import antigravity, providers
from .claude import find_claude
from ..config import S, load_api_key

CLAUDE_MODELS = [("sonnet", "Sonnet, умный и быстрый"), ("opus", "Opus, самый умный"), ("haiku", "Haiku, самый быстрый")]
API_MODELS = [("claude-sonnet-5-5", "Sonnet 5.5"), ("claude-opus-5-5", "Opus 5.5"), ("claude-haiku-5-5", "Haiku 5.5")]
CLAUDE = {"sub": ("subscription", "cli_model", CLAUDE_MODELS), "api": ("api", "api_model", API_MODELS)}

# модели из общего списка сервиса, которые не отвечают на вопросы: голос, картинки, поиск похожего, проверка текста
NOT_CHAT = re.compile(r"embed|whisper|tts|transcri|speech|audio|realtime|moderation|guard|rerank|dall-e|imagen|image|veo|sora|ocr", re.I)
LIST_LIVES = 600        # секунд список моделей сервиса не загружаем заново
RETRY = 20              # …а не загрузился — попробуем снова
_lists = {}             # (адрес, есть ли ключ) → (когда загружен, модели или None — не получилось)


def service():
    return {"subscription": "sub", "api": "api", "antigravity": "antigravity"}.get(S.backend, S.provider)


def screen_key():
    """Настройка «снимок к F7»: у Antigravity своя — картинка там заметно задерживает ответ."""
    return "agy_listen_screen" if S.backend == "antigravity" else "listen_screen"


def choose(sid, model=""):
    """Отвечает другой сервис или модель. Адрес и модели прежнего сервиса запоминаются — вернёшься, и они на месте."""
    if sid in CLAUDE:
        backend, key, _ = CLAUDE[sid]
        S.update(backend=backend, **({key: model} if model else {}))
        return
    if sid == "antigravity":
        S.update(backend=sid, agy_model=model)
        return
    vals = {"backend": "provider", "provider": sid}
    if sid != S.provider:
        vals["provider_saved"] = {**S.provider_saved, S.provider: {k: S.get(k) for k in providers.OWN}}
        vals.update(providers.own_settings(sid))
    if model:
        vals["provider_model"] = "" if model == providers.BY_ID[sid].model else model
    S.update(**vals)


def _load(cfg):
    key = (cfg["base_url"], bool(cfg["key"]))
    try:
        # программа с моделью на этом компьютере отвечает сразу или не запущена
        _lists[key] = time.time(), providers.list_models(cfg, timeout=8 if cfg["needs_key"] else 2)
    except Exception as e:
        print(f"[модели] {cfg['id']}: список не загрузился: {e}")
        _lists[key] = time.time(), None


def _cached(cfg):
    at, ids = _lists.get((cfg["base_url"], bool(cfg["key"])), (0, None))
    return (True, ids) if time.time() - at < (LIST_LIVES if ids else RETRY) else (False, None)


def _antigravity(load, now):
    """Строка Antigravity. Не вошли в аккаунт — её нет, если только он не выбран."""
    cli = antigravity.find_agy()
    if not cli:
        return []
    if load:
        antigravity.load_models(cli)
    asked, found = antigravity.known_models()
    if asked and not found and now != "antigravity":
        return []
    models = {"": "Как в Antigravity", **{m: name for m, (name, _) in (found or {}).items()}}
    models.setdefault(S.agy_model, S.agy_model)
    return [{"id": "antigravity", "title": "Antigravity", "model": S.agy_model, "models": [list(m) for m in models.items()],
             "state": "" if found else "error" if asked else "loading"}]


def choices(load=False):
    """Для окошка выбора: что подключено и какие там модели. load — загрузить списки сервисов из интернета (долго,
    только не в потоке окна); без него — то, что известно сразу, а сервис помечен loading."""
    now, out = service(), []
    for sid, title, ready in (("sub", "Claude", find_claude), ("api", "Claude по ключу", load_api_key)):
        if ready():
            _, key, models = CLAUDE[sid]
            ids = [m for m, _ in models]
            extra = [(S.get(key), S.get(key))] if S.get(key) not in ids else []
            out.append({"id": sid, "title": title, "model": S.get(key), "models": [list(m) for m in models + extra], "state": ""})
    out += _antigravity(load, now)
    cfgs = [c for c in (providers.config(p.id) for p in providers.PROVIDERS) if c["base_url"] and (c["key"] or not c["needs_key"])]
    if load:
        todo = [c for c in cfgs if not _cached(c)[0]]
        if todo:
            with ThreadPoolExecutor(len(todo)) as pool:
                list(pool.map(_load, todo))
    for c in cfgs:
        done, ids = _cached(c)
        if not c["needs_key"] and not ids and c["id"] != now:
            continue                    # Ollama и LM Studio показываем, только когда они запущены
        chat = [m for m in ids or [] if not NOT_CHAT.search(m)]
        # модель этого сервиса и стандартная — первыми, если они есть в списке (или списка нет); та, что отвечает сейчас, — всегда
        known = [m for m in (c["model"], providers.BY_ID[c["id"]].model) if m and (not ids or m in ids or c["id"] == now and m == c["model"])]
        out.append({"id": c["id"], "title": c["title"], "model": c["model"], "models": [[m, m] for m in dict.fromkeys(known + chat)],
                    "state": "" if ids else "error" if done else "loading"})
    return {"service": now, "groups": sorted(out, key=lambda g: g["id"] != now)}
