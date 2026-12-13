"""Gather up to 50 candidate reviews and scan already verified IR sources."""
import argparse
import csv
import fcntl
import json
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from lxml import html

ROOT = Path(__file__).resolve().parents[1]
ITEMS = {
    "優待内容": r"贈呈|優待内容|円相当|円分|ポイント",
    "必要株数": r"[0-9０-９,，]+\s*株|単元",
    "保有条件": r"継続保有|保有期間|同一株主番号",
    "適用時期": r"基準日|権利確定|適用|初回|廃止|変更時期",
}
TDNET = re.compile(r"https://www\.release\.tdnet\.info/inbs/[0-9]+\.pdf")


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def fetch(url):
    if urlsplit(url).scheme != "https":
        raise ValueError("Requires HTTPS")
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=7) as response:
        data = response.read(4_000_001)
        if len(data) > 4_000_000 or urlsplit(response.url).scheme != "https":
            raise ValueError("Invalid source response")
        return response.url, data, response.headers.get_content_charset()


def document(data, charset):
    for encoding in dict.fromkeys([charset, "utf-8", "cp932", "euc-jp"]):
        if encoding:
            try:
                return html.fromstring(data.decode(encoding))
            except (UnicodeError, LookupError):
                continue
    raise ValueError("Unreadable HTML")


def links(doc, page):
    for anchor in doc.xpath("//a[@href]"):
        label = " ".join(anchor.text_content().split())
        url = urldefrag(urljoin(page, anchor.get("href")))[0]
        if urlsplit(url).scheme == "https":
            yield label, url


def pdf_sections(data):
    result = subprocess.run(
        ["pdftotext", "-layout", "-", "-"], input=data, capture_output=True, check=True, timeout=15
    )
    return [(str(i), page.splitlines()) for i, page in enumerate(result.stdout.decode().split("\f"), 1)]


def html_sections(doc):
    for node in doc.xpath("//script|//style|//noscript"):
        node.drop_tree()
    return [("", list(doc.itertext()))]


def snippets(sections, from_listing=False):
    normalized = [(page, [" ".join(item.split()) for item in lines if item.strip()]) for page, lines in sections]
    all_text = " ".join(line for _, lines in normalized for line in lines)
    if not from_listing and "優待" not in all_text:
        return {}
    findings = {}
    for label, regex in ITEMS.items():
        excerpts = []
        for page, lines in normalized:
            for index, line in enumerate(lines):
                if re.search(regex, line):
                    excerpt = " / ".join(lines[max(0,index-1):index+2])[:240]
                    excerpts.append(f"PDF {page}頁: {excerpt}" if page else excerpt)
                if len(excerpts) == 2:
                    break
            if len(excerpts) == 2:
                break
        if excerpts:
            findings[label] = " ｜ ".join(excerpts)
    return findings


def rank_link(label, url):
    if "優待" in label and len(label) < 130:
        return 0
    if re.search(r"yutai|benefit|preferential|privilege", url, re.I):
        return 1
    if re.search(r"株主|投資家|^IR$|^IR情報$", label) and len(label) < 35:
        return 2
    return 10


