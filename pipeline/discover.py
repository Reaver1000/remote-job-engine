"""Discover funded companies and add their live ATS boards to boards.json.

    python discover.py                  # last 7 days, 25 funding headlines
    python discover.py --limit 10       # smaller run
    python discover.py --dry-run        # probe and print, write nothing
    python discover.py --since-days 14

Sources are public RSS funding feeds plus SEC EDGAR IPO filings. For each
headline or filing we extract the company, generate ATS slug candidates, probe
Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee, BambooHR and
Personio, and only add a board when it returns live jobs and at least one role
is remote or located in the UK, Germany or the wider EU/EMEA.

The IPO signal uses EDGAR getcurrent for S-1 registrations (about to go public)
and 424B4 final prospectuses (just went public). These are the companies most
likely to be hiring as they scale, so they are worth probing alongside funding.

The discovery ledger is discovered.json. A company is not re-probed for 30 days
after a board hit, 7 days after no board was found, or 1 day after an error.
"""

import argparse
import concurrent.futures
import datetime
import email.utils
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).parent
BOARDS = HERE / "boards.json"
LEDGER = HERE / "discovered.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0"
TIMEOUT = 15

FEEDS = [
    "https://www.eu-startups.com/feed/",
    "https://tech.eu/feed/",
    "https://sifted.eu/feed",
    "https://www.maddyness.com/feed/",
    "https://techcrunch.com/tag/funding/feed/",
    "https://techcrunch.com/category/artificial-intelligence/feed/",
    "https://news.crunchbase.com/feed/",
    "https://aithority.com/feed/",
]

EDGAR_UA = "Reaver1000 davidbuchan1000@gmail.com"
IPO_TYPES = ("S-1", "424B4")  # about to go public, just went public

VERB = r"(raises|raised|raise|secures|secured|closes|closed|bags|lands|nabs|gets|launches with|valued|worth|lève|obtient)"
AMT = r"(over\s+)?[€$£]\s?[\d.,]+\s?(m|bn|b|million|billion|millions|milliards)"
AMT_FR = r"[\d.,]+\s?(millions?|m)\s+d[e’']euros"
SKIP_LEFT = ("chief", "founder", "ceo", "ex-", "former", "investor", "partner", "report:")
SUFFIXES = ("health", "labs", "lab", "ai", "app", "hq", "technologies", "technology",
            "group", "solutions", "systems", "software", "digital", "platform",
            "bioelectronics", "capture", "holdings")
ELIGIBLE = ("remote", "anywhere", "worldwide", "global", "europe", "emea", "eu",
            "united kingdom", "uk", "germany", "deutschland", "berlin", "munich",
            "münchen", "hamburg", "frankfurt", "dresden", "leipzig", "erfurt",
            "london", "glasgow", "edinburgh", "manchester", "dublin", "amsterdam",
            "paris", "madrid", "barcelona", "lisbon", "stockholm", "copenhagen",
            "vienna", "zurich", "zürich")


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read().decode("utf-8", "replace")


def parse_date(value):
    if not value:
        return None
    try:
        return email.utils.parsedate_to_datetime(value).date()
    except Exception:
        pass
    try:
        return datetime.date.fromisoformat(value[:10])
    except Exception:
        return None


def feed_items(url, since):
    try:
        raw = fetch(url)
    except Exception as exc:
        print(f"  feed failed {url}: {str(exc)[:80]}")
        return []
    try:
        root = ET.fromstring(raw)
    except Exception:
        print(f"  feed parse failed {url}")
        return []
    items = []
    for node in root.iter():
        tag = node.tag.split("}")[-1].lower()
        if tag not in ("item", "entry"):
            continue
        title = link = date = ""
        fields = {}
        for child in node:
            ctag = child.tag.split("}")[-1].lower()
            if ctag == "title":
                title = html.unescape("".join(child.itertext()).strip())
            elif ctag == "link":
                link = (child.get("href") or "".join(child.itertext())).strip()
            elif ctag in ("pubdate", "published", "updated"):
                date = "".join(child.itertext()).strip()
            elif ctag in ("encoded", "description", "content"):
                fields[ctag] = "".join(child.itertext()).strip()
        content = fields.get("encoded") or fields.get("content") or fields.get("description") or ""
        d = parse_date(date)
        if since and d and d < since:
            continue
        if title and link:
            items.append({"title": title, "link": link, "date": d, "content": content[:8000]})
    return items


