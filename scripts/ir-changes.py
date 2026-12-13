"""Compare verified official sources and surface unreviewed TDnet disclosures."""
import argparse
import csv
import hashlib
import json
import re
import subprocess
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from lxml import html

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 8_000_000


def digest(text):
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) < 40:
        raise ValueError("Document has insufficient readable text")
    return hashlib.sha256(text.encode()).hexdigest()


def read_source(url):
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=10) as response:
        if not response.url.startswith("https://"):
            raise ValueError("Redirect to an insecure URL")
        raw = response.read(MAX_BYTES + 1)
        charset = response.headers.get_content_charset()
    if len(raw) > MAX_BYTES:
        raise ValueError("Document exceeds size limit")
    if raw.startswith(b"%PDF"):
        result = subprocess.run(
            ["pdftotext", "-layout", "-", "-"], input=raw, capture_output=True, check=True, timeout=15
        )
        return digest(result.stdout.decode())
    for encoding in dict.fromkeys([charset, "utf-8", "cp932", "euc-jp"]):
        if not encoding:
            continue
        try:
            page = raw.decode(encoding)
            break
        except (UnicodeError, LookupError):
            continue
    else:
        raise ValueError("Document encoding could not be read")
    document = html.fromstring(page)
    for node in document.xpath("//script|//style|//noscript"):
        node.drop_tree()
    full_text = document.text_content()
    for node in document.xpath("//nav|//header|//footer"):
        node.drop_tree()
    main = document.xpath("//main|//*[@role='main']")
    benefit_terms = re.compile(r"株主.*優待|ご優待|dポイントを進呈", re.S)
    for node in [*main, document]:
        text = node.text_content()
        if benefit_terms.search(unicodedata.normalize("NFKC", text)):
            return digest(text)
    if benefit_terms.search(unicodedata.normalize("NFKC", full_text)):
        return digest(full_text)
    raise ValueError("Could not identify shareholder-benefit content")


def inspect(row, baseline, accepted):
    code = row["code"]
    url = row["sourceUrl"]
    old = baseline.get(code)
    try:
        fingerprint = read_source(url)
    except Exception as error:
        return row, "取得失敗", type(error).__name__, None
    if old is None:
        return row, "初回記録", "", fingerprint
    if old["url"] != url or old["sha256"] != fingerprint:
        return row, "差分を確認済み" if code in accepted else "差分あり・要確認", "", fingerprint
    return row, "変更なし", "", fingerprint


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--tdnet", type=Path, help="Snapshot from tdnet-review.py --snapshot")
    parser.add_argument("--accept", action="append", default=[], metavar="CODE", help="Replace baseline for a manually verified change")
    parser.add_argument("--codes", nargs="*", help="Compare only these security codes")
    args = parser.parse_args()
    baseline = json.loads(args.baseline.read_text()) if args.baseline.exists() else {}
    reviewed_at = datetime.now(ZoneInfo("Asia/Tokyo")).isoformat(timespec="seconds")
    with (ROOT / "benefits-ir-starter.csv").open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    reviewed_links = {row["sourceUrl"] for row in rows}
    reviewed_links.update(json.loads((ROOT / "web/tdnet-reviews.json").read_text()))
    codes = set(args.codes) if args.codes is not None else None
    if codes is not None:
        rows = [row for row in rows if row["code"] in codes]
    events = []
    if args.tdnet:
        snapshot = json.loads(args.tdnet.read_text())
        for entry in snapshot["entries"]:
            if entry["url"] not in reviewed_links and (codes is None or entry["code"] in codes):
                events.append([entry["code"], entry["name"], "TDnet未確認", entry["url"], entry["title"]])
    updated = baseline.copy()
    accepted = set(args.accept)
    with ThreadPoolExecutor(max_workers=6) as pool:
        for row, state, note, fingerprint in pool.map(lambda row: inspect(row, baseline, accepted), rows):
            code = row["code"]
            if state in {"初回記録", "差分を確認済み"}:
                updated[code] = {"url": row["sourceUrl"], "sha256": fingerprint, "recordedAt": reviewed_at}
            events.append([code, row["name"], state, row["sourceUrl"], note])
    if updated != baseline:
        temporary = args.baseline.with_suffix(".tmp")
        temporary.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(args.baseline)
    priorities = {"TDnet未確認": 0, "差分あり・要確認": 1, "取得失敗": 2, "初回記録": 3}
    events.sort(key=lambda entry: priorities.get(entry[2], 4))
    with args.report.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["証券コード", "銘柄名", "確認状況", "公式URL", "注記"])
        writer.writerows(events)
    for state in dict.fromkeys(entry[2] for entry in events):
        print(state, sum(row[2] == state for row in events))


if __name__ == "__main__":
    main()
