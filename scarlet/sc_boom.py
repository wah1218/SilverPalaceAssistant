"""爆分打法：商店用練好的網路決定整批怎麼買，出牌時在確定能過關的前提下湊更大的一手。只計算，不碰遊戲、不連網，只用 numpy。

算法照抄 scarlet_train（env.baseline、agent）和 scarlet_gpu（fun_play.Fun、boom.Boom），網路檔和設定在 nets\\；
tests/test_boom.py 用訓練那邊存下來的局面核對，選的買法要一樣。改這裡之前先想清楚：和訓練不同就等於用錯網路。
對手是阿芙時改用求過關的網路。網路檔讀不到、局面算不了就丟 Unable，呼叫的人改用舊打法。"""
import json
from dataclasses import dataclass, field, replace
from itertools import product

import numpy as np

import sc_brain
import sc_rivals
import sc_sim
from sc_eyes import HERE
from sc_score import DATA, HANDS, INFORMANTS, SUITS, Card, _picks, all_plays, score

NETS = HERE / "nets"
STAGES = sc_sim.STAGES
MAX_REROLL = sc_brain.DEFAULT["max_reroll"]
CORE = ("加冕", "安可")
SAFE = ("阿芙",)                                              # 這些對手用求過關的網路
# 紅藤盡頭的目標分：網路上查到的，還沒在實機驗證。只用來估「之後還要多強」，出牌一律照畫面上的目標分
FINALE = {4: [16000, 24000, 32000, 35000, 52500, 70000, 75000, 112500], 5: [20000, 30000, 40000, 43000, 64500, 86000, 95000, 142500],
          6: [20000, 30000, 40000, 43000, 64500, 86000, 95000, 142500, 190000, 210000], 7: [40000, 43000, 64500, 86000, 95000, 142500, 190000, 210000, 315000, 420000],
          8: [50000, 60000, 90000, 120000, 110000, 165000, 220000, 230000, 345000, 460000]}


class Unable(Exception):
    """這個局面不能用網路算，改用舊打法。"""


def finale(level, regular, seen):
    """正規各輪目標後面接上盡頭的目標：看過的用畫面讀到的，還沒看過的照查到的表，再依最近看到的差幾倍一起調。seen：{第幾輪: 目標分}。"""
    out, ratio = list(regular), 1.0
    for k, v in enumerate(FINALE.get(level, ())):
        real = seen.get(len(regular) + k + 1)
        ratio = real / v if real else ratio
        out.append(real or round(v * ratio))
    while seen and len(out) < max(seen) + 2:                  # 打得比表還遠
        out.append(seen.get(len(out) + 1) or round(out[-1] * 1.25))
    return out


# ---- 局面 ----
@dataclass
class Ctx:
    """商店做決定時看得到的東西（同 env.Ctx）。"""
    rival: str
    level: int
    who: dict
    round_no: int                                             # 剛打完第幾輪
    targets: list
    look: object
    discards: int
    deck: tuple
    full: int
    memo: dict
    rerolls: int = 0
    top_hand: int = 0                                         # 這一局到目前單手最高分

    @property
    def last(self):
        return self.round_no >= len(self.targets) - 1

    def ready(self, state):
        return replace(state, plays_left=max(1, self.who["plays"] + sc_brain.rule(state.informants, "plays")),
                       discards_left=max(1, self.discards + sc_brain.rule(state.informants, "discards")))


@dataclass
class After:
    """這一批商品處理完的樣子。did：[(做什麼, 名稱, 第幾格)]，照順序做。"""
    state: object
    clues: int
    bag: tuple = ()
    lagers: int = 0
    end: str = "leave"
    did: tuple = field(default=())


def outlook(who, discards, deck):
    """試算用的手牌；抽樣數和訓練時相同，deck 是開局的牌組。"""
    return sc_brain.Outlook(hand_size=who["hand"], discards=discards, samples=150, deck=deck, plays=who["plays"])


def reroll_price(rerolls):
    return STAGES["shop"]["reroll"] + rerolls


KIND = {"seal": "seal", "lager": "lager"}


