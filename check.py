import os, re, json, sys, datetime as dt
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup

URL = "https://lichcupdien.org/lich-cup-dien-thanh-pho-tan-an-long-an"
KEYWORDS = ["khánh hậu", "lợi bình nhơn"]   # sửa nếu cần (viết thường)
DAYS_AHEAD = 5
NTFY_TOPIC = "cupdien-khanhhau-2fd8f52a4c"                        # đổi nếu muốn, rồi sửa cả docs/index.html
STATE, DATA = "state.json", "docs/data.json"
TZ = ZoneInfo("Asia/Ho_Chi_Minh")

def fetch():
    r = requests.get(URL, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    text = BeautifulSoup(r.text, "html.parser").get_text("\n")
    return re.sub(r"\n\s*\n+", "\n", text)

def parse(text):
    items = []
    for blk in text.split("Điện lực:")[1:]:
        g = lambda k: (re.search(k + r":\s*\n?(.+)", blk) or [None, ""])[1].strip()
        m = re.search(r"(\d+) tháng (\d+) năm (\d+)", blk)
        if not m:
            continue
        d, mo, y = map(int, m.groups())
        items.append(dict(date=dt.date(y, mo, d), time=g("Thời gian"),
                          area=g("Khu vực"), reason=g("Lý do"), status=g("Trạng thái")))
    return items

def notify(title, msg, urgent):
    requests.post("https://ntfy.sh", timeout=30, json={
        "topic": NTFY_TOPIC, "title": title, "message": msg,
        "priority": 4 if urgent else 3, "tags": ["zap"],
        "click": "https://ntfy.sh/" + NTFY_TOPIC}).raise_for_status()

def main():
    now = dt.datetime.now(TZ); today = now.date()
    items = parse(fetch())
    if not items:
        sys.exit("Không đọc được lịch - có thể web đổi giao diện")
    hits = [i for i in items
            if 0 <= (i["date"] - today).days <= DAYS_AHEAD
            and "đã thực hiện" not in i["status"].lower()
            and any(k in i["area"].lower() for k in KEYWORDS)]
    hits.sort(key=lambda x: x["date"])
    # ghi dữ liệu cho trang PWA
    os.makedirs("docs", exist_ok=True)
    json.dump({"updated": now.strftime("%d/%m/%Y %H:%M"), "topic": NTFY_TOPIC,
               "hits": [dict(i, date=i["date"].strftime("%d/%m/%Y"),
                             days=(i["date"] - today).days) for i in hits]},
              open(DATA, "w"), ensure_ascii=False, indent=1)
    state = json.load(open(STATE)) if os.path.exists(STATE) else {"day": "", "seen": []}
    keys = [f'{i["date"]}|{i["time"]}|{i["area"]}' for i in hits]
    new = [k for k in keys if k not in state["seen"]]
    if hits and (state["day"] != str(today) or new):
        lines = []
        for i in hits:
            n = (i["date"] - today).days
            when = "HÔM NAY" if n == 0 else ("NGÀY MAI" if n == 1 else f"còn {n} ngày")
            lines.append(f'{i["date"]:%d/%m} ({when}) {i["time"]}\n{i["area"]}\n{i["reason"]}')
        urgent = (hits[0]["date"] - today).days <= 1
        notify("⚡ Sắp cúp điện khu vực Khánh Hậu", "\n\n".join(lines), urgent)
        state = {"day": str(today), "seen": sorted(set(state["seen"] + keys))[-200:]}
        json.dump(state, open(STATE, "w"), ensure_ascii=False)
    print(f"{len(hits)} lịch khớp, {len(new)} mới")

if __name__ == "__main__":
    main()
