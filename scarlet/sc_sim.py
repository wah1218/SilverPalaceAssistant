"""離線模擬整局：用和實機同一套出牌、商店判斷（sc_brain），打虛擬的牌局，估計各難度的通過率。
  sc_sim.py [每個難度幾局=60] [難度 ...]
商品機率、價格、宿命、附魔照 2026-12-23 的 22 場實機（530 批商品）；沒有實機數據的規則列在 GUESS。
和實機的差別：不問 DeepSeek；印章預設只買「溢流」（和沒有 DeepSeek 時的實機一樣）；seals="mark" 會多買獻禮、熄跡（和實機打開 mark_seals 一樣），seals="all" 什麼都買。"""
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace

sys.dont_write_bytecode = True
import numpy as np
import yaml

import sc_brain
import sc_rivals
from sc_ask import AHEAD
from sc_eyes import HERE
from sc_score import DATA, INFORMANTS, State, classify, score
from sc_table import CHAOS, EXTRA, Item

STAGES = yaml.safe_load((HERE / "stages.yaml").read_text(encoding="utf-8"))
LOCKED = {"交易", "吞噬之冠", "初衷之冠", "兩面派", "好事之徒"}                    # 內幕交換還沒買，不會出現
FRONT = (("informant", 0.692), ("lager", 0.145), ("seal", 0.163))        # 前兩格（1057 格）；第 3 格固定拉格、第 4 格固定印章
RARITY = {"普通": 0.66, "罕見": 0.195, "稀有": 0.103, "至高": 0.042}          # 先決定稀有度，同稀有度的機會一樣（733 位，和回合、難度無關）
ENCHANT = {"恐懼": 0.082, "狡猾": 0.053, "愉悅": 0.026, "狂熱": 0.014}       # 733 位
FATE = {6: 0.10, 7: 0.17, 8: 0.29}                                       # 難度 VI 以上出現宿命（不能賣）的機率（62、122、549 位）
MARKS = ("劫奪", "重嘯", "形變", "混沌", "挾持", "蟄伏", "獻身", "契機")
SEAL_MARK = {"升格": ("劫奪", 2), "賦權": ("重嘯", 2), "鍊金": ("形變", 1), "枷鎖": ("挾持", 1), "熄跡": ("蟄伏", 1), "獻禮": ("獻身", 1), "機遇": ("契機", 1)}
SEAL_ENCHANT = {"威懾": "恐懼", "矯飾": "狡猾", "取悅": "愉悅"}
SEAL_HOLD = 2                                                            # 手上最多幾枚印章（畫面寫 0/2）
GUESS = (                                                                # 照說明文字寫、但沒有實機紀錄可以核對的規則
    "印記牌打出後的效果（獻身 25% 摧毀、契機 20% 與 7%、挾持留在手牌給 3 則）：實機還沒蓋過這些印章",
    "契機兩種機率當成各自獨立；投機者兩種觸發都算",
    "獨角之冠的隨機印記當手不算、八種機會一樣；偏愛之冠第 4 次先算分再升級",
    "銜尾之冠只算打出的印記牌；平民史觀 2 張（含）以上就給",
    "混沌召喚加的牌一直留在牌組；衰變後手牌到下一次出牌或棄牌才補滿（補滿有一次實機紀錄）",
    "沒有「線索-1」的關卡（紅薔薇 I～III）過關給 4 則",
    "好事之徒、吞噬之冠、兩面派、交易、初衷之冠：還沒解鎖，預設不會出現",
)


