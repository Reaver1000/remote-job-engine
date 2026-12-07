"""Personio public feed. No key required.

Personio career sites expose /search.json with the open roles and a clean
office list. The older /xml feed is still tried as a fallback for tenants that
have not moved to the .com domain.
"""

import xml.etree.ElementTree as ET
from urllib.parse import quote

from .base import get, get_json, job


def _from_json(slug):
    data = get_json(f"https://{quote(slug)}.jobs.personio.com/search.json?language=en&limit=200")
    if not isinstance(data, list):
        return []
    out = []
    for j in data:
        offices = j.get("offices") or ([j["office"]] if j.get("office") else [])
        location = ", ".join(dict.fromkeys(str(o).strip() for o in offices if o))
        pid = j.get("id")
        out.append(
            job(
                title=j.get("name"),
                company=slug,
                location=location,
                url=f"https://{slug}.jobs.personio.com/job/{pid}" if pid else f"https://{slug}.jobs.personio.com/",
                source=f"ats:personio:{slug}",
                posted="",
                description=j.get("description") or "",
            )
        )
    return out


def _from_xml(slug):
    raw = get(f"https://{quote(slug)}.jobs.personio.de/xml?language=en")
    root = ET.fromstring(raw)
    out = []
    for pos in root.iter("position"):
        def text(tag):
            el = pos.find(tag)
            return el.text.strip() if el is not None and el.text else ""

        offices = [o.text.strip() for o in pos.findall("office") if o.text]
        pid = text("id")
        out.append(
            job(
                title=text("name"),
                company=slug,
                location=", ".join(offices),
                url=f"https://{slug}.jobs.personio.de/job/{pid}" if pid else f"https://{slug}.jobs.personio.de/",
                source=f"ats:personio:{slug}",
                posted=str(text("createdAt"))[:10],
                description=" ".join(
                    t.text for t in pos.iter()
                    if t.tag in ("jobDescription", "requirements", "yourTasks") and t.text
                ),
            )
        )
    return out


def fetch(slug):
    try:
        return _from_json(slug)
    except Exception:
        try:
            return _from_xml(slug)
        except Exception:
            raise
