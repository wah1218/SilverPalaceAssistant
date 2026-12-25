"""決定怎麼出牌、棄哪幾張、商店買什麼。只計算，不碰遊戲、不連網。"""
import copy
from collections import Counter
from dataclasses import dataclass, replace
from itertools import combinations, permutations

import numpy as np

import sc_fast
import sc_tuning
from sc_fast import MARK_NO, SUIT_NO, best, encode, encode_marks, supported
from sc_score import DATA, INFORMANTS, RANK_NAMES, SUITS, Card, Informant, State, all_plays

DECK = tuple(Card(r, s) for s in SUITS for r in RANK_NAMES)
EVENTS = {"seal": 0.17, "discard_face": 0.26, "reroll": 0.89}      # 每回合大約發生幾次（2026-12-23 十局實機）；沒列的當 0
SAVE = 0.03                      # 少用一次出牌（過關時換 1 則線索）值多少過關率
TUNE = {                         # 可以調的打法數值；sc_tune.py 只改這些，不改程式
    "gain_min": 0.05,            # 提升不到這麼多就不買
    "interest": 1.5,             # 少拿一則利息當成多花幾則線索
    "keep_early": 15,            # 換一批之後至少留多少線索：第 1 輪後
    "keep_mid": 10,              # 知情者沒滿時
    "keep_full": 25,             # 知情者滿了時
    "swap_min": 0.15,            # 換掉一位知情者至少要提升多少
    "grow_ahead": 4,             # 會成長的知情者，試算時當作已經成長幾次
    "danger": 0.0,               # 保命：目前能打的分不到下一輪目標的幾倍時，不管利息、有用就買；0 是不用
    "spend": 0,                  # 最後幾間店（不含最後一間）也不管利息；最後一間一定不管
    "loose_min": 0.05,           # 保命或後段時，提升不到這麼多就不買
    "max_reroll": 4,             # 一間店最多換幾批
}
DEFAULT = dict(TUNE)
TUNE.update(sc_tuning.load())


def reload():
    """打法設定換過之後重新讀。"""
    TUNE.update({**DEFAULT, **sc_tuning.load()})


@dataclass(frozen=True)
class Move:
    kind: str                    # play / discard
    cards: tuple                 # 手牌位置
    score: object = None         # 出牌時的 Score
    chance: float = 1.0          # 估計過關率
    why: str = ""


def unseen(seen, deck=DECK):
    """整副牌扣掉這一輪看過的牌。牌組被改過而多出來的牌不會出錯，只是不扣。"""
    left = list(deck)
    for c in seen:
        if c in left:
            left.remove(c)
    return left


def _later(fresh, hands, discards, rng):
    """之後 hands 手總共能打幾分的抽樣（由小到大）。fresh 是隨機一手的分數；剩下的棄牌由這幾手平分，每次大約多三成。"""
    if hands <= 0:
        return np.zeros(1)
    return np.sort(rng.choice(fresh, (600, hands)).sum(1) * (1 + 0.3 * min(discards / hands, 3)))


def _value(top, need, plays, later):
    """這手能打 top 分、還要 need 分、剩 plays 次出牌時的價值：大約是過關率。later 是之後各手的總分抽樣。
    最後一項很小，只在過關率一樣時分高下（以前封頂在 0.9，目標高時每種棄法都同分，就只丟第一張）。"""
    top, rest = np.asarray(top, float), float(later.mean())
    odds = 1 - np.searchsorted(later, need - top, "left") / len(later) if plays > 1 else 0.0
    return np.where(top >= need, 1 + SAVE * (plays - 1), 0.97 * odds + 0.02 * (top + rest) / (top + rest + max(need, 1)))


def _draws(keep, pool, count, samples, rng, marked=False):
    """抽 samples 手牌，回傳 (點數, 花色)；marked 時多回傳印記。"""
    r0, s0 = encode(keep) if keep else (np.zeros(0, np.int8), np.zeros(0, np.int8))
    pr, ps = encode(pool)
    pick = np.argsort(rng.random((samples, len(pool))), axis=1)[:, :count]
    out = np.hstack([np.tile(r0, (samples, 1)), pr[pick]]), np.hstack([np.tile(s0, (samples, 1)), ps[pick]])
    return (*out, np.hstack([np.tile(encode_marks(keep), (samples, 1)), encode_marks(pool)[pick]])) if marked else out


