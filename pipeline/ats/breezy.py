"""Breezy HR public JSON feed. No key required.

Every Breezy career site exposes /json with the full open-role list, including
a structured location object and an is_remote flag.
"""

from urllib.parse import quote

from .base import get_json, job


def fetch(slug):
    data = get_json(f"https://{quote(slug)}.breezy.hr/json")
    if not isinstance(data, list):
        return []
    out = []
    for j in data:
        loc = j.get("location") or {}
        country = (loc.get("country") or {}).get("name") if isinstance(loc.get("country"), dict) else loc.get("country")
        parts = [loc.get("city"), loc.get("name"), country]
        location = ", ".join(dict.fromkeys(str(p).strip() for p in parts if p))
        jid = j.get("friendly_id") or j.get("id")
        out.append(
            job(
                title=j.get("name"),
                company=(j.get("company") or {}).get("name") if isinstance(j.get("company"), dict) else slug,
                location=location,
                url=j.get("url") or (f"https://{slug}.breezy.hr/p/{jid}" if jid else f"https://{slug}.breezy.hr/"),
                source=f"ats:breezy:{slug}",
                remote=loc.get("is_remote"),
                posted=str(j.get("published_date") or "")[:10],
                description=j.get("description") or "",
            )
        )
    return out
