"""Parse engagement counts from X UI strings (e.g. 1.2万, 12K)."""

from __future__ import annotations

import re


def parse_count(raw: str | None) -> int | None:
    if not raw:
        return None
    s = raw.strip().replace(",", "").replace("，", "")
    if not s or s == "-":
        return None

    mult = 1.0
    lower = s.lower()
    if "万" in s:
        m = re.search(r"([\d.]+)\s*万", s)
        if m:
            return int(float(m.group(1)) * 10000)
    if lower.endswith("k") or lower.endswith("m"):
        if lower.endswith("m"):
            mult = 1_000_000
            s = s[:-1]
        else:
            mult = 1000
            s = s[:-1]
    s = re.sub(r"[^\d.]", "", s)
    if not s:
        return None
    try:
        return int(float(s) * mult)
    except ValueError:
        return None
