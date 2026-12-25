"""選難度頁：讀這一關的難度、總回合數、房間效果，存到 run/stage.json，給整局記憶和 DeepSeek 用。"""
import json
import re

import cv2

import sc_rivals
from sc_eyes import HERE
from sc_ocr import number

ROMAN = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII")
STAGE = HERE / "run" / "stage.json"
PANEL = (1450, 140, 1885, 630)                       # 右邊的關卡說明


def parse(lines):
    """lines：[(x, y, w, h, 文字)]，座標從 PANEL 左上算起。"""
    rows = {}
    for x, y, w, h, t in sorted(lines, key=lambda l: (l[1] + l[3] / 2, l[0])):
        key = next((k for k in rows if abs(k - (y + h / 2)) < 13), y + h / 2)
        rows.setdefault(key, []).append((x, t))
    text = ["".join(t for _, t in sorted(r)) for r in rows.values()]
    rounds = next((number(t.split("數")[-1]) for t in text if "合數" in t), None)
    at = next((i for i, t in enumerate(text) if "間效果" in t), len(text))
    return {"title": next((re.sub(".?藤.*", "", t) for t in text if "難度" in t), ""), "rounds": rounds,
            "endless": any("盡頭" in t or "難度" in t and "藤" in t for t in text[:3]),
            "effects": [t.lstrip("・·•.- ") + ("（數字沒讀到）" if t.rstrip().endswith("線索") else "") for t in text[at + 1:] if len(t) > 3]}


def save(ocr, img, folder, rival=None, tier=None):
    """rival、tier：用範本認出來的對手和難度，比文字辨識讀羅馬數字可靠。"""
    x0, y0, x1, y1 = PANEL
    d = parse(ocr.lines(img[y0:y1, x0:x1], 2.0))
    if rival and tier:
        d |= {"rival": rival, "tier": tier, "title": f"{rival} 難度{ROMAN[tier - 1]}", "endless": d["endless"] or rival != "紅薔薇" or tier not in sc_rivals.STAGES["no_endless"]}
    STAGE.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    cv2.imencode(".png", img[y0:y1, x0:x1])[1].tofile(str(folder / "stage.png"))
    return d


def load():
    try:
        return json.loads(STAGE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}