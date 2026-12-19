import os, re, json, sys, time, unicodedata, datetime as dt
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup

PREFIX = "cupdien-2fd8f52a4c"   # tiền tố topic ntfy (giữ bí mật tương đối, đừng đổi nếu đã chia sẻ)
DAYS_AHEAD = 5                  # báo trước tối đa bao nhiêu ngày
GRACE_HOURS = 24                # mục đã thấy mà nguồn tạm thiếu: giữ lại tối đa bấy nhiêu giờ
KEEP_DAYS = 7                   # số ngày lưu vào data.json cho trang web
STATE, DATA = "state.json", "docs/data.json"
# topic cũ vẫn tiếp tục nhận tin: (nguồn, phường) -> topic
SLOTS = [5, 6, 7, 8, 12, 18, 20]      # các giờ (giờ VN) mà mỗi máy có thể chọn trong app
DEFAULT_SLOT = 7                      # giờ mặc định: dùng đúng tên topic cũ nên người đã đăng ký vẫn nhận bình thường
WATCH = [x.strip() for x in (os.environ.get("WATCH") or "tan-an-khanh-hau").split(",") if x.strip()]
LEGACY = {("tan-an", "khanh-hau"): "cupdien-khanhhau-2fd8f52a4c"}
TZ = ZoneInfo("Asia/Ho_Chi_Minh")
# danh sách phường/xã có sẵn (sẽ tự bổ sung thêm khi gặp trong lịch)
SEED = {"tan-an": {"long-an": "Long An", "tan-an": "Tân An", "khanh-hau": "Khánh Hậu", "my-an": "Mỹ An"}}
WD = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]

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

def hhmm(t):
    x = re.findall(r"\d{1,2}:\d{2}", t)
    return " – ".join(x) if x else t

def when_label(n):
    return "HÔM NAY" if n == 0 else ("NGÀY MAI" if n == 1 else f"CÒN {n} NGÀY")

def build(hits, today):
    out, day = [], None
    for _, i in hits:
        if i["date"] != day:
            day = i["date"]
            out.append(("\n" if out else "") + f'📅 {when_label((day - today).days)} · {WD[day.weekday()]} {day:%d/%m}\n' + "─" * 14)
        area = i["area"] if len(i["area"]) <= 140 else i["area"][:137] + "…"
        out.append(f'🕐 {hhmm(i["time"])}\n🏘 {", ".join(i["wards"].values()) or "—"}\n📍 {area}\n🔧 {i["reason"]}\n')
    return "\n".join(out).strip()

def build_simple(hits):
    seen, out = set(), []
    for _, i in hits:
        l = f'{WD[i["date"].weekday()]} {i["date"]:%d/%m}: {hhmm(i["time"])}'
        if l not in seen:
            seen.add(l); out.append(l)
    return "\n".join(out) + "\n\nBấm để xem chi tiết."

def clip(msg, limit=3800):
    """ntfy từ chối tin > 4096 byte -> cắt gọn ở ranh giới dòng."""
    if len(msg.encode("utf-8")) <= limit:
        return msg
    lines, out, size = msg.split("\n"), [], 0
    tail = "\n…(còn nữa, bấm để xem đầy đủ)"
    for ln in lines:
        b = len((ln + "\n").encode("utf-8"))
        if size + b > limit - len(tail.encode("utf-8")):
            break
        out.append(ln); size += b
    return "\n".join(out).rstrip() + tail

def pages_url():
    r = os.environ.get("GITHUB_REPOSITORY", "")
    return f"https://{r.split('/')[0]}.github.io/{r.split('/')[1]}/" if "/" in r else None

def notify(topic, title, msg, urgent):
    body = {"topic": topic, "title": title, "message": msg,
            "priority": 4 if urgent else 3, "tags": ["zap"]}
    if pages_url():
        body["click"] = pages_url()
        body["actions"] = [{"action": "view", "label": "Mở lịch cúp điện", "url": pages_url(), "clear": True}]
    body["message"] = clip(msg)
    for attempt in range(3):
        r = requests.post("https://ntfy.sh", timeout=30, json=body)
        if r.status_code == 429:               # bị giới hạn tốc độ -> chờ rồi thử lại
            time.sleep(int(r.headers.get("Retry-After", 10)) + 1)
            continue
        if not r.ok:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
        return
    raise RuntimeError("HTTP 429: vẫn bị giới hạn sau 3 lần thử")