def baseline(ctx, state, clues, items, bag):
    """原本的規則打法處理一批商品（env.baseline）。"""
    did, lagers, items = [], 0, list(items)
    while True:
        state = ctx.ready(state)
        rich = next((x for x in items if x.name == "溢流" and sc_brain.flood_gain(x, clues) >= 3), None)
        if rich:
            clues, items = clues + sc_brain.flood_gain(rich, clues), [x for x in items if x is not rich]
            state = replace(state, informants=sc_brain.happen(state.informants, "seal"))
            did.append(("seal", "溢流", rich.cell))
            continue
        owned, slots = len(state.informants), sc_sim.room(state.informants, ctx.who["slots"])
        if owned >= slots and (trade := sc_brain.swap(state, clues, items, ctx.look, ctx.round_no, ctx.targets, ctx.last)):
            j, it, _ = trade
            back = sc_sim.sale(state.informants[j])
            if clues + back >= it.price:
                did += [("sell", state.informants[j].name, -1), ("buy", it.name, it.cell)]
                state, clues, items = sc_brain.with_item(without(state, j), it), clues + back - it.price, [x for x in items if x is not it]
                continue
        pick, _ = sc_brain.shop_pick(state, clues, slots, items, ctx.round_no, ctx.look, [], ctx.last, ctx.who["interest"], ctx.targets)
        if pick:
            state, clues, items = sc_brain.with_item(state, pick), clues - pick.price, [x for x in items if x is not pick]
            lagers += pick.kind == "lager"
            did.append(("lager" if pick.kind == "lager" else "buy", pick.name, pick.cell))
            continue
        price, power = reroll_price(ctx.rerolls), ctx.look.power(state)[0]
        again = sc_brain.want_reroll(clues, price, ctx.round_no, owned, slots, ctx.last, power, ctx.targets, ctx.who["interest"]) \
            or ctx.last and power < sc_sim.AHEAD * max(ctx.targets[ctx.round_no:], default=0)
        end = "reroll" if price <= clues and ctx.rerolls < sc_brain.TUNE["max_reroll"] and again else "leave"
        return After(state, clues, tuple(bag), lagers, end, tuple(did))


# ---- 求過關的網路（scarlet_train\agent.py）----
NAMES, ORDER = list(INFORMANTS), list(HANDS)
SPOT = {n: k for k, n in enumerate(NAMES)}
RIVALS = ("紅薔薇", "阿芙", "勞倫", "邊沁", "爾閣", "庫拉蒂")
ENCH, SEALS, MARKS = ("恐懼", "狡猾", "愉悅", "狂熱"), list(DATA["seals"]), list(DATA["marks"])
USABLE = (*sc_brain.SUIT_SEALS, "衰變", "嬗變")
SCALE = {"chips": 0.01, "mult": 0.05, "xmult": 1.0, "reroll": 0.1}
HORIZON, N = 14, len(NAMES)
MARGIN, KNOWN, GOAL = slice(0, 6), 9, 10
SIZE = 20 + 2 * N + 9 + 6 + 4 + len(SEALS) + 4 + 15 + len(MARKS) + 12


def features(ctx, state, clues, bag, reroll, power=None, lagers=0):
    """一個局面變成一串數字；順序和訓練時完全相同。"""
    f = np.zeros(SIZE, np.float32)
    goals = np.log(np.array([ctx.targets[min(ctx.round_no + k, len(ctx.targets) - 1)] for k in range(5)] + [max(ctx.targets[ctx.round_no:])], float))
    if power:
        f[MARGIN] = np.log(max(power[0], 1)) - goals
        f[6 + ("同族", "同點", "連環").index(power[1])] = 1
        f[KNOWN] = 1
    left = len(ctx.targets) - ctx.round_no
    f[GOAL:20] = goals[0] / 10, goals[5] / 10, left / 14, left == 1, clues / 25, min(clues, 25) // 5 / 5 * ctx.who["interest"], max(clues - 25, 0) / 25, reroll, \
        ctx.rerolls / 4 * reroll, ctx.level / 8
    at = 20
    for i in state.informants:
        k, info = SPOT[i.name], INFORMANTS[i.name]
        f[at + k] = 1
        if "stack" in info:
            f[at + N + k] = (i.stack or 0) * SCALE[info["stack"]]
    at += 2 * N
    f[at:at + 9] = [(state.levels.get(h, 1) - 1) / 5 for h in ORDER]
    at += 9
    f[at + RIVALS.index(ctx.rival)] = 1
    at += 6
    for i in state.informants:
        if i.enchant in ENCH:
            f[at + ENCH.index(i.enchant)] += 1
    at += 4
    for s in bag:
        f[at + SEALS.index(s)] += 1
    at += len(SEALS)
    real = [c for c in ctx.deck if not c.chaos]
    for c in real:
        f[at + list(SUITS).index(c.suit)] += 1 / 26
        f[at + 4 + c.rank] += 1 / 8
        if c.mark:
            f[at + 19 + MARKS.index(c.mark)] += 0.2
    f[at + 19 + MARKS.index("混沌")] = (len(ctx.deck) - len(real)) / 5
    at += 19 + len(MARKS)
    slots = sc_sim.room(state.informants, ctx.who["slots"])
    f[at:at + 12] = len(state.informants) / 5, slots / 5, (slots - len(state.informants)) / 5, sum(i.fixed for i in state.informants) / 5, len(ctx.deck) / 52, \
        (ctx.full - len(ctx.deck)) / 5, (ctx.memo["lagers"] + lagers) / 10, ctx.memo["twos"] % 4 / 4, state.plays_left / 4, state.discards_left / 4, ctx.who["hand"] / 10, len(bag)
    return f