def goods(rng, owned, level=0):
    """一批四格商品。每格各自抽，所以同一批會重複（實機 530 批有 30 批）；手上已有的知情者不會出現。"""
    out, owned = [], set(owned)
    pools = {r: [n for n, v in INFORMANTS.items() if n not in LOCKED and n not in owned and v.get("rarity") == r] for r in RARITY}
    for cell in range(4):
        kind = "lager" if cell == 2 else "seal" if cell == 3 else str(rng.choice([k for k, _ in FRONT], p=[p for _, p in FRONT]))
        enchant, price, fate = None, 3, False
        if kind == "informant":
            odds = np.array([p if pools[r] else 0 for r, p in RARITY.items()])
            pool = pools[list(RARITY)[rng.choice(len(odds), p=odds / odds.sum())]]
            name = pool[rng.integers(len(pool))]
            price, x = INFORMANTS[name]["price"], rng.random()
            for e, p in ENCHANT.items():
                if x < p:
                    enchant, price = e, price + EXTRA[e]
                    break
                x -= p
            fate = bool(rng.random() < FATE.get(level, 0))        # 宿命不加價，和其他附魔無關（實機 31/186、97/547 有附魔）
        else:
            pool = list(DATA["lagers"] if kind == "lager" else DATA["seals"])
            name = pool[rng.integers(len(pool))]
            if kind == "seal":
                price = DATA["seals"][name]["price"]
        out.append(Item(cell, kind, name, price, enchant, "", fate))
    return out


