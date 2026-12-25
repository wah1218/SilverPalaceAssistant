"""紅藤秘弈算分器：純計算，不碰遊戲、不連網。

總分 = 傳聞 x 可信度。結算順序：
1. 牌型的基礎值（含拉格等級）
2. 計分牌由左到右：牌點 -> 印記 -> 牌上附魔 -> 各知情者的單張效果；重複觸發就整套再來一次
3. 留在手上的蟄伏印記
4. 知情者由左到右：成長 -> 本身效果 -> 累積值 -> 附魔
卡片效果都在 cards.yaml；資料有疑問或不認得的卡會寫進 Score.notes，不會默默當成對的。
"""
import math
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import combinations
from pathlib import Path

import yaml

DATA = yaml.safe_load((Path(__file__).parent / "cards.yaml").read_text(encoding="utf-8"))
HANDS, INFORMANTS, MARKS, ENCHANTS = (DATA[k] for k in ("hands", "informants", "marks", "enchants"))
SUITS = {"R": "薔薇", "F": "羽毛", "S": "雪花", "M": "月牙"}
RANKS = {**{str(n): n for n in range(2, 11)}, "J": 11, "Q": 12, "K": 13, "A": 14}
RANK_NAMES = {v: k for k, v in RANKS.items()}
ALLIES = {"M": "R", "S": "F"}          # 同盟：月牙=薔薇、雪花=羽毛
MAX_PLAY = 5


@dataclass(frozen=True)
class Card:
    rank: int
    suit: str
    mark: str | None = None            # 印記
    enchant: str | None = None         # 附魔

    def __post_init__(self):
        if self.rank not in RANK_NAMES or self.suit not in SUITS:
            raise ValueError(f"不合法的牌：{self.rank} {self.suit}")
        if self.mark not in (None, *MARKS) or self.enchant not in (None, *ENCHANTS):
            raise ValueError(f"不認得的印記或附魔：{self.mark} {self.enchant}")

    @classmethod
    def parse(cls, text, mark=None, enchant=None):
        """'10M' -> 月牙 10。花色：R 薔薇、F 羽毛、S 雪花、M 月牙。"""
        if text[:-1] not in RANKS:
            raise ValueError(f"不合法的牌：{text}")
        return cls(RANKS[text[:-1]], text[-1], mark, enchant)

    @property
    def chaos(self):
        return self.mark == "混沌"      # 沒有點數也沒有花色

    @property
    def chips(self):
        return 0 if self.chaos else 11 if self.rank == 14 else min(self.rank, 10)

    def __str__(self):
        return "混沌" if self.chaos else SUITS[self.suit] + RANK_NAMES[self.rank]


@dataclass(frozen=True)
class Informant:
    name: str
    stack: float | None = None         # 目前累積值，None = 沒讀到。乘算的「目前 x1.3」填 0.3
    enchant: str | None = None
    fate: bool = False                 # 宿命：不能賣，可以和恐懼等附魔同時存在

    @classmethod
    def fresh(cls, name, enchant=None, fate=False):
        """剛買來的樣子：有的一買來就有累積值（孤行之冠 +5、籠絡 +50）。"""
        info = INFORMANTS.get(name, {})
        return cls(name, info.get("start", 0) if "stack" in info else None, enchant, fate)

    @property
    def fixed(self):
        """不能賣（宿命），或不該賣（賣掉狂熱會少一格）。"""
        return self.fate or self.enchant in ("宿命", "狂熱")

    def __post_init__(self):
        if self.enchant not in (None, *ENCHANTS):
            raise ValueError(f"不認得的附魔：{self.enchant}")


@dataclass(frozen=True)
class State:
    """算分需要的局面。次數都是「出這手之前」的剩餘次數。"""
    informants: tuple = ()             # 由左到右
    levels: dict = field(default_factory=dict)      # 牌型 -> 等級，沒寫就是 1
    plays_left: int = 4
    discards_left: int = 4
    deck_marks: dict | None = None     # 整副牌的印記 -> 張數，None = 不知道
    deck_short: int | None = None      # 現在的整副牌比開局少幾張，None = 不知道

    def __post_init__(self):
        if bad := set(self.levels) - set(HANDS):
            raise ValueError(f"不認得的牌型：{bad}")


