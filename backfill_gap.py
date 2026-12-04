"""backfill_gap.py - one-time rebuild of weekly snapshots missed Nov 4 - Dec 2 2026.

Spends exactly ONE RentCast request (Inactive, page 1, newest-seen first). A
listing active on a missed Wednesday D was last seen on/after D, so it is either
in the 2026-12-04 capture already stored in rent_history.csv or on that page.
Each listing's own `history` gives every listing episode (listed/removed/price),
so "active on D" = some episode with listedDate <= D and (removed is null or > D).

Rebuilt rows are tagged capture_method = "reconstructed". Existing rows are
never modified; reruns are idempotent (skips (capture_date, id) already present).
"""
import os
import sys
from datetime import date

import pandas as pd
import requests

URL = "https://api.rentcast.io/v1/listings/rental/long-term"
HIST = "rent_history.csv"
PRICE_HIST = "rent_price_history.csv"
MISSED = ["2026-11-04", "2026-11-11", "2026-11-18", "2026-11-25", "2026-12-02"]
MIN_ROWS, MAX_ROWS = 300, 900


def day(v):
    return v[:10] if isinstance(v, str) and v else ""


def nn(v):
    return None if v is None or (isinstance(v, float) and pd.isna(v)) else v


def flatten(rec):
    out = {k: v for k, v in rec.items() if k not in ("history", "hoa")}
    out["hoa_fee"] = (rec.get("hoa") or {}).get("fee")
    return out


def episodes(rec, hist_entries):
    eps = []
    for e in hist_entries:
        if isinstance(e, dict) and day(e.get("listedDate")):
            eps.append((day(e["listedDate"]), day(e.get("removedDate")), e.get("price"), e.get("listedDate")))
    if not eps and day(rec.get("listedDate")):
        eps.append((day(rec["listedDate"]), day(rec.get("removedDate")), rec.get("price"), rec.get("listedDate")))
    return eps


def fetch_inactive():
    r = requests.get(
        URL,
        headers={"accept": "application/json", "X-Api-Key": os.environ["RENTCAST_API_KEY"]},
        params={"city": "El Paso", "state": "TX", "status": "Inactive", "limit": 500, "offset": 0},
        timeout=60,
    )
    r.raise_for_status()
    return r.json()


def build(existing, inactive):
    cols = list(existing.columns)
    last = existing[existing.capture_date == existing.capture_date.max()]
    ph = pd.read_csv(PRICE_HIST, dtype=str) if os.path.isfile(PRICE_HIST) else pd.DataFrame()
    ph_by_id = {}
    for rec in ph.to_dict("records"):
        ph_by_id.setdefault(rec["id"], []).append(
            {"listedDate": nn(rec.get("listedDate")), "removedDate": nn(rec.get("removedDate")), "price": nn(rec.get("price"))})

    sources = {}
    for rec in last.to_dict("records"):
        rec = {k: nn(v) for k, v in rec.items()}
        sources[rec["id"]] = (rec, episodes(rec, ph_by_id.get(rec["id"], [])))
    for rec in inactive:
        if rec["id"] in sources:
            continue
        sources[rec["id"]] = (flatten(rec), episodes(rec, (rec.get("history") or {}).values()))

    have = set(zip(existing.capture_date, existing.id))
    rows = []
    for d in MISSED:
        dd = date.fromisoformat(d)
        for pid, (tmpl, eps) in sources.items():
            hit = [e for e in eps if e[0] <= d and (not e[1] or e[1] > d)]
            if not hit or (d, pid) in have:
                continue
            listed, _, price, listed_full = max(hit, key=lambda e: e[0])
            row = {c: tmpl.get(c) for c in cols}
            row.update(capture_date=d, price=price, listedDate=listed_full, removedDate=None, status="Active",
                       daysOnMarket=(dd - date.fromisoformat(listed)).days, lastSeenDate=d + "T12:00:00.000Z",
                       capture_method="reconstructed")
            rows.append(row)
    return pd.DataFrame(rows, columns=cols + ["capture_method"])


def main():
    if not os.environ.get("RENTCAST_API_KEY"):
        print("::error::RENTCAST_API_KEY missing")
        sys.exit(1)
    existing = pd.read_csv(HIST, dtype=str)
    inactive = fetch_inactive()  # the only API request
    print(f"1 API request made; {len(inactive)} inactive listings returned")
    oldest = min(day(r.get("lastSeenDate")) for r in inactive if r.get("lastSeenDate"))
    if oldest >= MISSED[0]:
        print(f"::error::Inactive page only reaches back to {oldest}; coverage incomplete, nothing written")
        sys.exit(1)
    new = build(existing, inactive)
    counts = new.groupby("capture_date").size().to_dict()
    print("rebuilt rows per week:", counts)
    if new.empty:
        print("Nothing to add (already rebuilt).")
        return
    if len(counts) != len(MISSED) or any(not MIN_ROWS <= n <= MAX_ROWS for n in counts.values()):
        print("::error::Row counts outside sane bounds; nothing written")
        sys.exit(1)
    out = pd.concat([existing, new], ignore_index=True)
    out = out.iloc[out.capture_date.argsort(kind="stable")]
    out.to_csv(HIST, index=False)
    print(f"Wrote {len(new)} rows; file now {len(out)} rows")


if __name__ == "__main__":
    main()