def extract_edgar_company(title):
    if " - " not in title:
        return None
    right = title.split(" - ", 1)[1]
    m = re.match(r"^(.+?)\s*\(\d+\)\s*\(Filer\)\s*$", right)
    if not m:
        m = re.match(r"^(.+?)\s*\(\d+\)\s*$", right)
    if not m:
        return None
    name = re.sub(r"\s+", " ", m.group(1)).strip(" .-")
    if len(name) < 2 or len(name) > 60:
        return None
    return name


def edgar_ipo_items(since):
    """Recently-filed IPO registrations and final prospectuses from SEC EDGAR,
    shaped like funding items for the same probe flow."""
    out = []
    for ftype in IPO_TYPES:
        url = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent"
               f"&type={urllib.parse.quote(ftype)}&company=&dateb=&owner=include&count=40&output=atom")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": EDGAR_UA, "Accept": "application/atom+xml, text/xml, */*"})
            raw = urllib.request.urlopen(req, timeout=TIMEOUT).read().decode("utf-8", "replace")
            root = ET.fromstring(raw)
        except Exception as exc:
            print(f"  edgar feed failed {ftype}: {str(exc)[:80]}")
            continue
        for node in root.iter():
            if node.tag.split("}")[-1].lower() != "entry":
                continue
            title = link = date = ""
            for child in node:
                ctag = child.tag.split("}")[-1].lower()
                if ctag == "title":
                    title = html.unescape("".join(child.itertext()).strip())
                elif ctag == "updated":
                    date = "".join(child.itertext()).strip()
                elif ctag == "filing-href":
                    link = "".join(child.itertext()).strip()
            company = extract_edgar_company(title)
            d = parse_date(date)
            if not company:
                continue
            if since and d and d < since:
                continue
            out.append({"company": company, "title": f"{ftype} filing", "link": link,
                        "date": str(d or ""), "content": "", "source": "edgar_ipo"})
    return out


def extract_company(title):
    low = title.lower()
    m = re.search(VERB + r"\s+(at\s+)?" + AMT, title, re.I)
    if not m:
        m = re.search(VERB + r"\s+(at\s+)?" + AMT_FR, title, re.I)
    if not m:
        return None
    left = title[: m.start()].strip()
    left = re.sub(r"^(exclusive|report|update)\s*:\s*", "", left, flags=re.I)
    if "," in left or " and " in left.lower():
        return None
    if any(w in left.lower() for w in SKIP_LEFT):
        return None
    if " startup " in left.lower():
        left = re.split(r"startup\s+", left, flags=re.I)[-1]
    elif "-based " in left.lower():
        left = re.split(r"-based\s+", left, flags=re.I)[-1]
    left = re.sub(r"^[A-Z][\w’']*’s\s+", "", left)
    prefixes = ("profitable", "fast-growing", "software", "scaleup", "unicorn", "fintech",
                "genai", "crypto", "climate", "ai", "uk", "french", "german", "dutch", "swiss",
                "belgian", "spanish", "italian", "swedish", "danish", "finnish", "norwegian",
                "polish", "czech", "austrian", "irish", "lithuanian", "estonian", "latvian")
    while True:
        new = re.sub(r"^(?:" + "|".join(prefixes) + r")\s+", "", left, flags=re.I)
        if new == left:
            break
        left = new
    left = re.sub(r"\s+(has reportedly|reportedly|has|just|quietly|now|nearly)\s*$", "", left, flags=re.I)
    left = left.strip(" .,-–—")
    if len(left) < 2 or len(left) > 60:
        return None
    return left


def slug_candidates(company):
    base = re.sub(r"[^\w\s-]", "", company.lower()).strip()
    base = re.sub(r"\s+", " ", base)
    full = base.replace(" ", "")
    hyphen = base.replace(" ", "-")
    stripped = full
    for suf in SUFFIXES:
        if stripped.endswith(suf) and len(stripped) > len(suf) + 2:
            stripped = stripped[: -len(suf)]
            break
    out = []
    for c in (full, hyphen, stripped):
        c = c.strip("-")
        if len(c) >= 2 and c not in out:
            out.append(c)
    return out[:3]


def get_json(url):
    return json.loads(fetch(url))


def probe_greenhouse(slug):
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{urllib.parse.quote(slug)}/jobs")
    jobs = data.get("jobs", [])
    locs = [(j.get("location") or {}).get("name", "") for j in jobs]
    return len(jobs), sum(1 for l in locs if any(e in l.lower() for e in ELIGIBLE)), locs[:3]


def probe_lever(slug):
    data = get_json(f"https://api.lever.co/v0/postings/{urllib.parse.quote(slug)}?mode=json")
    locs = []
    for j in data if isinstance(data, list) else []:
        cat = j.get("categories") or {}
        locs.append((cat.get("location") or "") + " " + str(j.get("workplaceType") or ""))
    return len(locs), sum(1 for l in locs if any(e in l.lower() for e in ELIGIBLE)), locs[:3]


def probe_ashby(slug):
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{urllib.parse.quote(slug)}")
    jobs = data.get("jobs", [])
    locs = []
    for j in jobs:
        parts = [j.get("location") or "", str(j.get("workplaceType") or ""), str(j.get("isRemote") or "")]
        for sec in j.get("secondaryLocations") or []:
            parts.append((sec or {}).get("location") or "")
        locs.append(" ".join(parts))
    return len(jobs), sum(1 for l in locs if any(e in l.lower() for e in ELIGIBLE)), locs[:3]


def probe_workable(slug):
    data = get_json(f"https://apply.workable.com/api/v1/widget/accounts/{urllib.parse.quote(slug)}?details=true")
    jobs = data.get("jobs", [])
    locs = []
    for j in jobs:
        locs.append(" ".join([str(j.get("country") or ""), str(j.get("city") or ""), str(j.get("telecommuting") or "")]))
    return len(jobs), sum(1 for l in locs if any(e in l.lower() for e in ELIGIBLE)), locs[:3]


def probe_smartrecruiters(slug):
    data = get_json(f"https://api.smartrecruiters.com/v1/companies/{urllib.parse.quote(slug)}/postings")
    jobs = data.get("content", [])
    locs = []
    for j in jobs:
        loc = j.get("location") or {}
        locs.append(" ".join([str(loc.get("city") or ""), str(loc.get("country") or ""), str(j.get("remote") or ""), str(j.get("hybrid") or "")]))
    return len(jobs), sum(1 for l in locs if any(e in l.lower() for e in ELIGIBLE)), locs[:3]


def probe_recruitee(slug):
    data = get_json(f"https://{urllib.parse.quote(slug)}.recruitee.com/api/offers/")
    jobs = data.get("offers", [])
    locs = []
    for j in jobs:
        loc = j.get("location") or " ".join([str(j.get("city") or ""), str(j.get("country") or "")])
        locs.append(loc + " " + str(j.get("remote") or ""))
    return len(jobs), sum(1 for l in locs if any(e in l.lower() for e in ELIGIBLE)), locs[:3]


def probe_bamboohr(slug):
    data = get_json(f"https://{urllib.parse.quote(slug)}.bamboohr.com/careers/list")
    jobs = data.get("result", [])
    locs = []
    for j in jobs:
        loc = j.get("location") or {}
        if isinstance(loc, dict):
            loc = " ".join([str(loc.get("city") or ""), str(loc.get("state") or ""), str(loc.get("country") or ""), str(loc.get("isRemote") or "")])
        locs.append(str(loc))
    return len(jobs), sum(1 for l in locs if any(e in l.lower() for e in ELIGIBLE)), locs[:3]


def probe_personio(slug):
    raw = fetch(f"https://{urllib.parse.quote(slug)}.jobs.personio.de/xml?language=en")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return 0, 0, []
    positions = list(root.iter("position"))
    locs = [", ".join(o.text.strip() for o in p.findall("office") if o.text) for p in positions]
    return len(positions), sum(1 for l in locs if any(e in l.lower() for e in ELIGIBLE)), locs[:3]


PROBES = {
    "greenhouse": probe_greenhouse,
    "lever": probe_lever,
    "ashby": probe_ashby,
    "workable": probe_workable,
    "smartrecruiters": probe_smartrecruiters,
    "recruitee": probe_recruitee,
    "bamboohr": probe_bamboohr,
    "personio": probe_personio,
}


def probe_company(company, providers, max_slugs):
    for slug in slug_candidates(company)[:max_slugs]:
        for provider in providers:
            try:
                jobs, eligible, sample = PROBES[provider](slug)
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    time.sleep(1.0)
                continue
            except Exception:
                continue
            if jobs:
                return {"provider": provider, "slug": slug, "jobs": jobs, "eligible": eligible, "sample": sample}
    return None


def load_boards():
    raw = json.loads(BOARDS.read_text(encoding="utf-8"))
    return raw


def board_exists(boards, slug):
    s = slug.lower()
    for provider, slugs in boards.items():
        if provider.startswith("_"):
            continue
        if any(str(x).lower() == s for x in slugs):
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=25)
    ap.add_argument("--since-days", type=int, default=7)
    ap.add_argument("--providers", default="greenhouse,lever,ashby,workable,smartrecruiters,recruitee,bamboohr,personio")
    ap.add_argument("--max-slugs", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    providers = [p.strip().lower() for p in args.providers.split(",") if p.strip() in PROBES]
    since = datetime.date.today() - datetime.timedelta(days=args.since_days)
    seen = set()
    funding = []
    for feed in FEEDS:
        for item in feed_items(feed, since):
            company = extract_company(item["title"])
            if not company:
                continue
            key = re.sub(r"[^a-z0-9]", "", company.lower())
            if key in seen:
                continue
            seen.add(key)
            funding.append({"company": company, "title": item["title"], "link": item["link"],
                            "date": str(item["date"] or ""), "content": item.get("content", ""),
                            "source": "funding"})
    for item in edgar_ipo_items(since):
        key = re.sub(r"[^a-z0-9]", "", item["company"].lower())
        if key in seen:
            continue
        seen.add(key)
        funding.append(item)

    print(f"{len(funding)} companies from funding and IPO feeds")
    funding = funding[: args.limit]

    ledger = {}
    if LEDGER.exists():
        try:
            ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
        except Exception:
            ledger = {}

    today = datetime.date.today()
    todo = []
    for f in funding:
        key = re.sub(r"[^a-z0-9]", "", f["company"].lower())
        prev = ledger.get(key)
        if prev:
            try:
                age = (today - datetime.date.fromisoformat(prev.get("date", "2000-01-01"))).days
            except Exception:
                age = 999
            status = prev.get("status")
            if status in ("added", "already", "no_eligible") and age < 30:
                continue
            if status == "no_board" and age < 7:
                continue
            if status == "error" and age < 1:
                continue
        todo.append(f)

    print(f"{len(todo)} to probe after ledger and limits")
    if not todo:
        return

    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(probe_company, f["company"], providers, args.max_slugs): f for f in todo}
        for fut in concurrent.futures.as_completed(futures):
            f = futures[fut]
            try:
                hit = fut.result()
            except Exception as exc:
                hit = None
                print(f"  error {f['company']}: {str(exc)[:80]}")
            results.append((f, hit))
            if hit:
                print(f"  {f['company'][:38]:38} -> {hit['provider']}:{hit['slug']} jobs={hit['jobs']} eligible={hit['eligible']}")
            else:
                print(f"  {f['company'][:38]:38} -> no board")

    boards = load_boards()
    added = 0
    for f, hit in results:
        key = re.sub(r"[^a-z0-9]", "", f["company"].lower())
        status = "no_board"
        if hit:
            if hit["eligible"] == 0:
                status = "no_eligible"
            elif board_exists(boards, hit["slug"]):
                status = "already"
            else:
                status = "added"
                if not args.dry_run:
                    boards.setdefault(hit["provider"], []).append(hit["slug"])
                added += 1
        ledger[key] = {
            "company": f["company"],
            "provider": hit["provider"] if hit else "",
            "slug": hit["slug"] if hit else "",
            "jobs": hit["jobs"] if hit else 0,
            "eligible": hit["eligible"] if hit else 0,
            "funding": f["title"],
            "link": f["link"],
            "content": f.get("content", "")[:8000],
            "source": f.get("source", "funding"),
            "date": str(today),
            "status": status,
        }

    if not args.dry_run:
        for provider, slugs in boards.items():
            if provider.startswith("_"):
                continue
            boards[provider] = list(dict.fromkeys(slugs))
        BOARDS.write_text(json.dumps(boards, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        LEDGER.write_text(json.dumps(ledger, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"added {added} boards, ledger {len(ledger)} entries" + (" (dry run)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
