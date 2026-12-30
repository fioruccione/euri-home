"""Estrazione di date e orari da testo italiano.

Derivato da Euri ``core/time_parser.py`` e ``utils/date_utils.py`` (commit f59ad17),
Apache-2.0. Modifiche per Euri Home:
- l'ora corrente arriva dalla porta ``Clock`` invece che da ``datetime.now``;
- il fuso orario e' un parametro (default Europe/Rome, con ``zoneinfo``) invece
  di ``config.TIMEZONE`` (pytz);
- loguru -> logging.
Strategia e regole invariate (anomalie note B2, B3, B4 del rapporto F0, da decidere).
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, tzinfo
from zoneinfo import ZoneInfo

import dateparser

from ..ports import SYSTEM_CLOCK, Clock

logger = logging.getLogger("euri_core.time_parser")

ROME = ZoneInfo("Europe/Rome")

# ----------------------------------------------------------------- date_utils

def _normalize_italian_time(text: str) -> str:
    """Normalizza espressioni orarie colloquiali prima di dateparser.

    Es: "7 e 45 minuti" -> "7:45", "una e mezza" -> "1:30", "7 e un quarto" -> "7:15".
    """
    text = re.sub(r"\b(alle?\s+|le\s+)(\d{1,2})\.(\d{2})\b", r"\2:\3", text, flags=re.IGNORECASE)
    text = re.sub(r"\balle?\s+(\d{1,2}:\d{2})\b", r"\1", text, flags=re.IGNORECASE)
    if re.search(r"\d{1,2}:\d{2}", text):
        text = re.sub(r"\b(mattina|pomeriggio|sera|notte)\b", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\b(\d{1,2})\s+e\s+(\d{1,2})\s+minuti?\b", r"\1:\2", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(\d{1,2})\s+e\s+mezza\b", r"\1:30", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(\d{1,2})\s+e\s+un\s+quarto\b", r"\1:15", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(\d{1,2})\s+e\s+tre\s+quarti\b", r"\1:45", text, flags=re.IGNORECASE)
    text = re.sub(r"\balle?\s+(\d{1,2})\b(?!\s*[:\d])", r"\1:00", text, flags=re.IGNORECASE)
    return text


def now(*, clock: Clock = SYSTEM_CLOCK, tz: tzinfo = ROME) -> datetime:
    return clock.now(tz)


def parse_italian_date(
    text: str,
    reference: datetime | None = None,
    *,
    clock: Clock = SYSTEM_CLOCK,
    tz: tzinfo = ROME,
) -> datetime | None:
    """Testo italiano -> datetime ("lunedì", "domani", "il 3 aprile alle 15")."""
    ref = reference or now(clock=clock, tz=tz)
    text = _normalize_italian_time(text)
    return dateparser.parse(
        text,
        languages=["it"],
        settings={
            "RETURN_AS_TIMEZONE_AWARE": True,
            "TIMEZONE": getattr(tz, "key", None) or str(tz),
            "RELATIVE_BASE": ref,
            "PREFER_DATES_FROM": "future",
        },
    )


def to_timestamp(dt: datetime | None) -> float | None:
    if dt is None:
        return None
    return dt.timestamp()


def from_timestamp(ts: float | None, *, tz: tzinfo = ROME) -> datetime | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=tz)


# Giorni e mesi espliciti: strftime('%A'/'%B') dipende dal locale di sistema.
_GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
_MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
         "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]


def format_datetime(dt: datetime | None) -> str:
    if dt is None:
        return "nessuna scadenza"
    return f"{dt.day} {_MESI[dt.month - 1]} {dt.year} alle {dt.strftime('%H:%M')}"


def format_datetime_full(dt: datetime | None) -> str:
    """Es. "sabato 13 giugno 2026, ore 17:18"; dt.weekday(): 0 = lunedì."""
    if dt is None:
        return "data sconosciuta"
    return (f"{_GIORNI[dt.weekday()]} {dt.day} {_MESI[dt.month - 1]} {dt.year}, "
            f"ore {dt.strftime('%H:%M')}")


# ----------------------------------------------------------------- time_parser

_DAY_RE = re.compile(
    r"\b(domani|dopodomani|stamani|stamattina|stasera|stanotte|oggi"
    r"|lunedì|martedì|mercoledì|giovedì|venerdì|sabato|domenica"
    r"|il\s+\d{1,2}(?:\s+\w+)?|(?:tra|fra)\s+\d+\s+giorn[io])\b",
    re.IGNORECASE,
)
_CLOCK_RE = re.compile(r"\b(\d{1,2}:\d{2})\b")
_RELATIVE_RE = re.compile(
    r"\b(?:tra|fra)\s+\d+\s+(?:minut[io]|or[ae]|second[io]|giorn[io]|settiman[ae])\b",
    re.IGNORECASE,
)
_FRAGMENT_RE = re.compile(
    r"\b(?:entro|alle?|le|domani|dopodomani|stamani|stamattina|stasera|stanotte|oggi"
    r"|lunedì|martedì|mercoledì|giovedì|venerdì|sabato|domenica"
    r"|la\s+prossima?\s+\w+|il\s+\d+)"
    r"(?:\s+\w+){0,4}",
    re.IGNORECASE,
)
# Numeri in lettere convertiti SOLO davanti a un'unita' di tempo ("tra tre minuti").
_WORD_NUM = {
    "un": 1, "uno": 1, "una": 1, "due": 2, "tre": 3, "quattro": 4, "cinque": 5,
    "sei": 6, "sette": 7, "otto": 8, "nove": 9, "dieci": 10, "undici": 11,
    "dodici": 12, "quindici": 15, "venti": 20, "trenta": 30, "quaranta": 40, "sessanta": 60,
}
_TIME_UNIT = r"minut[io]|or[ae]|second[io]|giorn[io]|settiman[ae]|mes[ei]"
_WORDNUM_RE = re.compile(
    r"\b(" + "|".join(sorted(_WORD_NUM, key=len, reverse=True)) + r")\b['\s]+(" + _TIME_UNIT + r")\b",
    re.IGNORECASE,
)


def _digitize_relative_words(text: str) -> str:
    """'tra tre minuti'->'tra 3 minuti', "tra un'ora"->'tra 1 ora', "mezz'ora"->'30 minuti'."""
    text = re.sub(r"\bmezz[a']?\s*(or[ae])\b", "30 minuti", text, flags=re.IGNORECASE)
    return _WORDNUM_RE.sub(lambda m: f"{_WORD_NUM[m.group(1).lower()]} {m.group(2)}", text)


def extract_due_date(
    text: str, *, clock: Clock = SYSTEM_CLOCK, tz: tzinfo = ROME,
) -> datetime | None:
    """Cerca un riferimento temporale futuro nel testo; None se non c'e'."""
    ref = now(clock=clock, tz=tz)

    def parse(fragment: str):
        return parse_italian_date(fragment, reference=ref, clock=clock, tz=tz)

    normalized = _normalize_italian_time(text)
    normalized = re.sub(r"\bfra\b", "tra", normalized, flags=re.IGNORECASE)
    normalized = _digitize_relative_words(normalized)

    # 1. Espressioni relative ("tra 2 minuti", "tra 3 giorni")
    m = _RELATIVE_RE.search(normalized)
    if m:
        result = parse(m.group(0))
        if result and result > ref:
            logger.debug("Data relativa %r: %s", m.group(0), result)
            return result

    # 2. Giorno + orario trovati separatamente
    day_m = _DAY_RE.search(normalized)
    clock_m = _CLOCK_RE.search(normalized)
    if day_m and clock_m:
        day_str = re.sub(r"^\s*il\s+", "", day_m.group(0), flags=re.IGNORECASE).strip()
        candidate = f"{day_str} {clock_m.group(0)}"
        result = parse(candidate)
        if result and result > ref:
            logger.debug("Giorno+ora %r: %s", candidate, result)
            return result

    # 3. Solo orario -> prossimo futuro
    if clock_m:
        result = parse(clock_m.group(0))
        if result and result > ref:
            return result

    # 4. Solo giorno
    if day_m:
        result = parse(day_m.group(0))
        if result and result > ref:
            return result

    # 5. Frammento generico
    for m in _FRAGMENT_RE.finditer(normalized):
        result = parse(m.group(0).strip())
        if result and result > ref:
            return result
    return None


def resolve_relative_date(
    text: str, *, clock: Clock = SYSTEM_CLOCK, tz: tzinfo = ROME,
) -> datetime | None:
    return parse_italian_date(text, reference=now(clock=clock, tz=tz), clock=clock, tz=tz)