def inspect(candidate, disclosure):
    output = {"証券コード": candidate["code"], "銘柄名": candidate["name"], "結果": "要追加確認",
              "出典候補": "", "注記": "優待の根拠資料を特定できませんでした"}
    seed = candidate["official_hint"]
    if not seed and not disclosure:
        try:
            directory = candidate["directory_url"]
            if urlsplit(directory).hostname == "www.kabuyutai.com":
                final, raw, charset = fetch(directory)
                if urlsplit(final).hostname == "www.kabuyutai.com":
                    seed = next((url for title, url in links(document(raw, charset), final)
                                 if "この企業の公式ホームページ" in title), "")
        except (OSError, ValueError):
            pass
    if not seed and not disclosure:
        output["注記"] = "公式URL未特定。企業名・証券コードから公式IRを探してください。"
        return output
    pending = [(1, seed)] if seed else []
    if seed and urlsplit(seed).path in ("", "/"):
        pending.append((3, urljoin(seed, "/ir/")))
    if disclosure and TDNET.fullmatch(disclosure):
        pending.append((-1, disclosure))
    seen = set()
    best = ({}, "")
    while pending and len(seen) < 5:
        pending.sort()
        rank, url = pending.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            final, raw, charset = fetch(url)
            if raw.startswith(b"%PDF"):
                fields = snippets(pdf_sections(raw), bool(TDNET.fullmatch(final)))
            else:
                doc = document(raw, charset)
                domain = (urlsplit(final).hostname or "").removeprefix("www.")
                for label, link in links(doc, final):
                    score = rank_link(label, link)
                    link_host = (urlsplit(link).hostname or "").removeprefix("www.")
                    if score < 3 and (link_host == domain or TDNET.fullmatch(link)):
                        pending.append((score, link))
                fields = snippets(html_sections(doc))
            if len(fields) > len(best[0]) and (rank <= 1 or len(fields) >= 3):
                best = fields, final
            if len(best[0]) == len(ITEMS):
                break
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
    fields, source = best
    if source:
        output.update(fields, 出典候補=source, 結果="下書き・原文確認待ち" if len(fields) >= 2 else "要追加確認",
                      注記="抜粋候補。算定条件・表の対応関係と公式出典を確認してください。")
    elif seed:
        output["出典候補"] = seed
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--limit", type=int, choices=range(1, 51), default=50)
    parser.add_argument("--initial", action="store_true", help="Once-through inventory of the full universe")
    args = parser.parse_args()
    state, reports = args.state.resolve(), args.reports.resolve()
    state.mkdir(parents=True, exist_ok=True)
    reports.mkdir(parents=True, exist_ok=True)

    with (state / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        run_batch(state, reports, args.limit, args.initial)


def run_batch(state, reports, limit, initial):
    progress = state / "research-progress.json"
    recorded = json.loads(progress.read_text()) if progress.exists() else {}
    snapshot = state / "tdnet.json"
    if not snapshot.exists():
        shutil.copyfile(ROOT / "web/tdnet-snapshot.json", snapshot)
    fetch_status = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts/tdnet-review.py"), "--snapshot", str(snapshot)],
        check=False,
    ).returncode
    feed = json.loads(snapshot.read_text())
    tdnet = {entry["code"]: entry["url"] for entry in reversed(feed["entries"])}
    verified = {row["code"] for row in read_csv(ROOT / "benefits-ir-starter.csv")}
    today = datetime.now(ZoneInfo("Asia/Tokyo")).date().isoformat()
    universe = read_csv(ROOT / "ir-universe.csv")
    if initial:
        queue = [row for row in universe if row["code"] not in recorded]
    else:
        remaining = limit - sum(item["date"] == today for item in recorded.values())
        queue = [
            row for row in universe
            if recorded.get(row["code"], {}).get("date") != today
            and (row["official_hint"] or row["directory_url"] or row["code"] in tdnet)
        ]
        queue.sort(key=lambda row: (
            recorded.get(row["code"], {}).get("date", ""),
            row["code"] not in tdnet,
        ))
        queue = queue[:max(0, remaining)]

    baseline = state / "ir-baseline.json"
    if not baseline.exists():
        shutil.copyfile(ROOT / "ir-baseline.seed.json", baseline)
    print(f"今回の対象 {len(queue)}銘柄", flush=True)
    for start in range(0, len(queue), limit):
        picked = queue[start:start + limit]
        comparison = reports / (f"ir-changes-{picked[0]['code']}.csv" if initial else "ir-changes.csv")
        process_batch(picked, verified, tdnet, recorded, reports, baseline, snapshot, comparison, today)
        temporary = progress.with_suffix(".tmp")
        temporary.write_text(json.dumps(recorded, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(progress)
        print(f"今回の進捗 {start + len(picked)}/{len(queue)}銘柄", flush=True)
    if fetch_status:
        print("TDnetの取得に失敗したため、保存済みの一覧を使いました。")
    if not queue:
        print("今回の処理対象はありません。")


def process_batch(picked, verified, tdnet, recorded, reports, baseline, snapshot, comparison, today):
    with ThreadPoolExecutor(max_workers=6) as pool:
        drafts = list(pool.map(lambda row: inspect(row, tdnet.get(row["code"])), picked))

    fields = ["証券コード", "銘柄名", "結果", "出典候補", *ITEMS, "注記"]
    report = reports / "ir-drafts.csv"
    prior = read_csv(report) if report.exists() else []
    new_codes = {row["証券コード"] for row in drafts}
    temporary = report.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
        output = csv.DictWriter(stream, fieldnames=fields)
        output.writeheader()
        output.writerows([row for row in prior if row["証券コード"] not in new_codes] + drafts)
    temporary.replace(report)
    subprocess.run([
        sys.executable, "-B", str(ROOT / "scripts/ir-changes.py"),
        "--baseline", str(baseline), "--report", str(comparison), "--tdnet", str(snapshot),
        "--codes", *(row["code"] for row in picked if row["code"] in verified),
    ], check=True)
    for row in drafts:
        recorded[row["証券コード"]] = {
            "date": today, "status": row["結果"],
        }


if __name__ == "__main__":
    main()