def main():
    now = dt.datetime.now(TZ); today = now.date()
    sources = json.load(open("sources.json", encoding="utf-8"))
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    if not isinstance(state.get("seen"), dict):
        state = {"day": {}, "seen": {}}
    old, old_full = {}, {}
    if os.path.exists(DATA):
        try:
            _prev = json.load(open(DATA, encoding="utf-8"))["sources"]
            old = {x["id"]: x.get("wards", {}) for x in _prev}
            old_full = {x["id"]: x for x in _prev}
        except Exception: pass
    out, topics, ok = [], {}, 0
    for s in sources:
        try:
            items = parse(fetch(s["url"]))
            if not items:
                raise ValueError("đọc ra 0 mục (trang lỗi hoặc đổi giao diện)")
            ok += 1
        except Exception as e:
            print("Lỗi", s["id"], e)
            if s["id"] in old_full:            # giữ nguyên dữ liệu lần trước của nguồn này
                out.append(old_full[s["id"]])
            continue
        time.sleep(1)
        items = [i for i in items if 0 <= (i["date"] - today).days <= KEEP_DAYS]
        have = {f'{i["date"]}|{i["time"]}|{i["area"]}' for i in items}
        for o in old_full.get(s["id"], {}).get("items", []):
            try: od = dt.date.fromisoformat(o["date"])
            except Exception: continue
            if od < today or f'{od}|{o["time"]}|{o["area"]}' in have:
                continue
            if "hủy" in o.get("status", "").lower() or "huỷ" in o.get("status", "").lower():
                continue
            gone = dt.datetime.fromisoformat(o["gone_since"]) if o.get("gone_since") else now
            if (now - gone).total_seconds() <= GRACE_HOURS * 3600:
                items.append(dict(o, date=od, gone_since=gone.isoformat()))
        wd = {**SEED.get(s["id"], {}), **old.get(s["id"], {})}
        for i in items:
            i["wards"] = wards(i["area"]); wd.update(i["wards"])
            n = (i["date"] - today).days
            if n > DAYS_AHEAD or "đã thực hiện" in i["status"].lower():
                continue
            tps = [(f'{PREFIX}-{s["id"]}', s["name"])]
            for w, name in i["wards"].items():
                tps.append((f'{PREFIX}-{s["id"]}-{w}', name))
                if (s["id"], w) in LEGACY:
                    tps.append((LEGACY[(s["id"], w)], name))
            for t, label in tps:
                topics.setdefault(t, {"label": label, "hits": []})["hits"].append((s["name"], i))
        out.append({"id": s["id"], "name": s["name"], "wards": dict(sorted(wd.items())),
                    "items": [dict(i, date=i["date"].isoformat()) for i in items]})
    if not ok:
        sys.exit("Không đọc được nguồn nào - có thể web đổi giao diện")
    os.makedirs("docs", exist_ok=True)
    json.dump({"updated": now.strftime("%d/%m/%Y %H:%M"), "ts": int(now.timestamp()), "prefix": PREFIX, "hours": SLOTS, "watch": WATCH, "sources": out},
              open(DATA, "w"), ensure_ascii=False, separators=(",", ":"))
    sent, names = 0, set()
    for t, v in topics.items():
        legacy = t in LEGACY.values()
        if not legacy and "*" not in WATCH and t[len(PREFIX) + 1:] not in WATCH:
            continue                                         # khu vực chưa bật thông báo
        hits = sorted(v["hits"], key=lambda h: h[1]["date"])
        keys = sorted({f'{i["date"]}|{i["time"]}|{i["area"]}' for _, i in hits})
        n0 = (hits[0][1]["date"] - today).days
        title = f'Cúp điện {when_label(n0).lower()} · {v["label"]}'
        simple_msg = build_simple(hits)
        detail_msg = None if legacy else build(hits, today)
        variants = []
        for h in ([DEFAULT_SLOT] if legacy else SLOTS):      # mỗi giờ là một topic riêng: -g<giờ>
            b = t if h == DEFAULT_SLOT else f"{t}-g{h}"
            variants.append((b, simple_msg, h))
            if detail_msg:
                variants.append((b + "-ct", detail_msg, h))
        for tt, body, h in variants:
            names.add(tt)
            if now.hour < h:
                continue                                     # chưa tới giờ của topic này
            new = [k for k in keys if k not in state["seen"].get(tt, [])]
            if state["day"].get(tt) != str(today) or new:
                try:
                    notify(tt, title, body, n0 <= 1)
                    state["day"][tt] = str(today); state["seen"][tt] = keys; sent += 1
                    time.sleep(0.4)
                except Exception as e:
                    print("Lỗi gửi", tt, e)
    state["seen"] = {t: k for t, k in state["seen"].items() if t in names}
    json.dump(state, open(STATE, "w"), ensure_ascii=False)
    print(f"{ok}/{len(sources)} nguồn, {len(topics)} topic có lịch, đã gửi {sent}")

if __name__ == "__main__":
    main()
