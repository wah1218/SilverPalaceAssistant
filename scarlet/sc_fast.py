"""一次算很多手牌的分數（numpy），給抽樣模擬用。只算 5 張的出法，印記只處理混沌；結果要和 sc_score 一致（有測試比對）。"""
from itertools import combinations

import numpy as np

from sc_score import HANDS, INFORMANTS, MARKS, State, base_value, grown  # noqa: F401

SUIT_NO = {"R": 0, "F": 1, "S": 2, "M": 3}
ALLIED = np.array([0, 1, 1, 0, 4], np.int8)            # 4 = 混沌，沒有花色；混沌的點數記成 0
ORDER = list(HANDS)                                   # 大到小
CHIPS = np.array([50, 0, 2, 3, 4, 5, 6, 7, 8, 9, 10, 10, 10, 10, 11], np.float32)
MARK_NO = {"獻身": 1, "蟄伏": 2}                         # 快速算分認得的印記（混沌另外用點數 0 表示）
KNOWN_RULES = {"all_score", "all_face", "leap", "allied", "discards", "hand_size", "plays", "informant_slots", "lucky", "chaos_each_round"}


def supported(informants):
    return all(set(INFORMANTS[i.name].get("rule", {})) <= KNOWN_RULES for i in informants if i.name in INFORMANTS)


def encode(cards):
    return (np.array([0 if c.chaos else c.rank for c in cards], np.int8),
            np.array([4 if c.chaos else SUIT_NO[c.suit] for c in cards], np.int8))


def encode_marks(cards):
    return np.array([MARK_NO.get(c.mark, 0) for c in cards], np.int8)


class Hands:
    """一批 5 張牌（r、s 形狀 [..., 5]）只和牌面有關的東西。同一批牌換知情者重算時不用再算一次。"""

    def __init__(self, r, s, leap=False, allied=False):
        self.r, self.allied, self.memo = r, allied, {}
        self.s = s = ALLIED[s] if allied else s
        self.chaos = chaos = r == 0
        self.whole = whole = ~chaos.any(-1)               # 沒有混沌牌才湊得成要 5 張的牌型
        self.cnt = cnt = (r[..., :, None] == r[..., None, :]).sum(-1, dtype=np.int8) * ~chaos
        top, twos = cnt.max(-1), (cnt == 2).sum(-1)       # twos：2 是一對、4 是兩對
        flush = (s == s[..., :1]).all(-1) & whole
        gap = np.diff(np.sort(r, axis=-1), axis=-1)
        run = ((gap >= 1) & (gap <= (2 if leap else 1))).all(-1) & whole
        full = (top == 3) & (twos == 2)
        self.kind = kind = np.select([run & flush, top >= 4, full, flush, run, top == 3, twos == 4, twos == 2], range(8), 8)
        high = np.arange(5) == r.argmax(-1)[..., None]
        first4 = np.cumsum(cnt >= 4, -1) <= 4
        scoring = ((kind == 0) | (kind == 2) | (kind == 3) | (kind == 4))[..., None] | \
            ((kind == 1)[..., None] & (cnt >= 4) & first4) | ((kind == 5)[..., None] & (cnt == 3)) | \
            (((kind == 6) | (kind == 7))[..., None] & (cnt == 2)) | ((kind == 8)[..., None] & high)
        self.scoring = scoring | chaos
        self.values = [CHIPS[r[..., c]] for c in range(5)]
        self.has = {"成對": top >= 2, "雙發": (twos == 4) | full, "三方": top >= 3, "連環": run, "同族": flush}

    def keep(self, key, make):
        got = self.memo.get(key)
        if got is None:
            got = self.memo[key] = make()
        return got