def _best(drawn, state, *ready):
    """有獻身、蟄伏印記時固定用 sc_fast 的算法；沒有就照原本的叫法，訓練換成自己的 best 也不受影響。"""
    r, s, m = (*drawn, None)[:3]
    return best(r, s, state, *ready) if m is None else sc_fast.best(r, s, state, *(ready or (None,)), m)


def decide(hand, state, need, seen, rng=None, deck=DECK, light=False):
    """hand 手牌；need 還差幾分；seen 這一輪看過的全部牌（含手牌）。light：抽樣少一點，模擬整局時用。"""
    many, rough_n, fine_n = (100, 16, 120) if light else (300, 40, 500)
    rng = rng or np.random.default_rng()
    plays = all_plays(hand, state)
    enough = [p for p in plays if p[1].total >= need]
    if enough:                   # 一手就過：優先選算得準的、對成長有利的、留多一點餘裕的
        sure = [p for p in enough if p[1].sure or p[1].total >= need * 1.5] or enough
        pick, s = max(sure, key=lambda p: (sum(p[1].stacks), -sum(hand[p[0][i]].mark == "獻身" for i in p[1].scoring), p[1].sure, p[1].total))      # 夠了就別冒險打獻身牌
        return Move("play", pick, s, 1.0, "一手就能過關")
    pool = unseen(seen, deck)
    n = len(hand)
    if len(pool) < 5 or not supported(state.informants):
        return Move("play", *plays[0], 0.0, "牌堆太少或有無法模擬的知情者，出最高分")
    marked = any(c.mark in MARK_NO for c in (*hand, *pool))
    fresh = _best(_draws((), pool, min(n, len(pool)), many, rng, marked), state)

    # 直接出最好的幾種，看剩下的牌接下來能打幾分
    options = []
    if state.plays_left > 1:
        after, later = replace(state, plays_left=state.plays_left - 1), _later(fresh, state.plays_left - 2, state.discards_left, rng)
        for pick, s in plays[:6]:
            keep = [c for i, c in enumerate(hand) if i not in pick]
            nxt = _best(_draws(keep, pool, min(len(pick), len(pool)), many, rng, marked), after)
            options.append((float(_value(nxt, need - s.total, state.plays_left - 1, later).mean()), Move("play", pick, s, why="先拿分")))
    else:
        options.append((0.0, Move("play", *plays[0], why="最後一次出牌")))

    if state.discards_left > 0:
        after, later = replace(state, discards_left=state.discards_left - 1), _later(fresh, state.plays_left - 1, state.discards_left - 1, rng)
        subs = [d for k in range(1, min(5, len(pool)) + 1) for d in combinations(range(n), k)]

        def rate(cands, samples):
            sets = zip(*(_draws([c for i, c in enumerate(hand) if i not in d], pool, len(d), samples, rng, marked) for d in cands))
            return _best([np.vstack(x) for x in sets], after).reshape(len(cands), samples)

        rough = _value(rate(subs, rough_n), need, state.plays_left, later).mean(1)
        short = [subs[i] for i in np.argsort(-rough)[:12]]
        fine = rate(short, fine_n)
        for d, row in zip(short, fine):
            v = _value(row, need, state.plays_left, later).mean()
            options.append((float(v), Move("discard", d, None, float((row >= need).mean()), "棄牌再抽")))
    value, move = max(options, key=lambda o: o[0])
    return replace(move, chance=move.chance if move.kind == "discard" else round(min(1.0, value), 3))


