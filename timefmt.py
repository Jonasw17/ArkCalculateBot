"""Durations: parse "2h30m" / "1d 4h" / "90m" / "1:30" and format seconds for people."""

import re

_UNITS = {"d": 86400, "h": 3600, "m": 60, "s": 1}


def parse_duration(value: str) -> int | None:
    """'2h30m', '1d 4h', '90m', '45s', '1:30' (h:mm) or '1:30:00'. Returns seconds or None."""
    value = value.strip().lower().replace(" ", "")
    if not value:
        return None
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}", value):
        parts = [int(p) for p in value.split(":")]
        if any(p >= 60 for p in parts[1:]):
            return None
        hours, minutes, seconds = (parts + [0])[:3]
        total = hours * 3600 + minutes * 60 + seconds
        return total or None
    match = re.fullmatch(r"(?:(\d+(?:\.\d+)?)d)?(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m)?(?:(\d+)s)?", value)
    if not match or not any(match.groups()):
        return None
    total = sum(float(n) * _UNITS[u] for n, u in zip(match.groups(), "dhms") if n)
    return int(round(total)) or None


def fmt_duration(seconds: float) -> str:
    """3d 4h, 2h 15m, 12m 30s, 45s. Two units at most: enough precision for ARK timers."""
    seconds = max(0, int(round(seconds)))
    if seconds < 60:
        return f"{seconds}s"
    parts = []
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seconds >= size:
            parts.append(f"{seconds // size}{unit}")
            seconds %= size
    return " ".join(parts[:2])


def stamp(epoch: float, style: str = "R") -> str:
    """Discord timestamp: R = 'in 2 hours', t = '14:05', f = full date. The hub renders these too."""
    return f"<t:{int(epoch)}:{style}>"
