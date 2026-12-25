"""經驗：每局打完從紀錄整理一份，存在 experience 資料夾；下一局給 DeepSeek 參考，也給人看。

  experience/starter/*.json   隨程式附的起始經驗（我們實測的局）
  experience/mine/*.json      這台電腦自己打的局；更新程式不會動到，刪掉就回到起始經驗
只記牌局內容，不記 UID、金鑰，也不上傳。執行時只寫資料，不改程式。
  sc_learn.py                 重做 experience/經驗筆記.md
"""
import json
import re
import sys
import time
from collections import Counter, defaultdict

sys.dont_write_bytecode = True
import sc_tuning
from sc_eyes import HERE

HOME = HERE / "experience"
STARTER, MINE = HOME / "starter", HOME / "mine"
SURE = 5                                    # 至少幾局才不算「推測」
DEAL = re.compile(r"第 (\d+)/(\d+) 輪 (\d+)/(\d+)，出牌 (\d+) 棄牌 (\d+)")
MOVE = re.compile(r"→ (出牌|棄牌) .*過關率約 (\d+)%")
CHECK = re.compile(r"計分核對：(\S+) (\d+) 級，算 (\d+)、實際 (\d+|None)")
BUY = re.compile(r"買 (\S+)（(\d+)）(?:，附魔 (\S+))?")
POWER = re.compile(r"商店：線索 (\d+)，.*?目前約 (\d+) 分")


def record(lines, won, title=""):
    """一局的紀錄（play.jsonl 的每行 dict）-> 整理好的一份。"""
    g = {"at": time.strftime("%Y-%m-%d %H:%M"), "won": won, "title": title, "tuning": sc_tuning.loaded, "rounds": 0, "targets": {}, "plays": [], "discards": [],
         "buys": [], "shops": [], "rerolls": 0, "asked": 0, "no_answer": 0, "unknown": []}
    at = 0
    for d in lines:
        t = d["text"]
        if m := DEAL.match(t):
            at, g["rounds"] = int(m[1]), int(m[2])
            g["targets"][str(at)] = int(m[4])
            left = int(m[6])
        elif m := MOVE.match(t):
            if m[1] == "棄牌":
                g["discards"].append({"round": at, "left": left, "chance": int(m[2])})
        elif m := CHECK.match(t):
            g["plays"].append({"round": at, "hand": m[1], "level": int(m[2]), "want": int(m[3]), "got": None if m[4] == "None" else int(m[4])})
        elif m := BUY.match(t):
            g["buys"].append({"round": at, "name": m[1], "price": int(m[2]), "enchant": m[3]})
        elif m := POWER.match(t):
            g["shops"].append({"round": at, "clues": int(m[1]), "power": int(m[2])})
        elif t.startswith("換一批"):
            g["rerolls"] += 1
        elif t.startswith("DeepSeek 選"):
            g["asked"] += 1
        elif t.startswith("DeepSeek 沒有回答"):
            g["no_answer"] += 1
        elif t.startswith("沒看過的商品：") and (name := t[7:]) not in g["unknown"]:
            g["unknown"].append(name)
    return g


def last_game(lines):
    """紀錄檔裡最後一局的那幾行。"""
    start = max((i for i, d in enumerate(lines) if d["text"].startswith("新的一局")), default=0)
    return lines[start:]


def games():
    return [json.loads(f.read_text(encoding="utf-8")) for d in (STARTER, MINE) for f in sorted(d.glob("*.json"))]


def sure(n):
    return "" if n >= SURE else f"（推測，只有 {n} 局）"


def lessons(gs, rounds=None):
    """整理成一條一條的文字。rounds 給了就先放同樣輪數的難度。"""
    out, by = [], defaultdict(list)
    for g in gs:
        by[g["rounds"]].append(g)
    for r in sorted(by, key=lambda r: (r != rounds, r)):
        same = by[r]
        out.append(f"{r} 輪的關卡：打 {len(same)} 局贏 {sum(g['won'] for g in same)} 局{sure(len(same))}")
        ends = [(p["want"], g["targets"].get(str(r))) for g in same for p in g["plays"] if p["round"] == r]
        if ends and ends[-1][1]:
            out.append(f"{r} 輪關卡的最後一輪目標 {ends[-1][1]}，實際一手打出 {'、'.join(str(w) for w, _ in ends[-3:])}")
    wins = [g for g in gs if g["won"]]
    owned = Counter(n for g in wins for n in {b["name"] for b in g["buys"]})
    if owned:
        out.append(f"贏的局買過：" + "、".join(f"{n} {c} 局" for n, c in owned.most_common(10)) + sure(len(wins)))
    hands = defaultdict(list)
    for g in gs:
        for p in g["plays"]:
            if p["round"] > g["rounds"] / 2:
                hands[p["hand"]].append(p["want"])
    if hands:
        out.append("後半局各牌型一手的平均分：" + "、".join(f"{h} {sum(v) // len(v)}（{len(v)} 手）" for h, v in sorted(hands.items(), key=lambda kv: -sum(kv[1]) / len(kv[1]))) + sure(len(gs)))
    return out


def write_notes():
    gs = games()
    diff = [(g["at"], p) for g in gs for p in g["plays"] if p["got"] is not None and p["got"] != p["want"]]
    lines = ["# 經驗筆記", "", f"從 {len(gs)} 局整理。不到 {SURE} 局的都標「推測」。這份檔案每局打完會重做，不用手動改。", ""]
    lines += [f"- {t}" for t in lessons(gs)]
    lines += ["", "## 待確認", ""] + ([f"- 分數和算的不同：{at}，{p['hand']} {p['level']} 級，算 {p['want']}、讀到 {p['got']}" for at, p in diff] or ["- 沒有分數不同的手"])
    lines += [f"- 沒看過的商品：{u}" for u in sorted({u for g in gs for u in g["unknown"]})]
    HOME.mkdir(exist_ok=True)
    (HOME / "經驗筆記.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def add(lines, won, title="", folder=None):
    folder = folder or MINE
    folder.mkdir(parents=True, exist_ok=True)
    g = record(lines, won, title)
    (folder / f"{time.strftime('%Y%m%d_%H%M%S')}.json").write_text(json.dumps(g, ensure_ascii=False, indent=1), encoding="utf-8")
    write_notes()
    return g


if __name__ == "__main__":
    write_notes()