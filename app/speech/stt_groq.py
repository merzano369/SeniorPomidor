# -*- coding: utf-8 -*-
"""Распознавание речи в облаке Groq (Whisper large-v3) — замена локальной модели для слабых компьютеров.

GroqWhisper повторяет ту часть faster_whisper.WhisperModel, которой пользуется stt.py (transcribe, detect_language).
Ключ — тот же, что у провайдера ответов Groq (workspace/api_keys.json); в журнал и в тексты ошибок он не попадает.

После отказа Groq какое-то время не спрашиваем (_pause): иначе каждая фраза ждала бы тайм-аута или ещё глубже
залезала в лимит. Пауза общая для команд и F7 — лимит у Groq один на весь аккаунт."""

import http.client
import io
import json
import ssl
import threading
import time
import urllib.request
import uuid
import wave
from types import SimpleNamespace

import numpy as np

from ..ai import providers
from ..config import S
from ..phrase import phrase

URL = "https://api.groq.com/openai/v1/audio/transcriptions"
RATE = 16000
TIMEOUT = 15
PROMPT_TOKENS = 200    # у Groq предел подсказки — 224 токена
PROMPT_CHARS = 890     # и 896 знаков
NET_PAUSE = 30         # нет связи или сервер сломался — столько секунд не пробуем
KEY_PAUSE = 600        # ключ не подошёл (новый ключ снимает паузу сразу)
LIMIT_PAUSE = 60       # лимит, а retry-after не прислали

NO_KEY = "Нет ключа Groq — распознаю на компьютере. Ключ: настройки → «Модели ИИ» → другой провайдер → Groq."
BAD_KEY = "Ключ Groq не подходит — распознаю на компьютере."
LIMIT = "Лимит запросов Groq исчерпан — пока распознаю на компьютере."
DOWN = "Groq недоступен — распознаю на компьютере."

# verbose_json называет язык словом («Ukrainian»), а программе нужен код
LANG_CODES = {name: code for code, name in (p.split(":") for p in (
    "en:english zh:chinese de:german es:spanish ru:russian ko:korean fr:french ja:japanese pt:portuguese tr:turkish "
    "pl:polish ca:catalan nl:dutch ar:arabic sv:swedish it:italian id:indonesian hi:hindi fi:finnish vi:vietnamese "
    "he:hebrew uk:ukrainian el:greek ms:malay cs:czech ro:romanian da:danish hu:hungarian ta:tamil no:norwegian "
    "th:thai ur:urdu hr:croatian bg:bulgarian lt:lithuanian la:latin mi:maori ml:malayalam cy:welsh sk:slovak "
    "te:telugu fa:persian lv:latvian bn:bengali sr:serbian az:azerbaijani sl:slovenian kn:kannada et:estonian "
    "mk:macedonian br:breton eu:basque is:icelandic hy:armenian ne:nepali mn:mongolian bs:bosnian kk:kazakh "
    "sq:albanian sw:swahili gl:galician mr:marathi pa:punjabi si:sinhala km:khmer sn:shona yo:yoruba so:somali "
    "af:afrikaans oc:occitan ka:georgian be:belarusian tg:tajik sd:sindhi gu:gujarati am:amharic yi:yiddish lo:lao "
    "uz:uzbek fo:faroese ps:pashto tk:turkmen nn:nynorsk mt:maltese sa:sanskrit lb:luxembourgish my:myanmar "
    "bo:tibetan tl:tagalog mg:malagasy as:assamese tt:tatar haw:hawaiian ln:lingala ha:hausa ba:bashkir "
    "jw:javanese su:sundanese yue:cantonese").split())}


class GroqError(Exception):
    """notice — короткое сообщение для окна; paused — запроса не было, ждём конца паузы."""

    def __init__(self, message, notice=DOWN, status=0, paused=False):
        super().__init__(message)
        self.notice, self.status, self.paused = notice, status, paused