# ---- 商店 ----
class Outlook:
    """先模擬好三種打法（拚同族、拚同點、拚連環）用完棄牌後的手牌，再用同一批牌比較每一種買法。"""

    def __init__(self, hand_size=8, discards=4, samples=400, seed=7, deck=DECK, plays=4):
        self.plays = plays
        self.base, self.seed, self.samples, self.deck = (hand_size, discards), seed, samples, deck
        self.hands = self.build(hand_size, discards)
        self.cache = {self.base: self.hands}
        self.ready, self.memo = {}, {}                     # 同一批手牌共用的部分、算過的局面
        self.marks = _marks_of(deck)

    def marked(self, marks):
        """同一批手牌，換成這些印記 ((點數, 花色, 印記), …) 來估。不重抽，所以比較的只有印記的差別。"""
        if marks == self.marks:
            return self
        out = copy.copy(self)
        out.marks, out.memo = marks, {}
        return out

    def build(self, hand_size, discards):
        rng, samples, deck, out = np.random.default_rng(self.seed), self.samples, self.deck, {}
        for way in ("同族", "同點", "連環"):
            rows = []
            for _ in range(samples):
                pile = [deck[i] for i in rng.permutation(len(deck))]
                hand, pile = pile[:hand_size], pile[hand_size:]
                for _ in range(max(1, discards - 1)):
                    keep = _chase(hand, way)
                    drop = [c for c in hand if c not in keep][:5]
                    if not drop:
                        break
                    hand = [c for c in hand if c not in drop] + pile[:len(drop)]
                    pile = pile[len(drop):]
                    if len(hand) < hand_size:             # 同樣的牌有兩張時會一起丟掉，補滿
                        hand, pile = hand + pile[:hand_size - len(hand)], pile[hand_size - len(hand):]
                rows.append(hand)
            r, s = zip(*(encode(h) for h in rows))
            out[way] = np.array(r), np.array(s)
        return out

    def hands_for(self, state):
        """知情者改了手牌上限或棄牌次數時，換一批對應的手牌來估。"""
        rules = [INFORMANTS.get(i.name, {}).get("rule", {}) for i in state.informants]
        key = tuple(max(low, b + sum(r.get(k, 0) for r in rules)) for low, b, k in zip((5, 0), self.base, ("hand_size", "discards")))
        if key not in self.cache:
            self.cache[key] = self.build(*key)
        return self.cache[key], max(1, self.plays + sum(r.get("plays", 0) for r in rules))

    def where(self, r, s):
        """這批手牌裡哪些位置有印記；都沒有就 None。("at", 第幾張, 印記) 是不管什麼牌、直接指定位置。"""
        if not self.marks:
            return None
        m = np.zeros(r.shape, np.int8)
        for mark in self.marks:
            if mark[0] == "at":
                m[:, mark[1]] = mark[2]
            else:
                m[(r == mark[0]) & (s == mark[1])] = mark[2]
        return m

    def power(self, state):
        """最適合的打法，和用它時大約幾分（幾何平均，不讓少數爆高的手牌影響太多）。幸運之冠照機率算平均。"""
        now, way = self._power(state)
        chance = min(1, sum(INFORMANTS.get(i.name, {}).get("rule", {}).get("lucky", 0) for i in state.informants))
        if chance:
            now += chance * (self._power(level_up(state))[0] - now)
        return now, way

    def _power(self, state):
        key = (state.informants, tuple(sorted(state.levels.items())), state.plays_left, state.discards_left, state.deck_short, tuple(sorted((state.deck_marks or {}).items())))
        if key in self.memo:
            return self.memo[key]
        hands, plays = self.hands_for(state)
        got = {w: float(np.exp(np.log(np.maximum(_best((r, s, self.where(r, s)), state, self.ready.setdefault((id(hands), w), {})), 1)).mean())) for w, (r, s) in hands.items()}
        way = max(got, key=got.get)
        if len(self.memo) > 5000:
            self.memo.clear()
        self.memo[key] = out = got[way] * (plays / 4) ** 0.7, way             # 出牌次數變少要打折
        return out


def _marks_of(deck):
    return tuple(sorted((c.rank, SUIT_NO[c.suit], MARK_NO[c.mark]) for c in deck if c.mark in MARK_NO))


def level_up(state):
    """每種牌型都升 1 級的局面，用來估幸運之冠。"""
    return replace(state, levels={h: state.levels.get(h, 1) + 1 for h in DATA["hands"]})


def _chase(hand, way):
    hand = [c for c in hand if not c.chaos]
    if not hand:
        return []
    if way == "同族":
        suit = max(SUITS, key=lambda s: sum(c.suit == s for c in hand))
        return [c for c in hand if c.suit == suit][:5] if sum(c.suit == suit for c in hand) >= 5 else [c for c in hand if c.suit == suit]
    ranks = [c.rank for c in hand]
    if way == "同點":
        return [c for c in hand if ranks.count(c.rank) >= 2] or sorted(hand, key=lambda c: -c.rank)[:3]
    lo = max(range(2, 11), key=lambda a: len({r for r in ranks if a <= r < a + 5}))
    out, used = [], set()
    for c in hand:
        if lo <= c.rank < lo + 5 and c.rank not in used:
            used.add(c.rank)
            out.append(c)
    return out


