"""打法數值的存檔：讀、檢查範圍、換新版、退回上一版。只有數值，不會改程式。

  experience/打法設定_起始.json   隨程式附的
  experience/打法設定.json        這台電腦自己調過的；刪掉就回到起始的
"""
import json
import time
from pathlib import Path

HOME = Path(__file__).resolve().parent / "experience"
STARTER, MINE = HOME / "打法設定_起始.json", HOME / "打法設定.json"
# 每個數值的 (最小, 最大, 一次調多少)；超出範圍的不採用
RANGES = {"gain_min": (0.0, 0.2, 0.03), "interest": (0.0, 4.0, 0.75), "keep_early": (0, 25, 5), "keep_mid": (0, 25, 5), "keep_full": (0, 30, 5),
          "swap_min": (0.03, 0.4, 0.05), "grow_ahead": (1, 10, 2), "danger": (0.0, 5.0, 0.5), "spend": (0, 8, 2), "loose_min": (0.0, 0.1, 0.02), "max_reroll": (1, 8, 2)}


def good(values):
    """只留認得、型別對、在範圍內的。"""
    return {k: v for k, v in (values if isinstance(values, dict) else {}).items() if k in RANGES and type(v) in (int, float) and RANGES[k][0] <= v <= RANGES[k][1]}


def read(path=None):
    """{"version", "values", "history"}；沒有自己的就用起始的，檔案壞掉也不影響打牌。"""
    for p in ([path] if path else [MINE, STARTER]):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            return {"version": int(d["version"]), "values": good(d["values"]), "history": list(d.get("history", [])), "back": bool(d.get("back"))}
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            continue
    return {"version": 0, "values": {}, "history": [], "back": False}


loaded = 0                                   # 這次啟動用的是哪一版；經驗要記這個，不是檔案現在的版本


def load():
    global loaded
    d = read()
    loaded = d["version"]
    return d["values"]


def rejected():
    """實機退回過的數值，不再採用。"""
    return [h["values"] for h in read()["history"] if h.get("bad")]


def adopt(values, why, path=None, back=False):
    """換成新的數值，舊的留在 history 可以退回。back：這是退回，舊的記成不要再用。"""
    now = read()
    now["history"].append({"version": now["version"], "values": now["values"], "until": time.strftime("%Y-%m-%d %H:%M"), "why": why, "bad": back})
    out = {"version": max(now["version"] + 1, int(time.strftime("%y%m%d%H%M%S"))), "values": good(values), "back": back, "history": now["history"][-20:]}
    path = path or MINE
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    temp.replace(path)
    return out


def check(games, say=print):
    """實機變差就退回上一版。只比同一個難度：這一版最近 6 局贏不到 3 局，上一版至少 4 局而且贏七成以上。退回來的那一版不再退。"""
    now = read()
    if not now["history"] or now["back"] or not games:
        return False
    title = games[-1].get("title")
    games = [g for g in games if g.get("title") == title]
    back = now["history"][-1]
    mine = [g["won"] for g in games if g.get("tuning") == now["version"]][-6:]
    before = [g["won"] for g in games if g.get("tuning", 0) == back["version"]]
    if len(mine) < 6 or sum(mine) > 2 or len(before) < 4 or sum(before) < 0.7 * len(before):
        return False
    adopt(back["values"], f"退回：第 {now['version']} 版最近 6 局只贏 {sum(mine)} 局", back=True)
    say(f"打法設定退回第 {back['version']} 版的數值")
    return True