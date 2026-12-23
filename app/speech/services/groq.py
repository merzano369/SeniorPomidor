# -*- coding: utf-8 -*-
"""Groq: Whisper large-v3 / large-v3-turbo. https://console.groq.com/docs/speech-to-text"""

import uuid

from ...config import S
from .base import Service, cut_prompt, plain_segments, to_wav, RATE
from . import usage
from .usage import DAY, HOUR, MINUTE, Limit

URL = "https://api.groq.com/openai/v1/audio/transcriptions"
PROMPT_TOKENS, PROMPT_CHARS = 200, 890      # пределы Groq — 224 токена и 896 знаков
HIGH_LEVEL = 2000                           # столько запросов в сутки в заголовке ответа — действуют повышенные лимиты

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


def lang_code(name):
    low = (name or "").strip().lower()
    return LANG_CODES.get(low) or (low if low in LANG_CODES.values() else "")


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


class Groq(Service):
    id = "groq"
    title = "Groq"
    about = "Whisper large-v3"
    keys = (("groq", "Ключ Groq"),)
    url = "https://console.groq.com/keys"
    min_seconds = 10

    def model(self):
        return S.groq_stt_model

    def limits(self, known):
        day = known.get("requests_per_day") or 0
        high = day >= HIGH_LEVEL
        return (Limit("requests", 20 if high else 10, MINUTE), Limit("requests", day if high else 100, DAY, 60),
                Limit("seconds", 7200 if high else 1800, HOUR, 150), Limit("seconds", 28800 if high else 7200, DAY, 600))

    def ask(self, audio, language, prompt=""):
        """Один запрос с готовой подсказкой (её пишут и голосовые команды — stt_groq.py)."""
        key, = self.checked_keys()
        fields = [("model", self.model()), ("response_format", "verbose_json"), ("temperature", "0")]
        fields += [(k, v) for k, v in (("language", language), ("prompt", cut_prompt(prompt, PROMPT_TOKENS, PROMPT_CHARS))) if v]
        body, ctype = multipart(fields, to_wav(audio))
        data, headers = self.send(len(audio) / RATE, URL, body, {"Content-Type": ctype, "Authorization": f"Bearer {key}"})
        day = headers.get("x-ratelimit-limit-requests") or ""
        if day.isdigit():
            usage.learn(self, requests_per_day=int(day))
        return (plain_segments(data.get("segments")) or [(0, len(audio) / RATE, data.get("text") or "")],
                language or lang_code(data.get("language")))

    def transcribe(self, audio, language, terms):
        return self.ask(audio, language, ", ".join(terms))


service = Groq()