def after_features(ctx, a, power):
    if a.end != "reroll":
        return features(ctx, a.state, a.clues, a.bag, False, power, a.lagers)
    then = replace(ctx, rerolls=ctx.rerolls + 1)
    return features(then, a.state, a.clues - reroll_price(ctx.rerolls), a.bag, True, power, a.lagers)


class Net:
    """一組小網路。size 是要有幾個輸入，對不起來就不能用。"""

    def __init__(self, path, size):
        with np.load(path) as d:
            self.mean, self.std = d["mean"], d["std"]
            self.layers = [(d[f"w{k}"], d[f"b{k}"]) for k in range(int(d["layers"]))]
            self.worth = d["boom"] if "boom" in d else None   # 爆分網路：每個輸出值幾分
        sizes = [size, *(w.shape[2] for w, _ in self.layers)]
        good = self.mean.shape == self.std.shape == (size,) and all(w.shape[1] == a and b.shape == (w.shape[0], w.shape[2]) for a, (w, b) in zip(sizes, self.layers)) \
            and (self.worth is None or self.worth.shape == (sizes[-1],)) and all(np.isfinite(x).all() for x in (self.mean, self.std, *(v for l in self.layers for v in l)))
        if not good or not (self.std > 0).all():
            raise Unable(f"網路檔 {path.name} 的格式不對")

    def run(self, x):
        h = np.broadcast_to((x - self.mean) / self.std, (len(self.layers[0][0]), *x.shape))
        for k, (w, b) in enumerate(self.layers):
            h = h @ w + b[:, None]
            if k < len(self.layers) - 1:
                h = np.maximum(h, 0)
        return h

    def value(self, x, left, mults):
        """[小網路, 局面]。求過關：各種目標倍數下全部過關的機率，取平均。爆分：估計的爆分分。"""
        if self.worth is not None:
            return (1 / (1 + np.exp(-self.run(x).astype(float)))) @ self.worth
        out = 0
        for m in mults:
            y = x.copy()
            y[:, MARGIN] -= np.log(m) * y[:, [KNOWN]]
            y[:, GOAL:GOAL + 2] += np.log(m) / 10
            out = out + np.exp(-np.logaddexp(0, self.run(y)[..., :HORIZON])[..., :min(left, HORIZON)].sum(-1))
        return out / len(mults)


def plans(ctx, state, clues, items, bag, ban=()):
    """這一批商品所有合理的買法 [After]。"""
    flood = next((x for x in items if x.name == "溢流"), None)
    choices, own = [], state.informants
    goods = [x for x in items if x is not flood and x.price > 0 and x.name not in ban and (x.kind != "seal" or x.name in USABLE)]
    for x in goods:
        choices.append([None, -1] if x.kind != "informant" else [None, -1, *[j for j, i in enumerate(own) if not i.fixed]])
    out, base_slots = {}, ctx.who["slots"]
    for use in ((False, True) if flood and sc_brain.flood_gain(flood, clues) > 0 else (False,)):
        for combo in product(*choices):
            gone = [c for c in combo if c is not None and c >= 0]
            if len(set(gone)) < len(gone):
                continue
            st, money, hold, lagers, did = state, clues, tuple(bag), 0, []
            if use:
                money += sc_brain.flood_gain(flood, money)
                st = replace(st, informants=sc_brain.happen(st.informants, "seal"))
                did.append(("seal", "溢流", flood.cell))
            for j in sorted(gone, reverse=True):
                money += sc_sim.sale(st.informants[j])
                did.append(("sell", st.informants[j].name, -1))
                st = without(st, j)
            ok, names = True, {i.name for i in st.informants}
            for x, c in zip(goods, combo):
                if c is None:
                    continue
                money -= x.price
                if x.kind == "seal":
                    hold = (*hold, x.name)
                    ok = ok and len(hold) <= 1
                else:
                    ok = ok and x.name not in names
                    st = sc_brain.with_item(st, x) if ok else None
                    lagers += x.kind == "lager"
                    names.add(x.name)
                    ok = ok and st is not None
                if not ok or money < 0:
                    ok = False
                    break
                did.append((KIND.get(x.kind, "buy"), x.name, x.cell))
            if not ok or gone and len(own) < sc_sim.room(own, base_slots) and len(st.informants) < len(own):
                continue
            if len(st.informants) > sc_sim.room(st.informants, base_slots):
                continue
            key = tuple(d[:2] for d in did)
            if key not in out:
                out[key] = After(ctx.ready(st), money, hold, lagers, "leave", tuple(did))
    ends, price = list(out.values()), reroll_price(ctx.rerolls)
    return ends + [replace(a, end="reroll") for a in ends if a.clues >= price and ctx.rerolls < MAX_REROLL]


