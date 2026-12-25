"""各對手的規則（rivals.yaml），給模擬、商店和出牌判斷用。"""
from pathlib import Path

import yaml

from sc_score import RANK_NAMES, SUITS, Card

DATA = yaml.safe_load((Path(__file__).parent / "rivals.yaml").read_text(encoding="utf-8"))
STAGES = yaml.safe_load((Path(__file__).parent / "stages.yaml").read_text(encoding="utf-8"))
WIN = STAGES["clues"]
FIRST = "紅薔薇"


def get(name=FIRST):
    return DATA[name]


def income(name, clues, plays_left, discards_left, less=True):
    """過關得到幾則線索（不含知情者給的）。less：關卡寫著「線索-1」；沒寫的關卡還沒核對過。"""
    who = DATA[name]
    return (WIN["win_less"] if less else WIN["win"]) + who["spare_play"] * plays_left + who["spare_discard"] * discards_left + (min(5, clues // 5) if who["interest"] else 0)


def clue_rule(name, less=True):
    """給 DeepSeek 看的線索規則。"""
    who = DATA[name]
    return (f"過關固定 {WIN['win_less']} 則" if less else f"過關固定約 {WIN['win']} 則（還沒核對過）") + f"，每剩 1 次出牌多 {who['spare_play']} 則" \
        + (f"，每剩 1 次棄牌多 {who['spare_discard']} 則" if who["spare_discard"] else "") \
        + ("；另外過關時手上每有 5 則多給 1 則，最多給 5 則（存到 25 就不用再存）" if who["interest"] else "；沒有利息，存著線索不會變多")


def deck_rule(name):
    """給 DeepSeek 看的牌組說明。"""
    return {"standard": "標準 52 張（四種花色各 2~A）", "no_face": "40 張（四種花色各 2~10 和 A，沒有 J、Q、K）",
            "moon_feather": "52 張（只有月牙和羽毛，每種花色的 2~A 各兩張）"}[DATA[name]["deck"]]


def deck(name=FIRST):
    """開局的整副牌。"""
    kind = DATA[name]["deck"]
    full = tuple(Card(r, s) for s in SUITS for r in RANK_NAMES)
    if kind == "no_face":
        return tuple(c for c in full if not 11 <= c.rank <= 13)
    if kind == "moon_feather":
        return tuple(c for c in full if c.suit in "MF") * 2
    return full


def after(name):
    """打完這位之後換誰；沒有下一位，或下一位的規則還沒在遊戲裡核對過，就回 None。"""
    order = sorted(DATA, key=lambda n: DATA[n]["order"])
    rest = order[order.index(name) + 1:]
    return rest[0] if rest and DATA[rest[0]]["checked"] else None
