"""Add one explicitly approved summary to the public IR feed."""
import json
import os
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

path = Path("ir-approved.json")
data = json.loads(path.read_text()) if path.exists() else {"entries": {}}
code = os.environ["IR_CODE"].strip().upper()
benefit = os.environ["IR_BENEFIT"].strip()
source = os.environ["IR_SOURCE"].strip()
shares = os.environ["IR_SHARES"].strip()
holding = os.environ["IR_HOLDING"].strip()
months = os.environ["IR_MONTHS"].strip()
status = os.environ["IR_STATUS"]
if not re.fullmatch(r"[0-9A-Z]{4}", code):
    raise SystemExit("銘柄コードは英数字4文字で入力してください。")
url = urlsplit(source)
if url.scheme != "https" or not url.hostname or url.username is not None or re.search(r"\s", source):
    raise SystemExit("公式IRのHTTPS URLを入力してください。")
if not benefit or max(len(benefit), len(source), len(holding)) > 1000:
    raise SystemExit("優待内容と出典を確認してください。各欄は1000文字以内です。")
if status == "has_benefit":
    if not re.fullmatch(r"[1-9][0-9]{0,8}", shares):
        raise SystemExit("必要株数は正の整数で入力してください。")
    if months and not all(re.fullmatch(r"1[0-2]|[1-9]", month) for month in months.split("|")):
        raise SystemExit("権利確定月は 3|9 の形式で入力してください。")
elif status == "no_benefit" and not (shares or holding or months):
    pass
else:
    raise SystemExit("優待なしの場合は必要株数・保有条件・権利確定月を空欄にしてください。")

data["entries"][code] = dict(
    status=status, sourceUrl=source, benefit=benefit, shares=shares,
    holding=holding, recordMonths=months,
    checkedOn=datetime.now(ZoneInfo("Asia/Tokyo")).date().isoformat(),
)
temporary = path.with_suffix(".tmp")
temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
temporary.replace(path)