@dataclass(frozen=True)
class Score:
    total: int
    chips: float
    mult: float
    hand: str
    scoring: tuple                     # 計分牌在出牌裡的位置
    stacks: tuple                      # 出完這手後，各知情者的累積值
    notes: tuple                       # 不確定的原因；空的才代表每個效果都有把握

    @property
    def sure(self):
        return not self.notes


def base_value(hand, level=1):
    if level < 1:
        raise ValueError(f"等級不合理：{level}")
    chips, mult, up_chips, up_mult = HANDS[hand]
    return chips + up_chips * (level - 1), mult + up_mult * (level - 1)


def _rules(informants):
    out = {}
    for i in informants:
        for k, v in INFORMANTS.get(i.name, {}).get("rule", {}).items():
            out[k] = v if v is True else out.get(k, 0) + v     # 數字類的（手牌上限、次數）要相加
    return out


def _same_suit(card, suit, rules):
    if card.chaos:
        return False
    if card.mark == "形變":
        return True
    if rules.get("allied"):
        return ALLIES.get(card.suit, card.suit) == ALLIES.get(suit, suit)
    return card.suit == suit


def _run(ranks, need, gap):
    """最長的連續點數（相鄰差距不超過 gap），不夠 need 個就回空集合。"""
    best, run = [], []
    for r in sorted(ranks):
        run = run + [r] if run and r - run[-1] <= gap else [r]
        if len(run) >= len(best):
            best = run
    return set(best) if len(best) >= need else set()


def classify(cards, rules=None):
    """回傳 (牌型, 計分牌位置, 包含的牌型, 備註)。"""
    rules, notes = rules or {}, []
    need, gap = (4 if rules.get("four_cards") else 5), (2 if rules.get("leap") else 1)
    real = [i for i, c in enumerate(cards) if not c.chaos]
    counts = Counter(cards[i].rank for i in real)
    groups = sorted(counts, key=lambda r: (counts[r], r), reverse=True)
    sizes = [counts[r] for r in groups] + [0, 0]

    suited = [[i for i in real if _same_suit(cards[i], s, rules)] for s in SUITS]
    flush = max(suited, key=lambda m: (len(m), sum(cards[i].chips for i in m)))
    flush = flush if len(flush) >= need else []
    if flush and any(len(m) == len(flush) and m != flush for m in suited):
        notes.append("形變牌可以湊成不只一種同族，遊戲選哪一種還沒核對")
    run = _run(counts, need, gap)
    if 14 in counts and len(_run({1 if r == 14 else r for r in counts}, need, gap)) > len(run):
        notes.append("A 能不能接在 2 前面當連環還沒核對，先不算")
    straight = [next(i for i in real if cards[i].rank == r) for r in sorted(run)]
    if straight and any(counts[r] > 1 for r in run):
        notes.append("4 張連環加上同點數的牌，哪幾張計分還沒核對")

    has = {name for name, ok in (("成對", sizes[0] >= 2), ("雙發", sizes[1] >= 2), ("三方", sizes[0] >= 3),
                                 ("連環", straight), ("同族", flush)) if ok}

    def pick(*want):                   # 依序取各組點數的前幾張
        return [i for r, n in zip(groups, want) for i in [k for k in real if cards[k].rank == r][:n]]

    if straight and flush:
        hand, scoring = "族中秘聞", straight + flush
        if not _run({cards[i].rank for i in flush}, need, gap):
            notes.append("同族和連環由不同的牌組成，算不算族中秘聞還沒核對")
    elif sizes[0] >= 4:
        hand, scoring = "四家族", pick(4)
        if sizes[0] >= 5:
            notes.append("5 張同點數的牌型還沒核對，先當四家族")
    elif sizes[0] >= 3 and sizes[1] >= 2:
        hand, scoring = "三二互證", pick(3, 2)
    elif flush:
        hand, scoring = "同族", flush
    elif straight:
        hand, scoring = "連環", straight
    elif sizes[0] >= 3:
        hand, scoring = "三方", pick(3)
    elif sizes[1] >= 2:
        hand, scoring = "雙發", pick(2, 2)
    elif sizes[0] >= 2:
        hand, scoring = "成對", pick(2)
    else:
        hand, scoring = "散證", pick(1)
        if not real:
            notes.append("整手都是混沌印記的牌型還沒核對")
    has.add(hand)
    if rules.get("all_score"):
        scoring = range(len(cards))
    return hand, tuple(sorted({*scoring, *(i for i, c in enumerate(cards) if c.chaos)})), has, notes