def sale(i):
    """賣掉一位知情者拿回幾則：原價加附魔的加價，一半、小數捨去（實機 68 次全部吻合）。"""
    return max(1, (INFORMANTS[i.name]["price"] + EXTRA.get(i.enchant, 0)) // 2)


def stamp(name, hand):
    """用一枚印章。回傳 (要蓋的位置, 蓋完的樣子)；摧毀的是 None。程式會用的 6 種照 sc_brain，其他的蓋在點數最大、還沒有印記的牌上。"""
    if name in sc_brain.SUIT_SEALS or name in ("衰變", "嬗變"):
        at = sc_brain.seal_targets(name, hand)
        return at, [replace(hand[i], suit=sc_brain.SUIT_SEALS[name]) if name in sc_brain.SUIT_SEALS else sc_brain.after_seal(name, hand[i]) for i in at]
    mark, count = SEAL_MARK.get(name, (None, 1))
    free = [i for i, c in enumerate(hand) if not c.chaos and not (c.mark if mark else c.enchant)]
    low = mark in ("挾持", "蟄伏")                                          # 要留在手上才有用的蓋小牌
    at = tuple(sorted(sorted(free, key=lambda i: (hand[i].rank if low else -hand[i].rank))[:count]))
    return at, [replace(hand[i], mark=mark) if mark else replace(hand[i], enchant=SEAL_ENCHANT[name]) for i in at]


rule = sc_brain.rule


def room(informants, slots=5):
    return slots + rule(informants, "informant_slots") + sum(i.enchant == "狂熱" for i in informants)


def fresh_memo():
    """整局要記的次數：打過幾次雙發類型、喝過幾瓶拉格、上一手是不是散證。"""
    return {"twos": 0, "lagers": 0, "plain": False}


def face(c):
    return 11 <= c.rank <= 13 and not c.chaos


def with_deck(state, deck, full):
    marks = Counter(c.mark for c in deck if c.mark)
    return replace(state, deck_marks=dict(marks), deck_short=max(0, full - len(deck)))


def play_round(state, target, rng, discards, rival=sc_rivals.get(), deck=sc_brain.DECK, seals=(), memo=None, full=None):
    """打一輪。回傳 (有沒有過, 局面, 剩幾次出牌, 剩幾次棄牌, 用幾次出牌, 牌組, 這一輪另外拿到幾則線索)。"""
    memo, full, deck, clues = fresh_memo() if memo is None else memo, full or len(deck), list(deck), 0
    names = [i.name for i in state.informants]

    def happen(what, count=1):
        nonlocal state
        state = replace(state, informants=sc_brain.happen(state.informants, what, count))

    def destroy(cards):
        for c in cards:
            deck.remove(c)
        happen("destroy", len(cards))
        happen("destroy_face", sum(face(c) for c in cards))

    plays, discards = rival["plays"] + rule(state.informants, "plays"), discards + rule(state.informants, "discards")
    pile = [deck[i] for i in rng.permutation(len(deck))]
    size = rival["hand"] + rule(state.informants, "hand_size")
    hand, pile, mine, used, marked = pile[:size], pile[size:], 0, 0, 0
    for name in seals:                                              # 上一間店買的印章，一進牌桌就用
        at, new = stamp(name, hand)
        if "look" in memo and name in sc_brain.MARK_SEALS:
            at = sc_brain.mark_target(name, hand, replace(with_deck(state, deck, full), plays_left=plays, discards_left=discards), memo["look"].marked(sc_brain._marks_of(deck)), deck, memo["left"])
            new = [replace(hand[i], mark=sc_brain.MARK_SEALS[name]) for i in at]
            if not at:                                           # 手上沒有適合的牌（實機會留到下一輪，這裡當作沒用到）
                continue
        old = [hand[i] for i in at]
        if name == "衰變":
            destroy(old)
        else:
            for a, b in zip(old, new):
                deck[deck.index(a)] = b
        swap = dict(zip(at, new))
        hand = [c for c in (swap.get(i, c) for i, c in enumerate(hand)) if c]
        happen("seal")
    state = with_deck(state, deck, full)
    seen = list(hand)
    while plays > 0 and hand:
        st = replace(state, plays_left=plays, discards_left=discards)
        m = sc_brain.decide(hand, st, target - mine, seen, rng, deck=deck, light=True)
        out, held = [hand[i] for i in m.cards], [c for i, c in enumerate(hand) if i not in m.cards]
        if m.kind == "play":
            s = score(out, st, held)
            if rng.random() < rule(state.informants, "lucky"):       # 幸運之冠：先升級，這一手就照新的等級算（實機紀錄）
                state = replace(state, levels={**state.levels, s.hand: state.levels.get(s.hand, 1) + 1})
                st = replace(st, levels=state.levels)
            chance = [i for i in s.scoring if out[i].mark == "契機"]
            hits, more = [i for i in chance if rng.random() < 0.2], sum(rng.random() < 0.07 for _ in chance)
            s = score(out, st, held, hits)
            mine, plays, used, clues = mine + s.total, plays - 1, used + 1, clues + 20 * more
            state = replace(state, informants=tuple(replace(i, stack=n) if "stack" in INFORMANTS[i.name] else i for i, n in zip(state.informants, s.stacks)))
            happen("chance", len(hits) + more)
            if "偏愛之冠" in names and classify(out)[0] == "雙發":
                memo["twos"] += 1
                if memo["twos"] % 4 == 0:
                    state = replace(state, levels={**state.levels, "雙發": state.levels.get("雙發", 1) + 1})
            if "銜尾之冠" in names:
                before, marked = marked, marked + sum(bool(c.mark) for c in out)
                discards += marked // 2 - before // 2
            if "初衷之冠" in names and s.hand == "散證" and memo["plain"]:
                clues += 5
            memo["plain"] = s.hand == "散證"
            if "獨角之冠" in names and s.hand == "散證":
                for i in s.scoring:
                    if not out[i].mark:
                        deck[deck.index(out[i])] = replace(out[i], mark=MARKS[rng.integers(len(MARKS))])
            if rule(state.informants, "devour"):
                for c in out:
                    if c.mark and not c.chaos:
                        deck[deck.index(c)] = replace(c, mark=None)
            else:
                destroy([out[i] for i in s.scoring if out[i].mark == "獻身" and rng.random() < 0.25])
        else:
            discards -= 1
            happen("discard_face", sum(face(c) for c in out))
            if "平民史觀" in names and sum(bool(c.mark) for c in out) >= 2:
                clues += 5
        state = with_deck(state, deck, full)
        if mine >= target:
            clues += 3 * sum(c.mark == "挾持" for c in held)
            return True, state, plays, discards, used, tuple(deck), clues
        new = pile[:max(0, size - len(held))]
        hand, pile = held + new, pile[len(new):]
        seen += new
    return False, state, 0, discards, used, tuple(deck), clues


def seal_wanted(items, clues, held, last):
    """seals="all" 時的簡單買法：付完還留得住利息（或最後一間）就買。只為了讓每種印章都用得到，不是最好的打法。"""
    return next((x for x in items if x.kind == "seal" and x.name != "溢流" and held < SEAL_HOLD and clues - x.price >= (0 if last else 20)), None)


def shop(state, clues, round_no, targets, rng, outlook, log=None, rival=sc_rivals.get(), level=0, memo=None, seals=None, discards=None, deck=None):
    """逛一間店，順序和 sc_play.shop 一樣；試算也和實機一樣，照這位對手、這個難度的出牌和棄牌次數。回傳 (局面, 線索, 買了要在下一輪用的印章)。"""
    memo, bag = fresh_memo() if memo is None else memo, []
    marks = deck if seals == "mark" else None
    outlook = outlook.marked(sc_brain._marks_of(deck)) if marks else outlook
    last, rerolls, items = round_no >= len(targets) - 1, 0, goods(rng, [i.name for i in state.informants], level)

    def happen(what):
        nonlocal state
        state = replace(state, informants=sc_brain.happen(state.informants, what))

    for _ in range(40):
        state = replace(state, plays_left=max(1, rival["plays"] + rule(state.informants, "plays")),
                        discards_left=max(1, (rival["discards"] if discards is None else discards) + rule(state.informants, "discards")))
        rich = next((x for x in items if x.name == "溢流" and sc_brain.flood_gain(x, clues) >= 3), None)
        if rich:
            clues, items = clues + sc_brain.flood_gain(rich, clues), [x for x in items if x is not rich]
            happen("seal")
            continue
        owned, slots = len(state.informants), room(state.informants, rival["slots"])
        if owned >= slots and (trade := sc_brain.swap(state, clues, items, outlook, round_no, targets, last)):
            j, it, _ = trade
            back = sale(state.informants[j])
            if clues + back >= it.price:
                rest = replace(state, informants=state.informants[:j] + state.informants[j + 1:])
                state, clues, items = sc_brain.with_item(rest, it), clues + back - it.price, [x for x in items if x is not it]
                continue
        pick, _ = sc_brain.shop_pick(state, clues, slots, items, round_no, outlook, [], last, rival["interest"], targets, marks, len(bag))
        if pick and pick.kind == "seal":
            bag, clues, items = [*bag, pick.name], clues - pick.price, [x for x in items if x is not pick]
            continue
        if pick:
            state, clues, items = sc_brain.with_item(state, pick), clues - pick.price, [x for x in items if x is not pick]
            memo["lagers"] += pick.kind == "lager"
            continue
        if seals == "all" and (it := seal_wanted(items, clues, len(bag), last)):
            bag, clues, items = [*bag, it.name], clues - it.price, [x for x in items if x is not it]
            continue
        price, power = STAGES["shop"]["reroll"] + rerolls, outlook.power(state)[0]
        again = sc_brain.want_reroll(clues, price, round_no, owned, slots, last, power, targets, rival["interest"]) \
            or last and power < AHEAD * max(targets[round_no:], default=0)          # 最後一間店線索留著沒用，不夠強就再換
        if price <= clues and rerolls < sc_brain.TUNE["max_reroll"] and again:
            clues, rerolls, items = clues - price, rerolls + 1, goods(rng, [i.name for i in state.informants], level)
            happen("reroll")
            continue
        break
    if log is not None:
        log.append((round_no, round(outlook.power(state)[0]), clues, len(state.informants)))
    return state, clues, bag


_outlook = {}


def game(level, seed, tune=None, order=False, rival=sc_rivals.FIRST, seals=None):
    """一局。order：每間店之後把知情者排成最好的順序。回傳 {won, round 停在第幾輪, log 每間店之後的 (輪, 約幾分, 線索, 知情者)}。"""
    old = dict(sc_brain.TUNE)
    sc_brain.TUNE.update(tune or {})
    try:
        who, deck = sc_rivals.get(rival), sc_rivals.deck(rival)
        discards = who["discards"] - (STAGES["defaults"]["discards"] - STAGES["discards_by_difficulty"].get(level, STAGES["defaults"]["discards"]))
        if (rival, discards) not in _outlook:
            _outlook[rival, discards] = sc_brain.Outlook(hand_size=who["hand"], discards=discards, samples=150, deck=deck, plays=who["plays"])
        look, targets, state, clues, log = _outlook[rival, discards], STAGES["targets"][level], State(), who["clues"], []
        memo, full, bag = fresh_memo(), len(deck), []
        if seals == "mark":
            memo["look"] = look
        for n, target in enumerate(targets, 1):
            memo["left"] = len(targets) - n
            if more := rule(state.informants, "chaos_each_round"):
                deck, state = (*deck, *[CHAOS] * more), replace(state, informants=sc_brain.happen(state.informants, "add", more))
            ok, state, left, spare, used, deck, extra = play_round(state, target, np.random.default_rng([seed, n, 1]), discards, who, deck, bag, memo, full)
            if not ok:
                return {"won": False, "round": n, "log": log}
            if n == len(targets):
                break
            names = [i.name for i in state.informants]
            clues += sc_rivals.income(rival, clues, left, spare, level > 3) + 4 * names.count("白銀生長") + memo["lagers"] * names.count("職業酒客") \
                + (3 * names.count("兩面派") if used > 1 else 0) + extra
            state = replace(state, informants=sc_brain.round_end(state.informants, used, spare))
            state, clues, bag = shop(state, clues, n, targets, np.random.default_rng([seed, n, 2]), look, log, who, level, memo, seals, discards, deck)
            if order:
                state = replace(state, informants=sc_brain.best_order(state.informants, state, look))
        return {"won": True, "round": len(targets), "log": log}
    finally:
        sc_brain.TUNE.clear()
        sc_brain.TUNE.update(old)


def _one(job):
    return game(*job)


def gentle():
    """降低優先權，模擬時電腦才不會卡。"""
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.SetPriorityClass(ctypes.c_void_p(k.GetCurrentProcess()), 0x4000)
    except (AttributeError, OSError):
        pass


def many(jobs, workers):
    """jobs：[(難度, 種子, 設定[, 要不要排序[, 對手]])]，照順序回傳結果。"""
    with ProcessPoolExecutor(workers, initializer=gentle) as pool:
        return list(pool.map(_one, jobs, chunksize=1))


def rate(results):
    """(通過率, 95% 誤差)"""
    n, p = len(results), sum(r["won"] for r in results) / len(results)
    return p, 1.96 * ((p * (1 - p) + 1 / n) / n) ** 0.5


def main(args):
    n = int(args[0]) if args else 60
    levels = [int(a) for a in args[1:]] or sorted(STAGES["targets"])
    out = many([(lv, s, None) for lv in levels for s in range(n)], 11)
    for k, lv in enumerate(levels):
        got = out[k * n:(k + 1) * n]
        p, e = rate(got)
        print(f"難度 {lv}：{p:.0%} ±{e:.0%}　輸在第幾輪 {dict(sorted(Counter(r['round'] for r in got if not r['won']).items()))}", flush=True)
        for r in range(1, len(STAGES["targets"][lv]), 2):
            v = [l for g in got for l in g["log"] if l[0] == r]
            if v:
                print(f"   第 {r} 輪後：約 {int(np.median([x[1] for x in v]))} 分，線索 {np.median([x[2] for x in v]):.0f}，知情者 {np.mean([x[3] for x in v]):.1f}（下一輪目標 {STAGES['targets'][lv][r]}）")


if __name__ == "__main__":
    main(sys.argv[1:])