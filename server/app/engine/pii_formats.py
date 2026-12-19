"""Private data found by its shape: formats with a check digit (IBAN, codice
fiscale, partita IVA, card) or a strict shape (mail, phone, GPS pair), and
credentials inside a URL.

Pure functions, used by app.engine.masking as its source 1 (URL credentials
are source 0, a secret). Each check is here and not in a model because a
check digit is exact: a model would only add mistakes.
"""
from __future__ import annotations

import re

_EMAIL = re.compile(
    r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![\w-])")
_URL_CREDENTIALS = re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]*://([^\s:/@]+:[^\s/@]+)@")
_IBAN = re.compile(
    r"\b[A-Z]{2}\d{2}(?:[A-Z0-9]{11,30}|(?: [A-Z0-9]{4}){2,7}(?: [A-Z0-9]{1,4})?)\b")
_OMOCODE = "0-9LMNPQRSTUVlmnpqrstuv"
_TAXCODE = re.compile(
    rf"\b[A-Za-z]{{6}}[{_OMOCODE}]{{2}}[A-EHLMPRSTa-ehlmprst][{_OMOCODE}]{{2}}"
    rf"[A-Za-z][{_OMOCODE}]{{3}}[A-Za-z]\b")
_VAT = re.compile(r"(?<![\w])(IT ?)?(\d{11})(?!\w)")
_VAT_CONTEXT = re.compile(r"(?i)(p\.?\s?iva|partita\s+iva|\bvat\b|\biva\b)")
# Digits in one run, or grouped as printed on a card: 4-4-4-4(-3), Amex
# 4-6-5, Diners 4-6-4. A 5-8 split is an id, not a card.
_CARD = re.compile(
    r"(?<![\d\w])(?:\d{13,19}|\d{4}([ -])\d{4}\1\d{4}\1\d{4}(?:\1\d{3})?"
    r"|\d{4}([ -])\d{6}\2\d{4,5})(?![\d\w])")
# (first digits low, high, lengths) of the networks. One number in ten passes
# Luhn by chance: without these a memory chunk id (20261216214258) was a card.
_MAESTRO = tuple(range(13, 20))
_CARD_RANGES = (
    (4, 4, (13, 16, 19)),                                   # Visa
    (51, 55, (16,)), (2221, 2720, (16,)),                   # Mastercard
    (34, 34, (15,)), (37, 37, (15,)),                       # American Express
    (300, 305, (14,)), (36, 36, (14,)), (38, 39, (14, 16)),  # Diners
    (6011, 6011, (16, 19)), (644, 649, (16, 19)), (65, 65, (16, 19)),  # Discover
    (3528, 3589, (16, 19)),                                 # JCB
    (62, 62, (16, 17, 18, 19)),                             # UnionPay
    (50, 50, _MAESTRO), (56, 58, _MAESTRO), (639, 639, _MAESTRO), (67, 67, _MAESTRO),
)
# International (+code), Italian mobile, landline with a separator after the
# area code. Nothing looser: an order number, a date or a row of decimals
# (``345.678 901.234``) must not match.
_PHONE = re.compile(
    r"(?<![\w+.,])(?:\+\d{1,3}[ .-]?(?:\(?\d{1,4}\)?[ .-]?){2,5}\d{2,4}"
    r"|3\d{2}[ .-]?\d{3}[ .-]?\d{3,4}|0\d{1,3}[ -]\d{5,8})(?!\w|[.,]\d)")
_GPS = re.compile(r"(?<![\w.])(-?\d{1,2}\.(\d{4,}))\s*,\s*(-?\d{1,3}\.(\d{4,}))(?![\w.])")
# Four decimals (about 11 m) are a pair of coordinates only with a sign of it
# just before: a bracket, a map URL (@ or =), or a word. Alone they may be a
# row of decimals; five or more need nothing.
_GPS_CONTEXT = re.compile(
    r"(?i)(?:[(\[@=]|\b(?:gps|lat|lng|lon|latitude|longitude|latitudine|longitudine"
    r"|coord\w*|posizione|position|location)\b[^\n]{0,20})\s*$")