def _card_ok(cond, card, rules):
    for key, want in cond.items():
        if key == "suit":
            ok = _same_suit(card, want, rules)
        elif key == "plain":
            ok = not card.mark and not card.enchant
        elif key == "face":
            ok = bool(rules.get("all_face")) or (not card.chaos and 11 <= card.rank <= 13)
        elif card.chaos:
            ok = False
        elif key == "odd":
            ok = card.rank in (3, 5, 7, 9, 14)
        elif key == "even":
            ok = card.rank in (2, 4, 6, 8, 10)
        elif key == "ranks":
            ok = card.rank in want
        else:
            raise KeyError(f"cards.yaml 有不認得的單張條件：{key}")
        if not ok:
            return False
    return True


def _hand_ok(cond, ctx):
    for key, want in cond.items():
        if key == "has":
            ok = want in ctx["has"]
        elif key in ("scoring", "unscored"):
            ok = ctx[key] == want
        elif key == "distinct":
            ok = ctx["distinct"]
        elif key == "discards_min":
            ok = ctx["discards"] >= want
        elif key == "last_play":
            ok = ctx["last_play"]
        elif key == "same_suit":
            ok = ctx["same_suit"] >= want
        else:
            raise KeyError(f"cards.yaml 有不認得的整手條件：{key}")
        if not ok:
            return False
    return True


class _Tally:
    def __init__(self, chips, mult):
        self.chips, self.mult = chips, mult

    def apply(self, do, value):
        if do == "chips":
            self.chips += value
        elif do == "mult":
            self.mult += value
        elif do == "xmult":
            self.mult *= value
        else:
            raise KeyError(f"cards.yaml 有不認得的效果：{do}")

    def effect(self, e):
        if e and "do" in e:
            self.apply(e["do"], e["value"])


def grown(info, stack):
    """累積值換成效果 [(做什麼, 數值)]。reroll（好事之徒）記的是換過幾次商品：每次 +20 傳聞、×0.1 可信度。"""
    if info["stack"] == "reroll":
        return [("chips", 20 * stack), ("xmult", 1 + 0.1 * stack)]
    return [(info["stack"], 1 + stack if info["stack"] == "xmult" else stack)]


