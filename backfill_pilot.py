"""backfill_pilot.py - READ-ONLY pilot for sizing a gap backfill.

Makes exactly 2 RentCast requests (first page of Active, first page of
Inactive, newest-seen first) and prints aggregate statistics only. It writes
nothing to the repo and prints no ids or addresses, because Actions logs on a
public repo are public.

Questions it answers:
  * How many active / inactive El Paso rentals does RentCast report in total?
  * Does one Inactive page (500) reach back past the last good capture?
  * How many listings were removed since then, and does their history have
    the listed/removed dates needed to rebuild past weekly snapshots?
"""
import os
import sys
import traceback
from collections import Counter

import requests

URL = "https://api.rentcast.io/v1/listings/rental/long-term"
GAP_START = "2026-10-28"  # date of the last good weekly capture


def fetch(status):
    resp = requests.get(
        URL,
        headers={"accept": "application/json", "X-Api-Key": os.environ["RENTCAST_API_KEY"]},
        params={"city": "El Paso", "state": "TX", "status": status,
                "limit": 500, "offset": 0, "includeTotalCount": "true"},
        timeout=60,
    )
    resp.raise_for_status()
    return resp.json(), resp.headers.get("X-Total-Count", "n/a")


def day(value):
    return (value or "")[:10]


def span(values):
    values = sorted(v for v in values if v)
    return f"{values[0]} -> {values[-1]}" if values else "n/a"


def section(title, fn):
    """Run one analysis block; a bug in one must not hide the others."""
    try:
        fn()
    except Exception:
        print(f"[{title}] analysis failed:")
        traceback.print_exc(file=sys.stdout)


def summarize(name, rows, total):
    print(f"\n=== {name} ===")
    print(f"returned {len(rows)} rows | X-Total-Count header: {total}")

    def dates():
        seen = [day(r.get("lastSeenDate")) for r in rows]
        listed = [day(r.get("listedDate")) for r in rows]
        removed = [day(r.get("removedDate")) for r in rows]
        print("status values:", dict(Counter(r.get("status") for r in rows)))
        print("lastSeenDate range:", span(seen))
        print("listedDate range:  ", span(listed))
        print("removedDate range: ", span(removed), "| non-null:", sum(1 for v in removed if v))
        print(f"lastSeenDate >= {GAP_START}:", sum(1 for v in seen if v and v >= GAP_START),
              "| listedDate > gap start:", sum(1 for v in listed if v and v > GAP_START),
              "| removedDate > gap start:", sum(1 for v in removed if v and v > GAP_START))
        oldest = min((v for v in seen if v), default=None)
        if oldest:
            print(f"page reaches back before gap start ({GAP_START})?", oldest < GAP_START,
                  f"(oldest lastSeenDate on page: {oldest})")

    def history():
        with_hist = [r for r in rows if r.get("history")]
        counts = Counter(min(len(r["history"]), 5) for r in with_hist)
        entries = [e for r in with_hist for e in r["history"].values() if isinstance(e, dict)]
        print(f"listings with history: {len(with_hist)} | entries: {len(entries)} "
              f"| entries per listing (5 = 5+): {dict(sorted(counts.items()))}")
        print("event types:", dict(Counter(e.get("event") for e in entries)))
        print("entries with removedDate:", sum(1 for e in entries if e.get("removedDate")),
              "| removedDate > gap start:", sum(1 for e in entries if day(e.get("removedDate")) > GAP_START))
        sample = next((r for r in with_hist if len(r["history"]) >= 2), None)
        if sample:
            print("anonymized sample history (key | price | listed | removed):")
            for k, e in sorted(sample["history"].items()):
                if not isinstance(e, dict):
                    continue
                print(f"  {k} | {e.get('price')} | {day(e.get('listedDate'))} | {day(e.get('removedDate'))}")

    def keys():
        print("top-level fields:", sorted({k for r in rows for k in r}))

    section(name + " dates", dates)
    section(name + " history", history)
    section(name + " fields", keys)


def main():
    if not os.environ.get("RENTCAST_API_KEY"):
        print("RENTCAST_API_KEY missing")
        sys.exit(1)
    active, active_total = fetch("Active")
    inactive, inactive_total = fetch("Inactive")
    print("Pilot made 2 API requests.")
    summarize("ACTIVE (page 1)", active, active_total)
    summarize("INACTIVE (page 1, newest seen first)", inactive, inactive_total)


if __name__ == "__main__":
    main()
