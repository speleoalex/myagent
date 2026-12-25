"""Private data found by its shape: formats with a check digit (IBAN, codice
fiscale, partita IVA, card) or a strict shape (mail, phone, GPS pair),
credentials inside a URL, and a password written after its label.

Pure functions, used by app.engine.masking as its source 1 (URL credentials
and passwords are source 0, a secret). Each check is here and not in a model
because a check digit is exact: a model would only add mistakes. No detector
labels passwords (rizzo-pii has no such label), so the label is the sign.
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

# A password after its label: ``password: x``, ``DB_PASSWORD=x``,
# ``"password": "x"``, ``la password del wifi è x``, ``**Password:** x``, in
# the UI's five languages. Only the value is masked: the model still reads
# that a password stands there, and can hand it to a tool.
_PASSWORD_LONG = r"pass(?:word|wd|wort|phrase)|mot de passe|contrase[ñn]a|parola d['’]ordine"
_PASSWORD_WORD = rf"{_PASSWORD_LONG}|pass|pwd"
_PASSWORD_LONG_IN = re.compile(rf"(?i){_PASSWORD_LONG}")
_PASSWORD_LONG_END = re.compile(rf"(?i)(?:{_PASSWORD_LONG})$")
# The labels are rare and the full pattern costs a scan of every word: look
# for the word first.
_PASSWORD_ANY = re.compile(rf"(?i)(?:{_PASSWORD_WORD})(?![^\W\d_])|[ \t]-p")
# Quoted (escapes allowed, as in JSON), or bare up to a space or a separator.
_SECRET_VALUE = r"""(?:"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`([^`\n]*)`|([^\s"'`<>,;&]+))"""
_PASSWORD = re.compile(
    rf"(?i)(?<![\w-])([\"']?)([\w.-]*?(?:{_PASSWORD_WORD}))\1\**"
    r"((?:\s+[^\W\d_]+(?:['’][^\W\d_]+)?){0,3}?)"           # "del wifi", "for root"
    r"(?:\s*(?:=>|:=|[:=])|\s+(?:è|e'|é|is|was|era|est|es|ist)(?=\s))\**\s*"
    + _SECRET_VALUE)
# A password given to a command: what follows is the value.
_PASSWORD_FLAG = re.compile(
    r"(?<![\w-])(?:--?pass(?:word|wd)(?:=|[ \t]+)|--pass(?:=|[ \t]+)|sshpass[ \t]+-p[ \t]*"
    r"|(?:mysql|mysqldump|mysqladmin|mariadb)\b[^\n|;&]*?[ \t]-p(?=\S))" + _SECRET_VALUE)
# What stands in for a password instead of being one: a mask, a variable, a
# template field, a bind parameter, a flag (``password="false"`` in a UI
# dump), a pattern (``sed 's/PASS=.*/'``), the label itself (HTML
# ``type="password"``).
_STAND_IN = re.compile(
    rf"(?i)[*•x.]+|\$[a-z_{{].*|%\w+%|%\(\w+\)s|%s|\?|[:@][a-z_]+|<.*>|\[.*\]|\{{.*\}}"
    rf"|true|false|null|none|nil|.*(?:\.\*|\[\^).*|{_PASSWORD_WORD}")


# A document number after its label. The number printed on an identity card, a
# licence or a health card is short — nine or ten characters — so the
# identifier rule of the text (twelve characters with letters and digits) never
# sees it, and no model is trained to look for one. The label is the sign, as it
# is for a password; the value must carry a digit, so "il documento allegato"
# is a sentence and not a number.
_DOCUMENT_LABEL = (r"(?:documento(?:\s+d['’]?\s*identit[àa])?|document\s+number|identity\s+card|id\s+card"
                   r"|carta\s+d['’]?\s*identit[àa]|carta\s+identit[àa]"
                   r"|patente(?:\s+di\s+guida)?|driv\w+\s+licen[cs]e|licen[cs]e"
                   r"|tessera(?:\s+sanitaria)?|passaporto|passport"
                   r"|permesso\s+di\s+soggiorno)")
_DOCUMENT_NAME = re.compile(rf"(?i)(?<![\w])(?:{_DOCUMENT_LABEL})\b")
# The number itself. A card printed on paper carries a space in it
# ("N° AT 2479028", the form the paper card shows); the electronic one and the
# others do not ("CA00000AA", "YA1234567"). Two alternatives, not one token with
# an optional space: loosening the token would let the rule swallow a date or a
# count that happens to follow the label.
_DOCUMENT_VALUE = (r"(?:[A-Z]{2}\s\d{7}(?![\w])"
                   r"|[A-Z0-9][A-Z0-9./-]{3,19}(?![\w]))")
# Between the label and its number a document puts punctuation and a word or
# two — `"CARTA D'IDENTITÀ", N° AT 2479028` is one OCR line off a real card.
# Only non-word characters are crossed, so the rule cannot reach past a phrase.
_DOCUMENT_AFTER = (r"(?:[^\w\n]{0,6}"
                   r"(?:numer[oi]?|number|num\.?|n\.?|n°|nr\.?|di|del|della)?)"
                   r"{0,2}[^\w\n]{0,6}")
_DOCUMENT = re.compile(
    rf"(?i)(?<![\w])(?:numer[oi]?|number|n(?:um)?\.?|n°|nr\.?)?\s*(?:del\s+|della\s+|di\s+)?"
    rf"(?:{_DOCUMENT_LABEL})\b"
    rf"{_DOCUMENT_AFTER}"
    rf"(?P<value>{_DOCUMENT_VALUE})")
# The FIELD label on its own: an identity card prints the card's name as a
# heading and then "NUMERO CA12345AB", with the card's name nowhere on that
# line — the one layout that matters, and the one the rule above misses. The
# value has to look like a document number (seven characters or more, a digit
# and either two letters or all digits) and a document name has to sit close by
# (the heading above), so "Numero ordine 1234567" and a bare "Numero 5" stay
# what they are. Across a line break on purpose: the field is often printed
# with its value on the next line.
_FIELD = re.compile(
    r"(?i)(?<![\w])(?:numer[oi]?|number|n°|nr\.?|num\.|n\.)\s*"
    r"(?::|=|#)?\s*(?P<value>" + _DOCUMENT_VALUE + r")")
#: How far from the field label the document's own name may sit: the heading is
#: right above it, and further away is another document's.
_DOCUMENT_WINDOW = 240


def _document_shaped(value: str) -> bool:
    """Whether ``value`` is the shape of a document number and not a count, a
    year or an order number: seven characters or more, a digit, and either two
    letters (``CA12345AB``) or digits alone (``1234567``)."""
    digits = sum(c.isdigit() for c in value)
    letters = sum(c.isalpha() for c in value)
    return len(value) >= 7 and digits > 0 and (letters >= 2 or digits == len(value))


def _field_spans(text: str, covered=()) -> list[tuple[int, int, str, int]]:
    """The number under a bare FIELD label, with the document's own name close
    by (see _FIELD). ``covered`` are the spans found already: one of them may
    cover the value (the label form, a phone, an IBAN)."""
    out = []
    for m in _FIELD.finditer(text):
        start, end = m.start("value"), m.end("value")
        if not _document_shaped(m.group("value")):
            continue
        window = text[max(0, start - _DOCUMENT_WINDOW):min(len(text), end + 60)]
        if not _DOCUMENT_NAME.search(window):
            continue
        if any(not (end <= s or start >= e) for s, e, _k, _ in covered):
            continue
        out.append((start, end, "ID", 1))
    return out


def field_document_numbers(text: str) -> list[str]:
    """The values :func:`spans` finds under a bare field label. For a reader
    that scans one line at a time — a picture, where the document's name is the
    heading above the field — the context has to be the whole page."""
    return [text[start:end] for start, end, _kind, _rank in _field_spans(text)]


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


def _password_label(label: str) -> bool:
    """``password``, ``DB_PASSWORD``, ``smtp_pass``, ``mysqlPwd``; not
    ``bypass``, not ``OLDPWD``."""
    if _PASSWORD_LONG_END.search(label):
        return True
    word = 4 if label.lower().endswith("pass") else 3
    prefix = label[:-word]
    return (not prefix or prefix[-1] in "_.-"
            or (prefix[-1].islower() and label[-word].isupper()))


def _password_span(m: re.Match, first: int, direct: bool, flag: bool):
    """The value's ``(start, end)`` in a password match whose value groups
    start at ``first``, or None when it is not one.

    A literal (quoted right after the label, or given to a command) is one,
    unless it stands in for one, is a path (the working directory in
    ``PWD="/home/x"``), names a password with a separator (a UI label,
    ``your_password``), is a sentence (two spaces: ``"This field is
    required."``) or starts like the rest of a command (``echo "password:";
    sudo``: the quote closed a string). Anything else may be prose or code ("è scaduta",
    ``request.form``, ``str``, "la password non procede: `sudo -n true`"):
    it needs a digit or a symbol and no space, an apostrophe is prose
    ("l'occhio"), and a number or a date counts only right after the label
    (``chage -l`` prints "password change : 99999")."""
    group = next(g for g in range(first, first + 4) if m.group(g) is not None)
    value, start = m.group(group), m.start(group)
    literal = direct and (flag or group < first + 3)
    if group == first + 3:
        bare = value.lstrip("*")            # markdown bold: **Gatto77**
        start += len(value) - len(bare)
        value = bare.rstrip(".:)]}*")       # the end of a sentence, a bracket
        if flag and value.startswith("-"):  # the next option, no value given
            return None
    if (not value or _STAND_IN.fullmatch(value) or value[0] in "/~;,&|"
            or value.count(" ") >= 2
            or re.match(r"[A-Za-z]:\\", value)
            or (re.search(r"[\s._-]", value) and _PASSWORD_LONG_IN.search(value))):
        return None
    if not literal and (
            len(value) < 4 or any(c in "()[]{}" or c.isspace() for c in value)
            or not any(c.isdigit() or not (c.isalnum() or c in "_-./'’") for c in value)
            or not (direct or any(c.isalpha() for c in value))):
        return None
    return start, start + len(value)


def _password_spans(text: str) -> set[tuple[int, int]]:
    if not _PASSWORD_ANY.search(text):
        return set()
    # A quoted label with words after it is a value among HTML attributes
    # (``type="password" id="pw"``), not a key.
    found = [_password_span(m, 4, not m.group(3), False) for m in _PASSWORD.finditer(text)
             if not (m.group(1) and m.group(3)) and _password_label(m.group(2))]
    found += [_password_span(m, 1, True, True) for m in _PASSWORD_FLAG.finditer(text)]
    return set(filter(None, found))     # ``--password=x`` is a label and an option


def passwords(text: str) -> list[str]:
    """The passwords written under a label in ``text``."""
    return [text[start:end] for start, end in _password_spans(text)]


def spans(text: str) -> list[tuple[int, int, str, int]]:
    """Every match in ``text``, as ``(start, end, kind, rank)`` for masking.select."""
    out: list[tuple[int, int, str, int]] = []
    for m in _URL_CREDENTIALS.finditer(text):
        out.append((m.start(1), m.end(1), "SECRET", 0))
    out += [(start, end, "SECRET", 0) for start, end in _password_spans(text)]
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
    out += [(m.start("value"), m.end("value"), "ID", 1) for m in _DOCUMENT.finditer(text)
            if any(c.isdigit() for c in m.group("value"))]
    # The number under the card's own "NUMERO" field, with the card's name in
    # the heading above.
    out += _field_spans(text, out)
    return out
