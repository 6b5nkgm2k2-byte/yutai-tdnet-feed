"""Export shareholder-benefit disclosures for human review."""

import argparse
import csv
import json
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin
from urllib.request import urlopen

BASE = "https://www.release.tdnet.info/inbs/"


class DisclosureRows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.field = None
        self.row = {}
        self.candidates = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "tr":
            self.row = {}
        if tag == "td":
            classes = (attributes.get("class") or "").split()
            self.field = next((name for name in ("kjCode", "kjName", "kjTitle") if name in classes), None)
        if tag == "a" and self.field == "kjTitle":
            href = attributes.get("href") or ""
            if re.fullmatch(r"[0-9]+\.pdf", href):
                self.row["url"] = urljoin(BASE, href)

    def handle_data(self, data):
        if self.field:
            self.row[self.field] = self.row.get(self.field, "") + data

    def handle_endtag(self, tag):
        if tag == "td":
            self.field = None
        if tag == "tr":
            title = " ".join(self.row.get("kjTitle", "").split())
            if self.row.get("url") and "株主優待" in title:
                self.candidates.append({
                    "code": self.row.get("kjCode", "").strip().removesuffix("0"),
                    "name": self.row.get("kjName", "").strip(),
                    "title": title,
                    "url": self.row["url"],
                })


def download(path):
    with urlopen(urljoin(BASE, path), timeout=15) as response:
        return response.read(3_000_000).decode("utf-8")


def disclosures_for(day):
    stamp = day.strftime("%Y%m%d")
    first = f"I_list_001_{stamp}.html"
    initial = download(first)
    if "TDnet" not in initial and "適時開示" not in initial and "kjCode" not in initial:
        raise ValueError(f"Unexpected TDnet response for {day}")
    pages = sorted({first, *re.findall(rf"I_list_[0-9]{{3}}_{stamp}\.html", initial)})
    candidates = {}
    for page in pages:
        html = initial if page == first else download(page)
        disclosures = DisclosureRows()
        disclosures.feed(html)
        for row in disclosures.candidates:
            candidates[row["url"]] = {"display_date": day.isoformat(), **row}
    return candidates, len(pages)


def refresh_snapshot(path):
    index = download("I_main_00.html")
    stamps = list(dict.fromkeys(re.findall(r"I_list_001_([0-9]{8})\.html", index)))[:5]
    if not stamps:
        raise ValueError("TDnet index contains no list dates")
    dates = [datetime.strptime(stamp, "%Y%m%d").date() for stamp in stamps]
    candidates = {}
    for day in dates:
        entries, _ = disclosures_for(day)
        for url, row in entries.items():
            candidates.setdefault(url, row)
    next_snapshot = {
        "dates": [day.isoformat() for day in dates],
        "entries": list(candidates.values()),
    }
    if path.exists() and json.loads(path.read_text(encoding="utf-8")) == next_snapshot:
        print("No change to the published TDnet list")
        return
    next_snapshot["updatedAt"] = datetime.now(ZoneInfo("Asia/Tokyo")).isoformat(timespec="seconds")
    if path.exists():
        old_snapshot = json.loads(path.read_text(encoding="utf-8"))
        if all(old_snapshot.get(key) == next_snapshot[key] for key in ("dates", "entries")):
            print("No change to the published TDnet list")
            return
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(next_snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
    print(f"{len(candidates)} disclosures across {len(dates)} days")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("date", type=date.fromisoformat, nargs="?")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--snapshot", type=Path)
    args = parser.parse_args()
    if args.snapshot and args.date is None and args.output is None:
        refresh_snapshot(args.snapshot)
        return
    if args.date is None or args.output is None or args.snapshot:
        parser.error("Provide a date and --output, or use --snapshot by itself")
    candidates, pages = disclosures_for(args.date)
    with args.output.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=["display_date", "code", "name", "title", "url"])
        writer.writeheader()
        writer.writerows(candidates.values())
    print(f"{len(candidates)} candidates from {pages} pages")


if __name__ == "__main__":
    main()