def with_item(state, item):
    """買了這個之後的局面；印章或不認得的回 None。"""
    if item.kind == "lager":
        hand = DATA["lagers"][item.name]
        return replace(state, levels={**state.levels, hand: state.levels.get(hand, 1) + 1})
    if item.kind == "informant":
        new = Informant.fresh(item.name, item.enchant, item.fate)
        out = replace(state, informants=(*state.informants, new))
        return out if supported(out.informants) else None
    return None


def growth(state, item, left=None):
    """會成長的知情者以後會更強：試算時先當作已經成長幾次。left 是這間之後還有幾間店（最後一間是 0）。"""
    info = INFORMANTS.get(item.name, {}) if item.kind == "informant" else {}
    how = info.get("grow") or info.get("end")
    if "event" in info:                                       # 出牌以外的事才成長：照平均每回合發生幾次估
        how = {"value": sum(v * EVENTS.get(k, 0) for k, v in info["event"].items())}
    if info.get("rule", {}).get("lucky"):                     # 之後幾回合大約會升到 1 級
        rounds = TUNE["grow_ahead"] if left is None else min(TUNE["grow_ahead"], left + 1)
        return level_up(state) if rounds * info["rule"]["lucky"] >= 1 else state
    if not how or how.get("per") == "marked_played":
        return state
    times = TUNE["grow_ahead"]
    if "end" in info:                                         # 過關才成長，最後一輪用不到；模擬中約六成的過關會成長
        times = 0.6 * (times if left is None else min(times, left))
    elif left is not None:
        times = min(times, left + 1)
    last = state.informants[-1]
    return replace(state, informants=(*state.informants[:-1], replace(last, stack=(last.stack or 0) + times * how["value"])))


def happen(informants, what, count=1):
    """出牌以外的事發生之後（用印章、摧毀牌、棄人物牌……）各知情者的累積值。"""
    return tuple(replace(i, stack=round((i.stack or 0) + grow * count, 6)) if count and (grow := INFORMANTS.get(i.name, {}).get("event", {}).get(what)) else i
                 for i in informants)


def rule(informants, key):
    """知情者改變的規則加起來是多少，例如手牌上限、棄牌次數。"""
    return sum(INFORMANTS.get(i.name, {}).get("rule", {}).get(key, 0) for i in informants)


def round_end(informants, plays_used, discards_left):
    """過關之後各知情者的累積值。"""
    out = []
    for i in informants:
        end = INFORMANTS.get(i.name, {}).get("end")
        if end and discards_left >= end.get("discards_min", 0) and plays_used == end.get("plays_used", plays_used):
            i = replace(i, stack=round((i.stack or 0) + end["value"], 6))
        out.append(i)
    return tuple(out)


def shops_left(round_no, targets, last_shop=False):
    """這間之後還有幾間店；不知道總輪數回 None。"""
    return 0 if last_shop else max(0, len(targets) - 1 - round_no) if targets else None


def loose(power, round_no, targets, last_shop=False):
    """要不要放寬、不管利息：最後幾間店，或下一輪有危險（保命）。"""
    left = shops_left(round_no, targets, last_shop)
    return left is not None and left <= TUNE["spend"] or bool(targets[round_no:]) and power < TUNE["danger"] * targets[round_no]


def flood_gain(item, clues):
    """買「溢流」淨賺幾則線索：付完錢之後加倍，最多加 20。"""
    return min(clues - item.price, 20) - item.price