def _iban_ok(text: str) -> bool:
    s = text.replace(" ", "")
    if not 15 <= len(s) <= 34:
        return False
    moved = s[4:] + s[:4]
    digits = "".join(str(int(c, 36)) for c in moved)
    return int(digits) % 97 == 1


_CF_ODD = dict(zip("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                   [1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 1, 0, 5, 7, 9, 13, 15, 17, 19,
                    21, 2, 4, 18, 20, 11, 3, 6, 8, 12, 14, 16, 10, 22, 25, 24, 23]))


def _taxcode_ok(text: str) -> bool:
    s = text.upper()
    total = 0
    for i, c in enumerate(s[:15]):
        if i % 2 == 0:                  # odd position, counted from 1
            total += _CF_ODD[c]
        else:
            total += int(c) if c.isdigit() else ord(c) - 65
    return chr(65 + total % 26) == s[15]


def _vat_ok(digits: str) -> bool:
    d = [int(c) for c in digits]
    odd = sum(d[0:10:2])
    even = sum(x * 2 - 9 if x * 2 > 9 else x * 2 for x in d[1:10:2])
    return (10 - (odd + even) % 10) % 10 == d[10]


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, c in enumerate(reversed(digits)):
        n = int(c)
        if i % 2:
            n = n * 2 - 9 if n * 2 > 9 else n * 2
        total += n
    return total % 10 == 0


def _card_ok(digits: str) -> bool:
    return _luhn_ok(digits) and any(
        len(digits) in lengths and low <= int(digits[:len(str(low))]) <= high
        for low, high, lengths in _CARD_RANGES)


def _in_url(text: str, start: int) -> bool:
    """Whether ``start`` falls inside a URL: its word holds ``://``."""
    return "://" in re.search(r"\S*$", text[max(0, start - 300):start]).group()


def _phone_ok(text: str) -> bool:
    digits = re.sub(r"\D", "", text)
    if text.startswith("+"):
        return 8 <= len(digits) <= 15
    if text.startswith("3"):
        return 9 <= len(digits) <= 10
    return 6 <= len(digits) <= 11


def spans(text: str) -> list[tuple[int, int, str, int]]:
    """Every match in ``text``, as ``(start, end, kind, rank)`` for masking.select."""
    out: list[tuple[int, int, str, int]] = []
    for m in _URL_CREDENTIALS.finditer(text):
        out.append((m.start(1), m.end(1), "SECRET", 0))
    for m in _EMAIL.finditer(text):
        out.append((m.start(), m.end(), "EMAIL", 1))
    for m in _IBAN.finditer(text):
        value, end = m.group(), m.end()
        # A grouped IBAN may have swallowed a following word: drop groups
        # from the end until the check digits agree.
        while value and not _iban_ok(value):
            cut = value.rfind(" ")
            if cut < 0:
                value = ""
                break
            value = value[:cut]
            end = m.start() + len(value)
        if value:
            out.append((m.start(), end, "IBAN", 1))
    for m in _TAXCODE.finditer(text):
        if _taxcode_ok(m.group()):
            out.append((m.start(), m.end(), "TAXCODE", 1))
    for m in _VAT.finditer(text):
        before = text[max(0, m.start() - 30):m.start()]
        if _vat_ok(m.group(2)) and (m.group(1) or _VAT_CONTEXT.search(before)):
            out.append((m.start(), m.end(), "VAT", 1))
    for m in _CARD.finditer(text):
        # In a URL a digit run is a path or query id (a listing), not a card.
        if _card_ok(re.sub(r"\D", "", m.group())) and not _in_url(text, m.start()):
            out.append((m.start(), m.end(), "CARD", 1))
    for m in _PHONE.finditer(text):
        if _phone_ok(m.group()):
            out.append((m.start(), m.end(), "PHONE", 1))
    for m in _GPS.finditer(text):
        lat, lon = float(m.group(1)), float(m.group(3))
        precise = min(len(m.group(2)), len(m.group(4))) >= 5
        if (abs(lat) <= 90 and abs(lon) <= 180 and (abs(lat) >= 1 or abs(lon) >= 1)
                and (precise or _GPS_CONTEXT.search(text[max(0, m.start() - 30):m.start()]))):
            out.append((m.start(), m.end(), "GPS", 1))
    return out