def score(played, state=State(), held=(), hits20=()):
    """算一手牌。played 由左到右；held 是留在手上的牌，有蟄伏印記時一定要傳，不然會少算。
    hits20：契機印記這次有觸發 +20 可信度的牌（played 的位置）；只有模擬器知道，實機看不到，不傳就不計。"""
    played = tuple(played)
    if not 1 <= len(played) <= MAX_PLAY:
        raise ValueError(f"一次要出 1 到 {MAX_PLAY} 張")
    rules = _rules(state.informants)
    hand, scoring, has, notes = classify(played, rules)
    notes, level = list(notes), state.levels.get(hand, 1)
    tally = _Tally(*base_value(hand, level))
    cards = [played[i] for i in scoring]
    ranks = [c.rank for c in cards if not c.chaos]
    seen = Counter(c.mark for c in (*played, *held) if c.mark)
    known = state.deck_marks or {}
    marks = {m: max(known.get(m, 0), seen[m]) for m in {*known, *seen}}     # 至少有眼前看到的這些
    marks_sure = state.deck_marks is not None and all(known.get(m, 0) >= n for m, n in seen.items())
    ctx = {
        "has": has, "scoring": len(cards), "unscored": len(played) - len(cards),
        "distinct": len(cards) >= 2 and len(ranks) == len(cards) == len(set(ranks)),
        "discards": max(0, state.discards_left), "last_play": state.plays_left == 1,
        "same_suit": max(sum(_same_suit(c, s, rules) for c in played) for s in SUITS),
        "informants": len(state.informants), "hand_level": level,
        "plain_scored": sum(not c.mark and not c.enchant for c in cards),
        "level_total": sum(state.levels.get(h, 1) for h in HANDS),      # 沒升過的也算 1 級
        "deck_short": state.deck_short or 0,
        "deck_chaos": marks.get("混沌", 0), "deck_mark_kinds": sum(n > 0 for n in marks.values()),
        "deck_mark_pairs": sum(marks.values()) // 2, "marked_played": sum(bool(c.mark) for c in played),
    }

    owned = []
    for inf in state.informants:
        info = INFORMANTS.get(inf.name)
        if info is None:
            notes.append(f"不認得的知情者「{inf.name}」，效果沒有計入")
        elif "doubt" in info:
            notes.append(f"{inf.name}：{info['doubt']}")
        if info and "stack" in info and inf.stack is None:
            notes.append(f"{inf.name}：沒讀到目前累積值，先當 0")
        owned.append((inf, info or {}))

    # 計分牌
    for at, card in zip(scoring, cards):
        mark = {} if rules.get("devour") and not card.chaos else MARKS.get(card.mark, {})
        if "doubt" in mark:
            notes.append(f"{card.mark}印記：{mark['doubt']}")
        if card.mark and card.enchant and "xmult" in (mark.get("do"), ENCHANTS[card.enchant].get("do")):
            notes.append("同一張牌的印記和附魔誰先算還沒核對")
        hits = [e for _, info in owned for e in info.get("card", ()) if _card_ok(e.get("if", {}), card, rules)]
        for _ in range(1 + sum(e["value"] for e in hits if e["do"] == "retrigger")):
            tally.chips += card.chips
            tally.effect(mark)
            if at in hits20:
                tally.apply("mult", 20)
            tally.effect(ENCHANTS.get(card.enchant))
            for e in hits:
                if e["do"] != "retrigger":
                    tally.effect(e)

    # 留在手上的牌
    for card in held:
        if card.mark == "蟄伏":
            tally.mult *= 1.5

    # 知情者
    stacks = []
    for inf, info in owned:
        stack, grow = info.get("start", 0) if inf.stack is None else inf.stack, info.get("grow")
        if grow and _hand_ok(grow.get("if", {}), ctx):
            more = grow["value"] * (ctx[grow["per"]] if "per" in grow else 1)
            stack = round(stack + more, 6)
            if more and not info.get("grow_ok"):
                notes.append(f"{inf.name}：當手的成長算不算進這一手還沒核對，先算進去")
        for e in info.get("hand", ()):
            cond = e.get("if", {})
            if cond.get("has") == "雙發" and hand == "四家族":
                notes.append(f"{inf.name}：四家族算不算包含雙發還沒核對，先不算")
            if "distinct" in cond and any(c.chaos for c in cards):
                notes.append(f"{inf.name}：混沌印記的牌算不算點數不同還沒核對，先不算")
            if e.get("per", "").startswith("deck_") and not marks_sure:
                notes.append(f"{inf.name}：不知道牌組裡全部的印記，只算看得到的")
            if e.get("per") == "deck_short" and state.deck_short is None:
                notes.append(f"{inf.name}：不知道牌組少了幾張，先當沒有少")
            if _hand_ok(cond, ctx):
                value = e["value"] * (ctx[e["per"]] if "per" in e else 1)
                tally.apply(e["do"], 1 + value if e["do"] == "xmult" and "per" in e else value)
        if "stack" in info:
            for do, value in grown(info, stack):
                tally.apply(do, value)
        tally.effect(ENCHANTS.get(inf.enchant))
        stacks.append(stack)

    raw = tally.chips * tally.mult
    return Score(math.floor(raw + 1e-6), tally.chips, tally.mult, hand, scoring, tuple(stacks),
                 tuple(dict.fromkeys(notes)))


def lucky_score(played, state, held=()):
    """有「幸運之冠」時，剛好升級的話會是幾分；沒有就 None。"""
    if not _rules(state.informants).get("lucky"):
        return None
    hand = score(played, state, held).hand
    return score(played, replace(state, levels={**state.levels, hand: state.levels.get(hand, 1) + 1}), held)


@lru_cache(maxsize=None)
def _picks(n, most):
    return tuple(c for k in range(1, min(n, most) + 1) for c in combinations(range(n), k))


def all_plays(hand, state=State(), most=MAX_PLAY):
    """每一種選牌組合 [(手牌位置, Score)]，分數高的在前；同分時張數少的在前。
    出牌順序固定照手牌由左到右；遊戲裡能不能自己排順序還沒核對。"""
    hand = tuple(hand)
    out = []
    for pick in _picks(len(hand), most):
        chosen = set(pick)
        out.append((pick, score([hand[i] for i in pick], state, [c for i, c in enumerate(hand) if i not in chosen])))
    return sorted(out, key=lambda p: (-p[1].total, len(p[0]), p[0]))
