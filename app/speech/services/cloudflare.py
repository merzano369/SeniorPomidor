# -*- coding: utf-8 -*-
"""Cloudflare Workers AI: Whisper large-v3-turbo. https://developers.cloudflare.com/workers-ai/models/whisper-large-v3-turbo"""

import base64
import json
import re

from ...phrase import phrase
from .base import KEY, LIMIT, NET, RATE, Refusal, Service, cut_prompt, plain_segments, to_wav
from . import usage
from .usage import UTC, Limit

URL = "https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/@cf/openai/whisper-large-v3-turbo"
NEURONS_PER_DAY, NEURONS_PER_MINUTE = 10_000, 46.63


def parse_vtt(vtt):
    """WebVTT → [(start, end, текст)]."""
    def sec(t):
        out = 0.0
        for part in t.replace(",", ".").split(":"):
            out = out * 60 + float(part)
        return out
    out = []
    for block in re.split(r"\n\s*\n", (vtt or "").replace("\r", "")):
        m = re.search(r"([\d:.,]+)\s*-->\s*([\d:.,]+)[^\n]*\n(.+)", block, re.S)
        if m:
            out.append((sec(m[1]), sec(m[2]), " ".join(m[3].split())))
    return out


class Cloudflare(Service):
    id = "cloudflare"
    title = "Cloudflare"
    about = "Whisper large-v3-turbo"
    keys = (("cloudflare", "Токен Cloudflare"), ("cloudflare_account", "Account ID"))
    url = "https://dash.cloudflare.com/?to=/:account/ai/workers-ai"

    def model(self):
        return "whisper-large-v3-turbo"

    def limits(self, known):
        return (Limit("seconds", NEURONS_PER_DAY / NEURONS_PER_MINUTE * 60, UTC),)

    def refusal(self, status, body):
        codes = set(re.findall(r'"code"\s*:\s*(\d+)', body))
        if status == 429:                       # 3036 — кончились сутки, 3040 — серверы заняты
            return (NET, 0) if "3040" in codes else (LIMIT, usage.day_bounds(UTC, usage.clock())[1]) if "3036" in codes else None
        if codes & {"7000", "7003", "9109", "10000", "10001"}:      # нет такого аккаунта или токен не подходит
            return KEY, 0
        return None

    def transcribe(self, audio, language, terms):
        token, account = self.checked_keys()
        if not re.fullmatch(r"[0-9a-fA-F]{32}", account):
            raise Refusal(KEY, phrase("Account ID — это 32 знака, скопируй его заново"))
        body = {"audio": base64.b64encode(to_wav(audio)).decode("ascii"), "task": "transcribe",
                "condition_on_previous_text": False, **({"language": language} if language else {}),
                **({"initial_prompt": cut_prompt(", ".join(terms), 200)} if terms else {})}
        data, _ = self.send(len(audio) / RATE, URL.format(account=account), json.dumps(body).encode("utf-8"),
                            {"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
        got = data.get("result")
        if not isinstance(got, dict):
            raise Refusal(NET, phrase("ответ не разобрать"))
        return (plain_segments(got.get("segments")) or parse_vtt(got.get("vtt")) or [(0, len(audio) / RATE, got.get("text") or "")],
                language or str((got.get("transcription_info") or {}).get("language") or "").lower())


service = Cloudflare()