def play5(r, s, state, ready=None, marks=None):
    """r、s 形狀 [..., 5]。回傳每一手的分數。ready：這批牌先算好的 {(leap, allied): Hands}，會自己補。
    marks：(這 5 張各是什麼印記, 留在手上的蟄伏牌總共乘多少)；沒有印記就 None，算法和以前完全一樣。"""
    rules = {k: v for i in state.informants for k, v in INFORMANTS.get(i.name, {}).get("rule", {}).items()}
    key = bool(rules.get("leap")), bool(rules.get("allied"))
    f = ready.get(key) if ready is not None else None
    if f is None:
        f = Hands(r, s, *key)
        if ready is not None:
            ready[key] = f
    s, chaos, whole, cnt, kind, has = f.s, f.chaos, f.whole, f.cnt, f.kind, f.has
    every, faces = bool(rules.get("all_score")), bool(rules.get("all_face"))
    scoring = np.ones_like(f.scoring) if every else f.scoring
    levels = [state.levels.get(h, 1) for h in ORDER]
    base = np.array([base_value(h, lv) for h, lv in zip(ORDER, levels)], np.float32)
    effects = [e for i in state.informants for e in INFORMANTS.get(i.name, {}).get("card", ())]

    def fits(cond, c):
        return f.keep(("fits", c, faces, repr(cond)), lambda: _fits(cond, c))

    def _fits(cond, c):
        ok = np.ones(r.shape[:-1], bool)
        rc = r[..., c]
        for k, v in cond.items():
            if k == "suit":
                ok &= s[..., c] == (ALLIED[SUIT_NO[v]] if rules.get("allied") else SUIT_NO[v])
            elif k == "face":
                ok &= True if rules.get("all_face") else (rc >= 11) & (rc <= 13)
            elif k == "odd":
                ok &= np.isin(rc, (3, 5, 7, 9, 14))
            elif k == "even":
                ok &= np.isin(rc, (2, 4, 6, 8, 10))
            elif k == "ranks":
                ok &= np.isin(rc, v)
            elif k == "plain":
                ok &= rc != 0
            else:
                raise KeyError(k)
        return ok

    def cards():
        """逐張計分牌加總：只看牌型等級和「每張牌」的效果，換掉不相干的知情者時不用重算。"""
        chips, mult = base[kind, 0].copy(), base[kind, 1].copy()
        for c in range(5):
            on, value = scoring[..., c], f.values[c]
            hits = [(e, fits(e.get("if", {}), c)) for e in effects]
            again = [h * e["value"] for e, h in hits if e["do"] == "retrigger"]
            times = 1 + sum(again, np.zeros(on.shape, int)) if again else None
            for k in range(int(times.max()) if again else 1):
                now = on & (times > k) if again else on
                chips += np.where(now, value, 0)
                if marks:
                    mult *= np.where(now & (marks[0][..., c] == 1), 2, 1)
                for e, h in hits:
                    if e["do"] == "chips":
                        chips += np.where(now & h, e["value"], 0)
                    elif e["do"] == "mult":
                        mult += np.where(now & h, e["value"], 0)
                    elif e["do"] == "xmult":
                        mult *= np.where(now & h, e["value"], 1)
        return chips, mult

    if marks:                                                 # 印記跟著牌組變，不存
        chips, mult = cards()
        mult = mult * marks[1]
    else:
        chips, mult = f.keep(("cards", every, faces, tuple(levels), repr(effects)), cards)      # 下面只會換成新的陣列，不會改到存著的

    n = f.keep(("n", every), lambda: scoring.sum(-1))
    known = state.deck_marks or {}
    ctx = {"unscored": 5 - n, "informants": len(state.informants), 
           "level_total": sum(levels), "discards": max(0, state.discards_left), "deck_short": state.deck_short or 0, "deck_chaos": known.get("混沌", 0),
           "deck_mark_kinds": sum(v > 0 for v in known.values()), "deck_mark_pairs": sum(known.values()) // 2, "marked_played": 0}

    def per(k):
        if k == "hand_level":
            return np.array(levels)[kind]
        if k == "plain_scored" and marks:
            return (scoring & ~chaos & (marks[0] == 0)).sum(-1)
        if k == "marked_played" and marks:
            return ((marks[0] > 0) | chaos).sum(-1)
        if k == "plain_scored":
            return f.keep(("plain", every), lambda: (scoring & ~chaos).sum(-1))
        return ctx[k]

    def holds(cond):
        if not cond:
            return True
        if "discards_min" in cond or "last_play" in cond:       # 會隨剩幾次變，不存
            return _holds(cond)
        return f.keep(("holds", every, repr(cond)), lambda: _holds(cond))

    def _holds(cond):
        ok = np.ones(n.shape, bool)
        for k, v in cond.items():
            if k == "has":
                ok &= has[v]
            elif k == "scoring":
                ok &= n == v
            elif k == "unscored":
                ok &= 5 - n == v
            elif k == "distinct":
                ok &= np.isin(kind, (0, 3, 4)) & (cnt.max(-1) == 1) & whole if not rules.get("all_score") else (cnt.max(-1) == 1) & whole
            elif k == "discards_min":
                ok &= state.discards_left >= v
            elif k == "last_play":
                ok &= state.plays_left == 1
            elif k == "same_suit":
                ok &= f.keep("same_suit", lambda: ((s[..., :, None] == s[..., None, :]) & ~chaos[..., None]).sum(-1).max(-1)) >= v
            else:
                raise KeyError(k)
        return ok

    def apply(do, value, ok):
        nonlocal chips, mult
        if do == "chips":
            chips = chips + np.where(ok, value, 0)
        elif do == "mult":
            mult = mult + np.where(ok, value, 0)
        else:
            mult = mult * np.where(ok, value, 1)

    for i in state.informants:
        info = INFORMANTS.get(i.name, {})
        stack = np.full(n.shape if "grow" in info else (), info.get("start", 0) if i.stack is None else i.stack, np.float32)
        if g := info.get("grow"):
            stack = stack + np.where(holds(g.get("if", {})), g["value"] * (per(g["per"]) if "per" in g else 1), 0)
        for e in info.get("hand", ()):
            value = e["value"] * (per(e["per"]) if "per" in e else 1)
            apply(e["do"], 1 + value if e["do"] == "xmult" and "per" in e else value, holds(e.get("if", {})))
        if "stack" in info:
            for do, value in grown(info, stack):
                apply(do, value, True)
        if i.enchant in ("恐懼", "狡猾", "愉悅"):
            apply(*{"恐懼": ("chips", 50), "狡猾": ("mult", 10), "愉悅": ("xmult", 1.5)}[i.enchant], True)
    return np.floor(chips.astype(float) * mult + 1e-3)


def best(r, s, state, ready=None, m=None):
    """r、s 形狀 [N, 手牌數]：每一手最好的 5 張出法幾分。ready：同一批手牌會重複算時，給一個空的 dict 存共用的部分。
    m：每張牌的印記（MARK_NO），形狀和 r 一樣；沒有就 None。"""
    m = m if m is not None and m.any() else None
    pick = np.array(list(combinations(range(r.shape[1]), 5)))
    out = []
    for a in range(0, len(r), 4000):
        part = None if ready is None else ready.setdefault(a, {})
        if part and "cards" in part:
            cards = part["cards"]
        else:
            cards = r[a:a + 4000][:, pick], s[a:a + 4000][:, pick]
            if part is not None:
                part["cards"] = cards
        marks = None
        if m is not None:
            five, held = m[a:a + 4000][:, pick], (m[a:a + 4000] == 2).sum(1)[:, None]
            marks = five, 1.5 ** (held - (five == 2).sum(-1))
        out.append(play5(*cards, state, part, marks).max(1))
    return np.concatenate(out)
