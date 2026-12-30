"""Fusi orari IANA per il motore temporale (serve ``zoneinfo``, Python 3.9+). Dove manca, il servizio fornisce la sua ``Zona``."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .temporale import Zona

_ZERO = datetime(1970, 1, 1, tzinfo=timezone.utc)
_US = timedelta(microseconds=1)


def iana(nome: str) -> Zona:
    z = ZoneInfo(nome)
    return Zona(nome, lambda us: (_ZERO + timedelta(microseconds=us)).astimezone(z).utcoffset() // _US)