# ---------------------------------------------------------------- пауза после отказа

_lock = threading.Lock()
_pause = {"until": 0.0, "key": "", "notice": ""}
_ssl = None


def _set_pause(seconds, key, notice):
    with _lock:
        _pause.update(until=time.monotonic() + seconds, key=key, notice=notice)


def clear_pause():
    with _lock:
        _pause.update(until=0.0, key="", notice="")


def _check_pause(key):
    with _lock:
        left = _pause["until"] - time.monotonic()
        if left > 0 and _pause["key"] == key:
            raise GroqError(phrase("Groq на паузе ещё {n} с", n=f"{left:.0f}"), _pause["notice"], paused=True)


# ---------------------------------------------------------------- подготовка запроса

def to_wav(audio):
    """float32 −1…1, 16 кГц, моно → WAV int16 в памяти."""
    a = np.clip(np.nan_to_num(np.asarray(audio, dtype=np.float32)), -1, 1)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((a * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def build_prompt(initial_prompt=None, hotwords=None):
    """Подсказка: вступление + термины, не длиннее ~200 токенов (русский/украинский — ~2 буквы на токен,
    латиница — ~3, цифры и знаки — по одному). Лишнее отрезаем с конца по словам: свои подсказки пользователя стоят первыми."""
    text = " ".join(p.strip() for p in (initial_prompt, hotwords) if p and p.strip())
    tokens = 0.0
    for i, ch in enumerate(text):
        tokens += 0 if ch == " " else 1 if not ch.isalpha() else 0.34 if ch.isascii() else 0.5
        if tokens > PROMPT_TOKENS or i >= PROMPT_CHARS:
            return text[:i].rsplit(" ", 1)[0].rstrip(" ,")
    return text


def multipart(fields, wav):
    """→ (тело, Content-Type) для multipart/form-data."""
    boundary = "----SeniorPomidor" + uuid.uuid4().hex
    out = []
    for name, value in fields:
        out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode("utf-8"))
    out.append((f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
                "Content-Type: audio/wav\r\n\r\n").encode("ascii"))
    out += [wav, f"\r\n--{boundary}--\r\n".encode("ascii")]
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


def lang_code(name):
    low = (name or "").strip().lower()
    return LANG_CODES.get(low) or (low if low in LANG_CODES.values() else "")


def cut_silence(audio, params=None):
    """Вырезать паузы на своём компьютере — отправлять меньше секунд. Речи нет — пустой массив."""
    try:
        from .stt import import_whisper
        import_whisper()     # импорт — под общей блокировкой (см. stt.py)
        from faster_whisper.vad import get_speech_timestamps, VadOptions
        ts = get_speech_timestamps(audio, VadOptions(**(params or {})))
    except Exception as e:
        print("[groq] фильтр тишины не сработал, отправляю запись целиком:", e)
        return audio
    return np.concatenate([audio[t["start"]:t["end"]] for t in ts]) if ts else audio[:0]


# ---------------------------------------------------------------- запрос

def _post(audio, language=None, prompt="", ignore_pause=False):
    """Один запрос → разобранный verbose_json. Любой отказ — GroqError."""
    global _ssl
    key = providers.load_key("groq")
    if not key:
        raise GroqError(phrase("нет ключа Groq"), NO_KEY)
    if not key.isascii() or not key.isprintable() or " " in key:
        # проверяем сами: стандартная библиотека показала бы такой ключ в тексте ошибки
        raise GroqError(phrase("в ключе Groq лишние знаки — скопируй его заново"), BAD_KEY, 401)
    if not ignore_pause:
        _check_pause(key)
    fields = [("model", S.groq_stt_model), ("response_format", "verbose_json"), ("temperature", "0")]
    if language:
        fields.append(("language", language))
    if prompt:
        fields.append(("prompt", prompt))
    wav = to_wav(audio)
    body, ctype = multipart(fields, wav)
    req = urllib.request.Request(URL, data=body, method="POST", headers={
        "Content-Type": ctype, "User-Agent": "SeniorPomidor", "Authorization": f"Bearer {key}"})
    if _ssl is None:
        _ssl = ssl.create_default_context()
    t0 = time.monotonic()
    try:
        with providers.open_url(req, TIMEOUT, _ssl) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        if not isinstance(data, dict):
            raise ValueError("ответ не того вида")
    except providers.ProviderError as e:
        msg = str(e).replace(key, "•••")
        if e.status == 429:
            _set_pause(e.retry_after or LIMIT_PAUSE, key, LIMIT)
            raise GroqError(msg, LIMIT, 429) from None
        if e.status in (401, 403):
            _set_pause(KEY_PAUSE, key, BAD_KEY)
            raise GroqError(msg, BAD_KEY, e.status) from None
        if e.status == 0 or e.status >= 500:
            _set_pause(NET_PAUSE, key, DOWN)
        raise GroqError(msg, DOWN, e.status) from None
    except (OSError, ValueError, http.client.HTTPException) as e:   # связь оборвалась посреди ответа
        _set_pause(NET_PAUSE, key, DOWN)
        raise GroqError(phrase("Groq ответил непонятно: {err}", err=type(e).__name__)) from None
    clear_pause()
    print(f"[groq] {S.groq_stt_model}: {len(audio) / RATE:.1f} с звука ({len(wav) // 1024} КБ), "
          f"отправка + распознавание {time.monotonic() - t0:.2f} с")
    return data


class GroqWhisper:
    """Как WhisperModel из faster-whisper, только считает Groq."""

    def __init__(self, ignore_pause=False):
        self.ignore_pause = ignore_pause    # кнопка «Проверить Groq» спрашивает всегда

    def transcribe(self, audio, language=None, initial_prompt=None, hotwords=None, vad_filter=False,
                   vad_parameters=None, **ignored):
        """→ ([.text], .language). Без language язык определяет Groq тем же запросом; если вышел язык не из
        S.listen_languages — второй запрос, уже с первым разрешённым."""
        if vad_filter:
            audio = cut_silence(audio, vad_parameters)
        if len(audio) < RATE // 10:     # говорить было нечего
            return [], SimpleNamespace(language=language or "")
        prompt = build_prompt(initial_prompt, hotwords)
        data = _post(audio, language, prompt, self.ignore_pause)
        if not language:
            language = lang_code(data.get("language"))
            allowed = S.listen_languages
            if allowed and language not in allowed:
                language = allowed[0]
                data = _post(audio, language, prompt, self.ignore_pause)
        segs = [SimpleNamespace(text=s["text"]) for s in data.get("segments") or []
                if isinstance(s, dict) and s.get("text")]
        if not segs and data.get("text"):
            segs = [SimpleNamespace(text=data["text"])]
        return segs, SimpleNamespace(language=language)

    def detect_language(self, audio=None, **ignored):
        """→ (язык, вероятность, [(язык, вероятность)]) — для stt.pick_language. Язык не из разрешённых заменяется
        первым разрешённым: с ним и пойдёт следующий запрос."""
        lang = lang_code(_post(audio, ignore_pause=self.ignore_pause).get("language"))
        allowed = S.listen_languages
        if allowed and lang not in allowed:
            lang = allowed[0]
        return lang, 1.0, [(lang, 1.0)]


def check():
    """«Проверить Groq»: 2 секунды тихого гудка → (секунды, текст). Отказ — GroqError."""
    t = np.arange(RATE * 2) / RATE
    tone = (0.1 * np.sin(2 * np.pi * 330 * t)).astype(np.float32)
    lang = S.listen_languages[0] if S.listen_language == "auto" else S.listen_language
    t0 = time.monotonic()
    segs, _ = GroqWhisper(ignore_pause=True).transcribe(tone, language=lang)
    return time.monotonic() - t0, " ".join(s.text.strip() for s in segs).strip()
