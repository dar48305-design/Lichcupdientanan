import os, re, json, sys, time, unicodedata, datetime as dt
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup

PREFIX = "cupdien-2fd8f52a4c"   # tiền tố topic ntfy (giữ bí mật tương đối, đừng đổi nếu đã chia sẻ)
DAYS_AHEAD = 5                  # báo trước tối đa bao nhiêu ngày
KEEP_DAYS = 7                   # số ngày lưu vào data.json cho trang web
STATE, DATA = "state.json", "docs/data.json"
# topic cũ vẫn tiếp tục nhận tin: (nguồn, phường) -> topic
LEGACY = {("tan-an", "khanh-hau"): "cupdien-khanhhau-2fd8f52a4c"}
TZ = ZoneInfo("Asia/Ho_Chi_Minh")
STOP = {"tỉnh","thành","huyện","quận","tp","thị","khu","kp","ấp","đường","quốc","và","việt","nam","tây","ninh","long","xã","phường"}
STOP.discard("long")  # "Long An" là tên phường thật

def slug(s):
    s = unicodedata.normalize("NFD", s.lower().replace("đ", "d"))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")

def wards(area):
    out = {}
    for m in re.finditer(r"(?<!tác )\b(?:phường|xã|thị trấn|p\.)\s+([^,;.\-–()\n]+)", area, re.I):
        words = []
        for w in m.group(1).split():
            if w.lower() in STOP - {"phường","xã"} or len(words) >= 4:
                break
            words.append(w)
        if words:
            name = " ".join(words).lower().title()
            out[slug(name)] = name
    return out

def fetch(url):
    r = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    text = BeautifulSoup(r.text, "html.parser").get_text("\n")
    return re.sub(r"\n\s*\n+", "\n", text)

def parse(text):
    items = []
    for blk in text.split("Điện lực:")[1:]:
        b = re.sub(r"\s+", " ", blk)   # gộp dòng: web tách "Từ", "07:30", "đến", "16:00" thành nhiều dòng
        m = re.search(r"(\d+) tháng (\d+) năm (\d+)", b)
        if not m:
            continue
        d, mo, y = map(int, m.groups())
        f = lambda p: (re.search(p, b) or [None, ""])[1].strip()
        st = re.search(r"Trạng thái:\s*(Đã duyệt|Đã thực hiện|Đang thực hiện|Chờ duyệt|Hủy|Huỷ|\S+(?: \S+)?)", b)
        items.append(dict(date=dt.date(y, mo, d), time=f(r"Thời gian:\s*(.*?)\s*Khu vực:"),
                          area=f(r"Khu vực:\s*(.*?)\s*Lý do:"), reason=f(r"Lý do:\s*(.*?)\s*Trạng thái:"),
                          status=st.group(1) if st else ""))
    return items

def notify(topic, title, msg, urgent):
    requests.post("https://ntfy.sh", timeout=30, json={
        "topic": topic, "title": title, "message": msg,
        "priority": 4 if urgent else 3, "tags": ["zap"]}).raise_for_status()

def main():
    now = dt.datetime.now(TZ); today = now.date()
    sources = json.load(open("sources.json", encoding="utf-8"))
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    if not isinstance(state.get("seen"), dict):
        state = {"day": {}, "seen": {}}
    out, topics, ok = [], {}, 0
    for s in sources:
        try:
            items = parse(fetch(s["url"])); ok += 1
        except Exception as e:
            print("Lỗi", s["id"], e); continue
        time.sleep(1)
        items = [i for i in items if -0 <= (i["date"] - today).days <= KEEP_DAYS]
        wd = {}
        for i in items:
            i["wards"] = wards(i["area"]); wd.update(i["wards"])
            n = (i["date"] - today).days
            if n > DAYS_AHEAD or "đã thực hiện" in i["status"].lower():
                continue
            tps = [f'{PREFIX}-{s["id"]}'] + [f'{PREFIX}-{s["id"]}-{w}' for w in i["wards"]]
            tps += [LEGACY[(s["id"], w)] for w in i["wards"] if (s["id"], w) in LEGACY]
            for t in tps:
                topics.setdefault(t, []).append((s["name"], i))
        out.append({"id": s["id"], "name": s["name"], "wards": wd,
                    "items": [dict(i, date=i["date"].isoformat()) for i in items]})
    if not ok:
        sys.exit("Không đọc được nguồn nào - có thể web đổi giao diện")
    os.makedirs("docs", exist_ok=True)
    json.dump({"updated": now.strftime("%d/%m/%Y %H:%M"), "prefix": PREFIX, "sources": out},
              open(DATA, "w"), ensure_ascii=False, separators=(",", ":"))
    sent = 0
    for t, hits in topics.items():
        hits.sort(key=lambda h: h[1]["date"])
        keys = sorted({f'{i["date"]}|{i["time"]}|{i["area"]}' for _, i in hits})
        new = [k for k in keys if k not in state["seen"].get(t, [])]
        if state["day"].get(t) != str(today) or new:
            lines = []
            for _, i in hits:
                n = (i["date"] - today).days
                when = "HÔM NAY" if n == 0 else ("NGÀY MAI" if n == 1 else f"còn {n} ngày")
                lines.append(f'{i["date"]:%d/%m} ({when}) {i["time"]}\n{i["area"]}\n{i["reason"]}')
            try:
                notify(t, "Sắp cúp điện khu vực của bạn", "\n\n".join(lines),
                       (hits[0][1]["date"] - today).days <= 1)
                state["day"][t] = str(today); state["seen"][t] = keys; sent += 1
            except Exception as e:
                print("Lỗi gửi", t, e)
    state["seen"] = {t: k for t, k in state["seen"].items() if t in topics}
    json.dump(state, open(STATE, "w"), ensure_ascii=False)
    print(f"{ok}/{len(sources)} nguồn, {len(topics)} topic có lịch, đã gửi {sent}")

if __name__ == "__main__":
    main()