def swap(state, clues, items, outlook, round_no=0, targets=(), last_shop=False):
    """知情者滿了：換掉哪一位、換成哪個商品最划算。回傳 (第幾位, 商品, 提升) 或 None。賣價大約是原價的一半，這裡先只當 1。"""
    now, out = max(outlook.power(state)[0], 1), None
    left, least = shops_left(round_no, targets, last_shop), TUNE["swap_min"] / (3 if loose(now, round_no, targets, last_shop) else 1)
    for it in items:
        if it.kind != "informant" or not 0 < it.price <= clues + 1:          # 價格 0 是紅字、買不起又讀不到
            continue
        for j, old in enumerate(state.informants):
            if old.fixed:
                continue
            new = with_item(replace(state, informants=state.informants[:j] + state.informants[j + 1:]), it)
            if new is None:
                continue
            gain = (outlook.power(growth(new, it, left))[0] / now - 1) * (0.5 if "doubt" in INFORMANTS[it.name] else 1)
            if gain >= least and (out is None or gain > out[2]):
                out = j, it, gain
    return out


SUIT_SEALS = {"趨光": "M", "結晶": "S", "振翅": "F", "生息": "R"}


def seal_targets(name, hand):
    """印章要蓋在手牌哪幾張。"""
    real = [i for i, c in enumerate(hand) if not c.chaos and c.mark not in MARK_NO]      # 蓋過印記的牌不再改
    ranks = [hand[i].rank for i in real]
    if name in SUIT_SEALS:                                      # 不是這個花色的牌裡，點數最大的 3 張
        other = [i for i in real if hand[i].suit != SUIT_SEALS[name]]
        return tuple(sorted(sorted(other, key=lambda i: -hand[i].rank)[:3]))
    low = sorted(real, key=lambda i: (ranks.count(hand[i].rank) > 1, 11 <= hand[i].rank <= 13, hand[i].chips))       # 落單的小牌先
    return tuple(sorted(low[:{"衰變": 2, "嬗變": 1}[name]]))


def after_seal(name, card):
    """蓋完之後這張牌變成什麼；被摧毀是 None。"""
    return Card(card.rank, SUIT_SEALS[name]) if name in SUIT_SEALS else Card(2, "M", "混沌") if name == "嬗變" else None


# ---- 獻禮、熄跡：在一張牌上蓋印記 ----
MARK_SEALS = {"獻禮": "獻身", "熄跡": "蟄伏"}
SURVIVE = 0.8                    # 獻身牌打出後有 25% 機率被摧毀，之後的好處打折


def lone(cards, deck):
    """可以蓋印記的牌的位置：沒有印記、而且牌組裡只有這一張（畫面上認不出印記，要靠牌面記住是哪一張）。"""
    many = Counter((c.rank, c.suit) for c in deck if not c.chaos)
    return [i for i, c in enumerate(cards) if not c.mark and many[c.rank, c.suit] == 1]


def mark_gain(name, state, outlook, deck, left=None):
    """買獻禮或熄跡大約提升多少：下一輪一定在手上，之後要抽到才有用。left 是這間之後還有幾間店。"""
    code, free = MARK_NO[MARK_SEALS[name]], [deck[i] for i in lone(deck, deck)]
    now = outlook.power(state)[0]
    if len(free) < 0.75 * len(deck) or now <= 0:
        return 0.0
    soon = outlook.marked((*outlook.marks, ("at", 0 if code == 1 else -1, code))).power(state)[0] / now - 1
    left = 4 if left is None else left
    if not left:
        return soon
    some = np.random.default_rng(outlook.seed).choice(len(free), min(8, len(free)), replace=False)       # 當作下一輪拿到的手牌，從裡面挑最好的蓋
    later = max(outlook.marked((*outlook.marks, (free[i].rank, SUIT_NO[free[i].suit], code))).power(state)[0] for i in some) / now - 1
    return (soon + left * later * (SURVIVE if code == 1 else 1)) / (left + 1)


def mark_target(name, hand, state, outlook, deck, left=0):
    """獻禮或熄跡蓋在手牌哪一張：看這一手馬上多幾分，加上之後 left 輪平均多幾分。沒有適合的牌就回空的。"""
    code, free = MARK_NO[MARK_SEALS[name]], lone(hand, deck)
    if not free or len(hand) < 5:
        return ()
    (r, s), m = encode(hand), encode_marks(hand)
    tries = np.tile(m, (len(free) + 1, 1))
    for k, i in enumerate(free):
        tries[k, i] = code
    top = np.log(np.maximum(_best((np.tile(r, (len(tries), 1)), np.tile(s, (len(tries), 1)), tries), state), 1))
    power = lambda look: np.log(max(look.power(state)[0], 1))
    base = power(outlook) if left else 0
    later = [left * (SURVIVE if code == 1 else 1) * (power(outlook.marked((*outlook.marks, (hand[i].rank, SUIT_NO[hand[i].suit], code)))) - base) if left else 0 for i in free]
    return (max(zip(top[:-1] + np.array(later), (-i for i in free)))[1] * -1,)