def choose(v, z):
    """每種買法比第一種好多少，扣掉各小網路不一致的程度；沒有比較好就用第一種。"""
    gain = v - v[:, :1]
    sure = gain.mean(0) - z * gain.std(0)
    sure[0] = 0
    return int(sure.argmax())


class Agent:
    """求過關的網路：以規則打法為準，更好才改。"""

    def __init__(self, net, z=1.0, mults=(1.0, 1.6, 2.5), top=14):
        self.net, self.z, self.mults, self.top = net, z, mults, top

    def __call__(self, ctx, state, clues, items, bag, ban=()):
        state = ctx.ready(state)
        old, every, left = baseline(ctx, state, clues, items, bag), plans(ctx, state, clues, items, bag, ban), len(ctx.targets) - ctx.round_no
        if len(every) > self.top:
            rough = self.net.value(np.stack([after_features(ctx, a, None) for a in every]), left, self.mults).mean(0)
            every = [every[i] for i in np.argsort(-rough)[:self.top]]
        every = [old, *every]
        x = np.stack([after_features(ctx, a, ctx.look.power(a.state)) for a in every])
        return every[choose(self.net.value(x, left, self.mults), self.z)]


# ---- 娛樂打法（scarlet_gpu\fun_play.py）----
def cards(text):
    return [Card.parse(c) for c in text.split()]


DREAM = ((cards("KM KF QM QF QS"), 0.35), (cards("QM QF QS KM 5F"), 0.25), (cards("KM KF QM QF 7S"), 0.25), (cards("QM QF KS JM 5F"), 0.15))
FACE = (12, 13)


def dream(state):
    """拿幾種 K、Q 手牌在最後一次出牌時打，分數的對數平均。"""
    st = sort(replace(state, plays_left=1, discards_left=max(1, state.discards_left - 2)))
    return sum(w * np.log(max(score(h, st).total, 1)) for h, w in DREAM)


def without(state, j):
    return replace(state, informants=state.informants[:j] + state.informants[j + 1:])


def sort(state):
    """知情者排成先加後乘。訓練時當作可以這樣排；實機還不會調順序，所以只用在試算。"""
    def key(i):
        info = INFORMANTS[i.name]
        does = {e["do"] for e in (*info.get("card", ()), *info.get("hand", ()))} | {info.get("stack")} | ({"xmult"} if i.enchant == "愉悅" else {"mult"} if i.enchant == "狡猾" else set())
        return (1 if "mult" in does else 2) if does & {"xmult", "reroll"} else 0
    return replace(state, informants=tuple(sorted(state.informants, key=key)))


