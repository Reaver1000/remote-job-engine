"""Workday public careers API. No key required.

A Workday board is identified by three parts, written here as
``tenant|wdN|site`` because the site name often contains underscores and the
tenant occasionally contains hyphens.

The CX endpoint accepts a small JSON body and pages 20 roles at a time:

    POST https://{tenant}.{wdN}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
    {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}

Big tenants run to thousands of roles, so the board is read in two ways: the
first two pages unfiltered, then one page each for a couple of lane keywords.
That keeps a daily scan to four requests per tenant and still catches the data
and implementation titles that sit deep in a long list.
"""

import datetime
import json
import re
import time
from urllib.request import Request, urlopen

from .base import TIMEOUT, UA, job

KEYWORDS = ("data", "implementation")
FIRST_PAGES = 2
PAGE = 20
RETRIES = 3


def _posted_date(text):
    t = (text or "").lower()
    today = datetime.date.today()
    if "today" in t:
        return today.isoformat()
    m = re.search(r"(\d+)\+?\s*day", t)
    if m:
        return (today - datetime.timedelta(days=int(m.group(1)))).isoformat()
    m = re.search(r"(\d+)\+?\s*month", t)
    if m:
        return (today - datetime.timedelta(days=30 * int(m.group(1)))).isoformat()
    return ""


def _post(api, payload):
    body = json.dumps(payload).encode("utf-8")
    last = None
    for attempt in range(RETRIES):
        req = Request(
            api,
            data=body,
            headers={
                "User-Agent": UA,
                "Content-Type": "application/json",
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "en-US,en;q=0.9",
                "Origin": "https://" + api.split("/")[2],
                "Referer": "/".join(api.split("/")[:6]) + "/",
            },
        )
        try:
            with urlopen(req, timeout=TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as exc:
            last = exc
            code = getattr(exc, "code", None)
            if code in (429, 503) and attempt < RETRIES - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
    raise last


def _search(api, template, text, pages):
    rows = []
    offset = 0
    for _ in range(pages):
        data = _post(api, dict(template, limit=PAGE, offset=offset, searchText=text))
        posts = data.get("jobPostings") or []
        rows.extend(posts)
        offset += PAGE
        if not posts or offset >= int(data.get("total") or 0):
            break
    return rows


def fetch(slug):
    tenant, wd, site = slug.split("|")
    root = f"https://{tenant}.{wd}.myworkdayjobs.com"
    api = f"{root}/wday/cxs/{tenant}/{site}/jobs"
    template = {"appliedFacets": {}, "limit": PAGE, "offset": 0, "searchText": ""}

    posts = _search(api, template, "", FIRST_PAGES)
    for kw in KEYWORDS:
        try:
            posts.extend(_search(api, template, kw, 1))
        except Exception:
            continue

    out, seen = [], set()
    for p in posts:
        path = p.get("externalPath") or ""
        key = path or p.get("title")
        if key in seen:
            continue
        seen.add(key)
        out.append(
            job(
                title=p.get("title"),
                company=tenant,
                location=p.get("locationsText") or "",
                url=f"{root}/en-US/{site}{path}" if path else f"{root}/{site}",
                source=f"ats:workday:{slug}",
                posted=_posted_date(p.get("postedOn")),
                description="",
            )
        )
    return out