def shop_pick(state, clues, slots, items, round_no, outlook, rates=None, last_shop=False, interest=True, targets=(), deck=None, held=0):
    """回傳 (要買的商品或 None, 說明列表)。rates 給空列表時，會填入各商品每則線索換到的提升（大到小）。
    deck：現在的整副牌；有給才會考慮買獻禮、熄跡（預設不買）。held：手上還沒用的印章，有就不再買。"""
    now, way = outlook.power(state)
    free = loose(now, round_no, targets, last_shop)
    left, least = shops_left(round_no, targets, last_shop), TUNE["loose_min"] if free else TUNE["gain_min"]
    notes, best_item, best_rate = [f"目前約 {now:.0f} 分（{way}）"], None, 0.0
    for it in items:
        stamp = it.kind == "seal" and deck is not None and it.name in MARK_SEALS and not held and it.price > 0
        if it.kind in ("seal", "unknown") and not stamp:
            notes.append(f"{it.name}：{'印章，本機無法試算' if it.kind == 'seal' else '不認得，不買'}")
            continue
        if it.price <= 0:
            notes.append(f"{it.name}：買不起（價格是紅字）")
            continue
        if it.kind == "informant" and len(state.informants) >= slots:
            notes.append(f"{it.name}：知情者已滿")
            continue
        new = with_item(state, it)
        if new is None and not stamp:
            notes.append(f"{it.name}：無法試算，不買")
            continue
        gain = mark_gain(it.name, state, outlook, deck, left) if stamp else outlook.power(growth(new, it, left))[0] / max(now, 1) - 1
        if "doubt" in INFORMANTS.get(it.name, {}):
            gain *= 0.5
        lost = 0 if free or last_shop or not interest else min(clues, 25) // 5 - max(0, min(clues - it.price, 25)) // 5            # 每輪少拿幾則利息
        cost = it.price + TUNE["interest"] * lost
        notes.append(f"{it.name}（{it.price}）：約 +{gain:.0%}")
        if it.price <= clues and gain >= least and rates is not None:
            rates.append(gain / cost)
            rates.sort(reverse=True)
        if it.price <= clues and gain >= least and gain / cost > best_rate:
            best_item, best_rate = it, gain / cost
    return best_item, notes


def want_reroll(clues, price, round_no, owned, slots, last_shop=False, power=0, targets=(), interest=True):
    """要不要花線索換一批：留住利息，但前幾輪知情者太少時可以放寬。"""
    keep = 0 if last_shop or not interest else TUNE["keep_full"] if owned >= slots else TUNE["keep_mid"] if round_no >= 2 else TUNE["keep_early"]
    return clues - price >= (0 if loose(power, round_no, targets, last_shop) else keep)          # targets 是各輪目標，round_no 是剛打完的那一輪


# ---- 知情者的順序 ----
def best_order(informants, state, outlook):
    """結算由上到下：先加後乘最划算。回傳排好的知情者。
    只加的排最前、只乘的排最後；又加又乘的（例如加分卡附魔愉悅）放中間，彼此的順序用模擬手牌試。"""
    def kinds(i):
        info = INFORMANTS.get(i.name, {})
        does = {e["do"] for e in (*info.get("card", ()), *info.get("hand", ()))} | {info.get("stack")} | ({"xmult"} if i.enchant == "愉悅" or info.get("stack") == "reroll" else set()) | \
            ({"mult"} if i.enchant == "狡猾" else set())
        return "mult" in does, "xmult" in does
    add = [i for i in informants if not kinds(i)[1]]
    mixed = [i for i in informants if all(kinds(i))]
    times = [i for i in informants if kinds(i) == (False, True)]
    if 2 <= len(mixed) <= 4:
        mixed = max(permutations(mixed), key=lambda m: outlook.power(replace(state, informants=(*add, *m, *times)))[0])
    return (*add, *mixed, *times)