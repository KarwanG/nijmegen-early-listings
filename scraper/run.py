"""One hourly check: fetch every source, update houses.json / houses.csv / runs log.

first_seen_* values are set once and never overwritten.
Houses already listed when the test (or a source) starts are marked existing
and left out of the stats.
"""
import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import funda  # noqa: E402
import sources  # noqa: E402
from normalize import (address_key, is_nijmegen, key_parts, parse_price,  # noqa: E402
                       same_house, split_address)

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "docs" / "data"
HOUSES_JSON = DATA / "houses.json"
HOUSES_CSV = DATA / "houses.csv"
RUNS_CSV = DATA / "runs.csv"
RUNS_JSON = DATA / "runs.json"
STATE_JSON = DATA / "state.json"
TEST_DAYS = 14
NOT_NEW = re.compile(r"verkocht|verhuurd|onder bod|onder voorbehoud|onder optie|o\.v\.|in verhuur")
CSV_FIELDS = ["address_key", "address", "agent", "price", "first_seen_agent", "first_seen_funda",
              "hours_earlier", "agent_url", "funda_url", "existing", "postcode", "city",
              "agent_status", "agent_date", "funda_via"]


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_iso(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def load(path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


class Book:
    """All houses, with lookup by key / postcode+number / fuzzy street match."""

    def __init__(self, houses):
        self.houses = houses
        self.by_key = {h["address_key"]: h for h in houses}

    def find(self, address, pc=""):
        key = address_key(address)
        if key in self.by_key:
            return self.by_key[key]
        parts = key_parts(address)
        for h in self.houses:
            hp = key_parts(h["address"])
            if pc and h.get("postcode") == pc and hp[1:] == parts[1:] and parts[1]:
                return h
            if same_house(hp, parts):
                return h
        return None

    def add(self, h):
        self.houses.append(h)
        self.by_key[h["address_key"]] = h


def new_house(address, city, pc):
    street, num, add = split_address(address)
    return {"address_key": address_key(address), "address": address, "city": city,
            "postcode": pc, "agent": "", "price": None, "first_seen_agent": None,
            "first_seen_funda": None, "hours_earlier": None, "agent_url": "", "funda_url": "",
            "existing": False, "agent_status": "", "agent_date": "", "funda_via": "",
            "last_seen_agent": None}


def main():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    DATA.mkdir(parents=True, exist_ok=True)
    book_data = load(HOUSES_JSON, {"meta": {}, "houses": []})
    meta, book = book_data["meta"], Book(book_data["houses"])
    state = load(STATE_JSON, {"baseline": {}, "funda_email_ids": []})
    first_run = not meta.get("started_utc")
    if first_run:
        meta["started_utc"] = iso(now)
        meta["ends_utc"] = iso(now + timedelta(days=TEST_DAYS))
    started, ends = parse_iso(meta["started_utc"]), parse_iso(meta["ends_utc"])

    if now > ends:
        meta["finished"] = True
        save_json(HOUSES_JSON, book_data)
        print("Test period over (14 days). Nothing fetched.")
        _github_output("finished", "true")
        return

    meta["agents"] = [{"name": n, "url": u} for n, (_, u) in sources.AGENTS.items()]
    run_rows = []

    # ---- estate agents
    for name, (fn, _) in sources.AGENTS.items():
        t0 = time.time()
        row = {"run_utc": iso(now), "source": name, "status": "ok", "pages": 0, "listings_total": 0,
               "listings_nijmegen_koop": 0, "new_houses": 0, "seconds": 0, "error": ""}
        try:
            items, pages = fn()
            row["pages"], row["listings_total"] = pages, len(items)
            baseline = name not in state["baseline"]
            for it in items:
                if not is_nijmegen(it["city"], it["postcode"]):
                    continue
                price, is_koop = parse_price(it["price_text"])
                if not is_koop or not split_address(it["address"])[1]:
                    continue
                row["listings_nijmegen_koop"] += 1
                h = book.find(it["address"], it["postcode"])
                if h is None:
                    if NOT_NEW.search(it["status"]):
                        continue  # sold / under offer when first seen: not a new listing
                    h = new_house(it["address"], it["city"], it["postcode"])
                    old_by_date = bool(it["agent_date"]) and it["agent_date"][:10] < meta["started_utc"][:10]
                    h["existing"] = baseline or old_by_date
                    book.add(h)
                    if not h["existing"]:
                        row["new_houses"] += 1
                if not h["first_seen_agent"]:
                    h["first_seen_agent"] = iso(now)
                    h["agent"], h["agent_url"] = name, it["url"]
                    h["agent_date"] = it["agent_date"]
                if h["agent"] == name:
                    h["agent_status"] = it["status"]
                    h["last_seen_agent"] = iso(now)
                    if price:
                        h["price"] = price
                    if it["postcode"] and not h.get("postcode"):
                        h["postcode"] = it["postcode"]
            if not items:
                row["status"] = "0 listings"
            state["baseline"].setdefault(name, iso(now))
        except Exception as e:  # one broken site must not stop the others
            row["status"], row["error"] = "error", f"{type(e).__name__}: {e}"[:300]
        row["seconds"] = round(time.time() - t0, 1)
        run_rows.append(row)
        print(f"{name:18} {row['status']:10} total={row['listings_total']:4} "
              f"nijmegen_koop={row['listings_nijmegen_koop']:4} new={row['new_houses']} {row['error']}")

    # ---- Funda
    fmeta = meta.setdefault("funda", {})
    funda_items = []
    if os.environ.get("FUNDA_WEB", "on") != "off":
        t0 = time.time()
        row = {"run_utc": iso(now), "source": "Funda (website)", "status": "ok", "pages": 0,
               "listings_total": 0, "listings_nijmegen_koop": 0, "new_houses": 0, "seconds": 0, "error": ""}
        try:
            got, pages, status = funda.web()
            row["pages"], row["listings_total"], row["status"] = pages, len(got), status
            if status == "ok":
                baseline = "Funda (website)" not in state["baseline"]
                for g in got:
                    g.update(time=iso(now), via="web", baseline=baseline)
                funda_items += got
                state["baseline"].setdefault("Funda (website)", iso(now))
        except Exception as e:
            row["status"], row["error"] = "error", f"{type(e).__name__}: {e}"[:300]
        row["seconds"] = round(time.time() - t0, 1)
        fmeta["web_status"] = row["status"]
        run_rows.append(row)

    t0 = time.time()
    row = {"run_utc": iso(now), "source": "Funda (alert emails)", "status": "ok", "pages": 0,
           "listings_total": 0, "listings_nijmegen_koop": 0, "new_houses": 0, "seconds": 0, "error": ""}
    try:
        seen = set(state.get("funda_email_ids", []))
        got, n_mails, status, empty = funda.email_alerts(started, seen)
        if empty:
            row["error"] = "emails without houses: " + " | ".join(empty)
        state["funda_email_ids"] = sorted(seen)
        row["status"], row["pages"], row["listings_total"] = status, n_mails, len(got)
        for g in got:
            g.update(via="email", baseline=False)
        funda_items += got
        if n_mails:
            fmeta["emails_read"] = fmeta.get("emails_read", 0) + n_mails
            fmeta["last_email_utc"] = max(g["time"] for g in got) if got else fmeta.get("last_email_utc")
    except Exception as e:
        row["status"], row["error"] = "error", f"{type(e).__name__}: {e}"[:300]
    row["seconds"] = round(time.time() - t0, 1)
    fmeta["email_status"] = row["status"]
    run_rows.append(row)

    funda_items.sort(key=lambda g: g["time"])
    for g in funda_items:
        if not funda.keep(g):
            continue
        h = book.find(g["address"])
        if h is None:
            h = new_house(g["address"].title(), g["city"].title(), "")
            h["existing"] = bool(g.get("baseline"))
            price, _ = parse_price(g.get("price_text", ""))
            h["price"] = price
            book.add(h)
        if not h["first_seen_funda"]:  # set once, never overwritten
            h["first_seen_funda"], h["funda_url"], h["funda_via"] = g["time"], g["url"], g["via"]
    for r in run_rows:
        if r["source"].startswith("Funda"):
            r["listings_nijmegen_koop"] = sum(1 for g in funda_items if funda.keep(g)
                                              and g["via"] == ("web" if "website" in r["source"] else "email"))

    # ---- derived values
    for h in book.houses:
        a, f = parse_iso(h["first_seen_agent"]), parse_iso(h["first_seen_funda"])
        h["hours_earlier"] = round((f - a).total_seconds() / 3600, 1) if a and f else None

    meta["last_run_utc"] = iso(now)
    meta["runs"] = meta.get("runs", 0) + 1
    book_data["houses"] = sorted(book.houses, key=lambda h: (h["first_seen_agent"] or h["first_seen_funda"] or ""),
                                 reverse=True)
    save_json(HOUSES_JSON, book_data)
    save_json(STATE_JSON, state)
    with HOUSES_CSV.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(book_data["houses"])
    new_file = not RUNS_CSV.exists()
    with RUNS_CSV.open("a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(run_rows[0].keys()))
        if new_file:
            w.writeheader()
        w.writerows(run_rows)
    runs = load(RUNS_JSON, [])
    runs.append({"t": iso(now), "s": {r["source"]: [r["status"], r["listings_total"],
                                                   r["listings_nijmegen_koop"], r["new_houses"]]
                                     for r in run_rows}})
    save_json(RUNS_JSON, runs[-24 * (TEST_DAYS + 2):])
    _github_output("finished", "false")


def _github_output(k, v):
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as fh:
            fh.write(f"{k}={v}\n")


if __name__ == "__main__":
    main()
