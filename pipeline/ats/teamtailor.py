"""Teamtailor public JSON feed. No key required.

Every Teamtailor career site exposes a JSON Feed at /jobs.json, and each item
carries a schema.org JobPosting under _jobposting with the address attached.
"""

from urllib.parse import quote

from .base import get_json, job


def fetch(slug):
    data = get_json(f"https://{quote(slug)}.teamtailor.com/jobs.json")
    out = []
    for item in data.get("items", []):
        jp = item.get("_jobposting") or {}
        places = jp.get("jobLocation") or []
        if isinstance(places, dict):
            places = [places]
        parts = []
        for place in places:
            addr = (place or {}).get("address") or {}
            piece = ", ".join(
                str(addr.get(k) or "").strip()
                for k in ("addressLocality", "addressRegion", "addressCountry")
                if addr.get(k)
            )
            if piece:
                parts.append(piece)
        title = jp.get("title") or item.get("title")
        out.append(
            job(
                title=title,
                company=(jp.get("hiringOrganization") or {}).get("name") or slug,
                location=" | ".join(dict.fromkeys(parts)),
                url=item.get("url") or f"https://{slug}.teamtailor.com/jobs",
                source=f"ats:teamtailor:{slug}",
                posted=str(jp.get("datePosted") or item.get("date_published") or "")[:10],
                description=jp.get("description") or item.get("content_html") or "",
            )
        )
    return out