class Fun:
    def __init__(self, base, none=20, one=8, both=5, most=4):
        self.base, self.none, self.one, self.both, self.most = base, none, one, both, most

    def again(self, ctx, a, keep):
        price = reroll_price(ctx.rerolls)
        return replace(a, end="reroll") if ctx.rerolls < self.most and a.clues - price >= keep else a

    def __call__(self, ctx, state, clues, items, bag, ban=()):
        state, did, seen = ctx.ready(state), [], set()
        items = [x for x in items if x.kind != "informant" or not (x.name in seen or seen.add(x.name))]
        for x in [x for x in items if x.name in CORE and x.kind == "informant"]:
            if x.name in {i.name for i in state.informants}:
                continue
            st, money, sold = state, clues, []
            if len(st.informants) >= sc_sim.room(st.informants, ctx.who["slots"]):
                free = [j for j, i in enumerate(st.informants) if not i.fixed]
                if not free:
                    continue
                j = max(free, key=lambda j: ctx.look.power(without(st, j))[0])
                money, sold, st = money + sc_sim.sale(st.informants[j]), [("sell", st.informants[j].name, -1)], without(st, j)
            if money >= x.price and (new := sc_brain.with_item(st, replace(x, fate=True))) is not None:
                state, clues, items = ctx.ready(new), money - x.price, [y for y in items if y.name != x.name]
                did += [*sold, ("buy", x.name, x.cell)]
        have = sum(i.name in CORE for i in state.informants)
        if have < 2:
            a = self.base(ctx, state, clues, items, bag, ban)
            a = replace(a, did=(*did, *a.did))
            return a if a.end == "reroll" or ctx.round_no < 2 else self.again(ctx, a, self.one if have else self.none)
        lagers, left = 0, sc_brain.shops_left(ctx.round_no, ctx.targets, ctx.last)
        while True:
            state = ctx.ready(state)
            flood = next((x for x in items if x.name == "溢流" and sc_brain.flood_gain(x, clues) >= 1), None)
            if flood:
                clues, items = clues + sc_brain.flood_gain(flood, clues), [x for x in items if x is not flood]
                state = replace(state, informants=sc_brain.happen(state.informants, "seal"))
                did.append(("seal", "溢流", flood.cell))
                continue
            now, room, best = dream(state), sc_sim.room(state.informants, ctx.who["slots"]), None
            for x in items:
                if x.kind not in ("lager", "informant") or x.price <= 0 or x.name in {i.name for i in state.informants}:
                    continue
                full = x.kind == "informant" and len(state.informants) >= room
                for j in ([j for j, i in enumerate(state.informants) if not i.fixed] if full else [None]):
                    money = clues - x.price + (sc_sim.sale(state.informants[j]) if full else 0)
                    new = sc_brain.with_item(without(state, j) if full else state, x)
                    if new is None or money < 0:
                        continue
                    gain = dream(sc_brain.growth(new, x, left)) - now
                    if gain < (0.04 if x.kind == "lager" else 0.10) or money < self.both and gain < 0.3 and not ctx.last:
                        continue
                    rate = gain / max(clues - money, 1)
                    if best is None or rate > best[0]:
                        best = rate, x, j, new, money
            if not best:
                break
            _, x, j, new, money = best
            did += ([("sell", state.informants[j].name, -1)] if j is not None else []) + [("lager" if x.kind == "lager" else "buy", x.name, x.cell)]
            state, clues, lagers, items = new, money, lagers + (x.kind == "lager"), [y for y in items if y is not x]
        for x in items:
            if x.name == "衰變" and x.name not in ban and not bag and clues - x.price >= (0 if ctx.last else self.both):
                bag, clues = (*bag, x.name), clues - x.price
                did.append(("seal", x.name, x.cell))
        return self.again(ctx, After(ctx.ready(sort(state)), clues, tuple(bag), lagers, "leave", tuple(did)), 0 if ctx.last else self.both)


# ---- 爆分網路（scarlet_gpu\boom.py）----
def boom_features(base, ctx, state, fine):
    n, R, F = ctx.round_no, len(STAGES["targets"][ctx.level]), len(FINALE[ctx.level])
    return np.concatenate([base, np.array([np.log10(max(ctx.top_hand, 1e3)) - 5, n >= R, max(R - n, 0) / 14, (R + F - max(n, R)) / 10, sum(i.name in CORE for i in state.informants) / 2,
                                           (dream(state) / np.log(10) - 5) / 2 if fine else 0.0], np.float32)])


def tidy(a):
    return replace(a, state=sort(a.state)) if {i.name for i in a.state.informants}.issuperset(CORE) else a


class Boom:
    """在娛樂打法之上，讓爆分網路挑買法。"""

    def __init__(self, base, net, z=1.0, top=16):
        self.base, self.net, self.z, self.top = base, net, z, top

    def rate(self, ctx, every, fine):
        return self.net.value(np.stack([boom_features(after_features(ctx, a, ctx.look.power(a.state) if fine else None), ctx, a.state, fine) for a in every]), 1, (1.0,))

    def __call__(self, ctx, state, clues, items, bag, ban=()):
        state = ctx.ready(state)
        old = self.base(ctx, state, clues, items, bag, ban)
        marked = [replace(x, fate=True) if x.kind == "informant" and x.name in CORE else x for x in items]
        every = [tidy(a) for a in plans(ctx, state, clues, marked, bag, ban)]
        if len(every) > self.top:
            every = [every[i] for i in np.argsort(-self.rate(ctx, every, False).mean(0), kind="stable")[:self.top]]
        every = [old, *every]
        return every[choose(self.rate(ctx, every, True), self.z)]


