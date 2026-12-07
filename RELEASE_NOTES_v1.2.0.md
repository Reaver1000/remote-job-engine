# remote-job-engine v1.2.0

Released 2026-12-07.

## What changed

The ATS watchlist grew from 446 boards to 1,365 and gained three providers. Most of the new slugs
were mined from careers pages rather than added by hand.

| | v1.1.0 | v1.2.0 |
|---|---|---|
| Providers | 8 | 11 |
| Boards | 446 | 1,365 |
| Boards returning roles | not measured | 1,266 |
| Roles per full scan | 14,108 | 64,086 |
| Runtime, 16 workers | 24 s | 163 s |

## New providers

- **Workday** (468 boards). Slug format `tenant|wdN|site`. Public CXS endpoint, four requests per
  tenant per day. No posting date in the response, so rows arrive undated.
- **Teamtailor** (61 boards). Public JSON feed.
- **Breezy** (32 boards). Public JSON feed.

## Scanner changes

- Three attempts per board with backoff on connection resets, timeouts, 429 and 503.
- `base.get()` retries 429 and 503 before giving up.
- `ats_board_stats.json` records the newest role per board and the run prints every board with
  nothing newer than 90 days.
- Personio reads `/search.json` first and keeps the full office list, with `/xml` as fallback.
- Lever watchlist pruned from 61 to 47.

## Trying it

```bash
cd pipeline
python ats_scan.py --providers workday --limit-per-board 50 --verbose
python ats_scan.py --board greenhouse:canonical
```

A dead slug fails quietly. Prune from the stale report rather than from guesses.
