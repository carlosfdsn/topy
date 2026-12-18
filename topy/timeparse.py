import re
from datetime import datetime, timedelta

from . import text

WEEKDAYS = {
    "segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4, "sabado": 5, "domingo": 6,
}
UNITS = {"min": "minutes", "h": "hours", "hora": "hours", "dia": "days", "semana": "weeks"}
NUMBERS = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "meia": 0.5}

REL = re.compile(
    r"\bem\s+(?P<n>\d+|um|uma|dois|duas|tres|meia)\s*(?P<u>min(?:uto)?s?|h(?:oras?)?|dias?|semanas?)\b"
)
DAYWORD = re.compile(r"\b(?P<d>depois de amanha|amanha|hoje)\b")
WEEKDAY = re.compile(
    r"\b(?:na\s+|no\s+|proxim[ao]\s+)?(?P<w>segunda|terca|quarta|quinta|sexta|sabado|domingo)(?:-feira)?\b"
)
MONTHDAY = re.compile(r"\bdia\s+(?P<m>\d{1,2})\b")
CLOCK = re.compile(r"\b(?:as\s+|a\s+)?(?P<h>\d{1,2})(?:(?::|h)(?P<mi>\d{2})|h)\b|\bas\s+(?P<h2>\d{1,2})\b")
PERIOD = re.compile(r"\b(?:de|da|a)\s+(?P<p>manha|tarde|noite)\b")
PERIOD_HOUR = {"manha": 8, "tarde": 15, "noite": 20}


def _unit(u):
    if u.startswith("min"):
        return "minutes"
    if u.startswith("h"):
        return "hours"
    if u.startswith("dia"):
        return "days"
    return "weeks"


def parse_when(raw, now):
    f = text.fold(raw)
    spans = []
    due = None

    m = REL.search(f)
    if m:
        n = NUMBERS.get(m["n"]) if not m["n"].isdigit() else int(m["n"])
        due = now + timedelta(**{_unit(m["u"]): n})
        spans.append(m.span())
        return _finish(raw, spans, due.replace(second=0, microsecond=0))

    base = None
    m = DAYWORD.search(f)
    if m:
        spans.append(m.span())
        add = {"hoje": 0, "amanha": 1, "depois de amanha": 2}[m["d"]]
        base = (now + timedelta(days=add)).replace(hour=9, minute=0, second=0, microsecond=0)
    else:
        m = WEEKDAY.search(f)
        if m:
            spans.append(m.span())
            ahead = (WEEKDAYS[m["w"]] - now.weekday()) % 7 or 7
            base = (now + timedelta(days=ahead)).replace(hour=9, minute=0, second=0, microsecond=0)
        else:
            m = MONTHDAY.search(f)
            if m:
                spans.append(m.span())
                day = int(m["m"])
                year, month = now.year, now.month
                if day < now.day:
                    month += 1
                    if month > 12:
                        month, year = 1, year + 1
                try:
                    base = datetime(year, month, day, 9, 0)
                except ValueError:
                    base = None

    hour = minute = None
    c = CLOCK.search(f)
    if c and not (m and c.span()[0] < m.span()[1] and c.span()[1] > m.span()[0]):
        hour = int(c["h"] or c["h2"])
        minute = int(c["mi"] or 0)
        if hour <= 23 and minute <= 59:
            spans.append(c.span())
        else:
            hour = None
    p = PERIOD.search(f)
    if p:
        spans.append(p.span())
        if hour is None:
            hour, minute = PERIOD_HOUR[p["p"]], 0
        elif p["p"] in ("tarde", "noite") and hour < 12:
            hour += 12

    if base is None and hour is None:
        return raw.strip(), None
    if base is None:
        base = now.replace(second=0, microsecond=0)
        due = base.replace(hour=hour, minute=minute)
        if due <= now:
            due += timedelta(days=1)
    else:
        due = base.replace(hour=hour, minute=minute) if hour is not None else base
    return _finish(raw, spans, due)


def _finish(raw, spans, due):
    out = raw
    for a, b in sorted(spans, reverse=True):
        out = out[:a] + " " + out[b:]
    out = " ".join(out.split()).strip(" ,.-")
    out = re.sub(r"\b(?:para|pra|de|em|as|às|a|na|no)$", "", out, flags=re.I).strip(" ,.-")
    return out, due