# ---- 給實機程式用 ----
_ready = {}


def style(rival):
    """這位對手用哪一套：(名稱, 打法)。網路檔第一次用到時才讀。設定在 nets\\打法.json。"""
    key = "過關" if rival in SAFE else "爆分"
    if key not in _ready:
        try:
            cfg = json.loads((NETS / "打法.json").read_text(encoding="utf-8"))[key]
            made = Agent(Net(NETS / cfg["base"]["file"], SIZE), cfg["base"]["z"])
            if key == "爆分":
                net = Net(NETS / cfg["boom"]["file"], SIZE + 6)
                if net.worth is None:
                    raise Unable("爆分網路少了計分的資料")
                made = Boom(Fun(made, **cfg["fun"]), net, cfg["boom"]["z"])
            _ready[key] = made
        except Unable:
            raise
        except Exception as e:                                # 檔案不見、壞掉、少了欄位
            raise Unable(f"網路讀不到（{type(e).__name__}：{e}）") from e
    return key, _ready[key]


def pick(ctx, state, clues, items, bag, ban=()):
    """這一批怎麼買：(用哪一套, After)。任何算不出來的情況都丟 Unable。"""
    name, chooser = style(ctx.rival)
    if not sc_brain.supported(state.informants):
        raise Unable("有本機還不會算的知情者")
    if ctx.level not in FINALE:
        raise Unable(f"難度 {ctx.level} 沒有練過")
    if name == "爆分":                                        # 兩張核心訓練時一買就當成不賣
        state = replace(state, informants=tuple(replace(i, fate=True) if i.name in CORE else i for i in state.informants))
    try:
        return name, chooser(ctx, state, clues, [x for x in items if x.kind != "unknown" and (x.name != "溢流" or x.price > 0)], tuple(bag), ban)
    except Exception as e:
        raise Unable(f"{type(e).__name__}：{e}") from e


def blocked(ctx, state, did, items):
    """清單裡第一個「位子已滿還要買」的知情者名稱；沒有回 None。
    訓練時當作滿了也能買狂熱（它自己多一格），遊戲讓不讓買還沒看過，所以實機不這樣買。"""
    own = list(state.informants)
    for what, name, cell in did:
        if what == "sell":
            own.pop(next(k for k, i in enumerate(own) if i.name == name))
        elif what == "buy":
            if len(own) >= sc_sim.room(own, ctx.who["slots"]):
                return name
            own.append(sc_brain.Informant(name, None, next(x.enchant for x in items if x.name == name and x.cell == cell)))
    return None


def fish(hand, state, need):
    """兩張核心都有、而且手上已經有一手能過關時：留著那一手，用剩下的棄牌和出牌去換更大的。其他情況回 None，照原本的出牌判斷。"""
    names = {i.name for i in state.informants}
    if not names.issuperset(CORE) or not 5 <= len(hand) <= 12 or any(c.mark not in (None, "混沌") or c.enchant for c in hand):
        return None
    scores, picks = dict(all_plays(hand, state)), _picks(len(hand), 5)
    totals = np.array([scores[p].total for p in picks])
    if totals.max() < need:
        return None
    top = picks[int(totals.argmax())]
    ranks = [hand[i].rank for i in top if not hand[i].chaos]
    done = len(top) == 5 and all(r in FACE for r in ranks) and len(ranks) == 5
    spare = [i for i, c in enumerate(hand) if i not in top and (c.chaos or c.rank not in FACE)]
    if not done and spare and state.discards_left > (3 if "苦修" in names else 0):
        return sc_brain.Move("discard", tuple(sorted(sorted(spare, key=lambda i: hand[i].rank)[:5])), None, 1.0, "爆分：留著能過關的，繼續湊")
    if state.plays_left > 1 and (not done or "最後一戰" in names):
        rest = set(spare or [i for i in range(len(hand)) if i not in top])
        junk = [(-len(p) if not done else len(p), totals[k], p) for k, p in enumerate(picks) if rest.issuperset(p) and totals[k] < need]
        if junk:
            small = min(junk)[2]
            return sc_brain.Move("play", small, scores[small], 1.0, "爆分：先丟小牌")
    return sc_brain.Move("play", top, scores[top], 1.0, "爆分：打最大")
