"""打完一局：讀牌桌、決定、選牌、核對、出牌；過關後逛商店。
看不懂的畫面一律停下存圖，不猜。進度存在 run/game.json，停下後再執行會接著打。
  sc_play.py [最多幾步] [new]      new 是新的一局，先清空記憶；一步 = 一次出牌、棄牌、購買或換頁"""
import json
import os
import random
import re
import sys
import time
import traceback
import unicodedata
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")        # 要在載入 numpy 之前。開滿執行緒會和遊戲搶 CPU，商店決定會慢好幾十倍；只影響這個程序
import cv2
import yaml

import sc_ask
import sc_boom
import sc_brain
import sc_eyes
import sc_learn
import sc_odd
import sc_rivals
import sc_stage
import sc_table as tb
import game as cgame
from daily_vision import ClickRefused
from game import Stopped
from sc_eyes import HERE
from sc_game import ScarletGame
from sc_ocr import Ocr, OcrError, number
from sc_hand import write
from sc_score import DATA, INFORMANTS, Informant, State, classify, lucky_score, score

SAVE = HERE / "run" / "game.json"              # 這一局的記憶
STUDY = HERE / "experience" / "卡片說明.json"          # 點開看過的說明：{名稱: {text, shot, at}}
ENDS = HERE / "experience" / "盡頭紀錄.jsonl"          # 紅藤盡頭每一手：實際目標分、手牌、知情者順序、算的和遊戲給的分數
SEAL_SEEN = {"振翅": "轉換為毛花色", "結晶": "轉換為花花色", "生息": "轉換為花色"}      # 這三種的花色圖示讀不出來，實機 233 次每次都讀成這樣
STRANGE = HERE / "experience" / "沒看過的商品.json"      # 不認得的商品，DeepSeek 看圖說的內容


class NeedHelp(Exception):
    pass


class GameOver(NeedHelp):
    """這一局打完了。"""


class GameLost(NeedHelp):
    """這一局輸了。"""


class Player:
    def __init__(self, game, eyes, ocr, log_dir, buy=True):
        self.g, self.eyes, self.read, self.dir, self.buy = game, eyes, tb.Reader(ocr), log_dir, buy
        self.informants, self.levels, self.seen, self.round = (), {}, [], 0
        self.wait_score = None                    # 剛出的牌：(出牌前我方分, 算出來的分, 說明)
        self.rounds = 10                          # 這一局共幾輪，看牌桌時更新
        self.last_mine = None                     # 計分動畫中讀到的最後一個我方分（過關頁上沒有分數）
        self.outlook, self.advisor = None, None
        self.stage, self.lessons = {}, ""         # 這一關的難度和效果、給 DeepSeek 的經驗
        self.goal = 0                             # 這一輪的目標分
        self.pending = None                       # 按下購買但還沒核對的商品；停下後續打時先對帳
        self.rerolls = 0                          # 這間店換過幾批
        self.texts, self.history, self.deck_changes = {}, [], []          # 知情者的畫面說明、買過什麼、牌組改動
        self.deck, self.seals = list(sc_brain.DECK), []                   # 現在的整副牌、手上還沒用的印章
        self.plan = None                          # DeepSeek 這間店接著要買的；None 是還沒問過
        self.suspect = False                      # 分數對不起來，下次進商店逐位核對知情者
        self.won = False                          # 看過「結算／紅藤盡頭」二選一才算贏
        self.doomed = False                       # 最後一次出牌也到不了目標：接下來沒看過的畫面就是輸的畫面
        self.using = None                         # 印章按下去了、還沒核對的
        self.risk = []                            # 剛打出、可能被摧毀的獻身牌
        self.mark_seals = bool((yaml.safe_load((HERE / "config.yaml").read_text(encoding="utf-8")) or {}).get("mark_seals"))      # 要不要買獻禮、熄跡
        self.logs = [str(log_dir)]                # 這一局的紀錄在哪幾個資料夾（停下再接著打會換資料夾）
        self.full = 4                             # 這一輪開始時有幾次出牌
        self.again = False                        # 沒點成的購買已經再試過一次
        self.want, self.selling = None, None                              # 賣掉舊知情者後要買的；正在賣第幾位
        self.all_targets = yaml.safe_load((HERE / "stages.yaml").read_text(encoding="utf-8"))["targets"]
        self.base = dict(self.START)              # 沒有知情者時的手牌數、出牌、棄牌次數；第 1 回合從畫面讀
        self.left_shop = False                    # 剛按「下一回合」，還沒讀到新回合
        self.dropped = None                       # 剛按下的棄牌：[回合, 棄牌次數, 棄之前的累積值]
        self.page, self.shop_img = None, None     # 上一次記下的商店是第幾回合第幾批；核對時的畫面
        self.hint = None                          # 這一手推算出來的 (回合, 總回合)，重讀時直接用
        self.misses = {}                          # 這一局哪位知情者賣不成幾次
        self.goals = {}                           # 這一局看過的目標分：{"回合": 分數}
        self.load()

    net = False                                   # 商店用爆分網路（sc_boom.py）；sc_loop.py 照設定打開
    endless = False                               # 過關後要不要接著打紅藤盡頭
    tail = 0                                      # 正規有幾輪；大於 0 就是已經過關、在盡頭裡
    knocks = 0                                    # 連續按了幾次「紅藤盡頭」
    top_hand = 0                                  # 這一局單手最高分
    lagers = twos = 0                             # 喝過幾瓶拉格、打過幾次雙發（有偏愛之冠時）
    todo = None                                   # 網路決定的這一批買法：{at: [回合, 第幾批], steps: [[做什麼, 名稱, 第幾格]], end, tries, shelf: 架上應該剩哪些}
    going = None                                  # 正要按「更換」或「下一回合」：{what, clues, owned, price, shelf, rerolls}，停在這裡再啟動就接著做
    murky = False                                 # 這一局有哪一手的實際分數沒讀到：結算頁的最高分就分不出是哪一手
    last_play = None                              # 剛出的那一手，等分數出來記進盡頭紀錄
    old_plan = False                              # 清單是從存檔讀回來的，還沒和畫面上的商品對過
    skip_net = None                               # 這一批網路算不出來，改用舊打法：[回合, 第幾批]
    look150 = None                                # 網路用的試算手牌
    mute = None                                   # DeepSeek 沒回答的那一批商品：[第幾回合, 換過幾次]
    poke = None                                   # 實機試驗用：每次出牌後呼叫一次
    idle = 0                                      # 盡頭裡達標後還停在牌桌幾次
    sealed = {}                                   # 問過 DeepSeek 的印章說明
    START = {"hand": 8, "plays": 4, "discards": 4, "seen": False}

    # ---- 紀錄 ----
    def say(self, text, **data):
        print(time.strftime("%H:%M:%S"), text, flush=True)
        with open(self.dir / "play.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.strftime("%H:%M:%S"), "t": round(time.time(), 2), "text": text, **data}, ensure_ascii=False) + "\n")

    def park(self):
        """滑鼠讓開，不擋到要讀的東西。已經在空白的地方就不動，否則就近隨機找一處空白。"""
        at = getattr(self.g, "cursor", None)
        if rect := tb.parking(at() if at else None):
            self.g.order("move", rect=rect)

    def shot(self, name, img=None):
        path = self.dir / f"{time.strftime('%H%M%S')}_{name}.png"
        sc_eyes.save_pic(path, self.g.grab() if img is None else img)
        return path

    def load(self):
        if SAVE.exists():
            d = json.loads(SAVE.read_text(encoding="utf-8"))
            self.informants = tuple(Informant(*i) for i in d["informants"])
            self.base, self.left_shop, self.dropped, self.goals = {**self.base, **d.get("base", {})}, d.get("left_shop", False), d.get("dropped"), d.get("goals", {})
            self.levels, self.round, self.page = d["levels"], d["round"], d.get("page")
            self.seen = [card_of(c) for c in d["seen"]]
            self.deck = [card_of(c) for c in d["deck"]] if d.get("deck") else self.deck
            self.seals, self.want, self.selling, self.risk = d.get("seals", []), d.get("want"), d.get("selling"), d.get("risk", [])
            self.rerolls, self.won, self.doomed = d.get("rerolls", 0), d.get("won", False), d.get("doomed", False)
            self.wait_score, self.using, self.suspect = d.get("wait_score"), d.get("using"), d.get("suspect", False)
            self.full = d.get("full", 4)
            self.logs = [l for l in d.get("logs", []) if l != str(self.dir)] + [str(self.dir)]
            self.texts, self.history, self.deck_changes = d.get("texts", {}), d.get("history", []), d.get("deck_changes", [])
            self.rounds, self.pending, self.stage = d.get("rounds", self.rounds), d.get("pending"), d.get("stage", {})
            self.tail, self.top_hand, self.lagers, self.twos = (d.get(k, 0) for k in ("tail", "top_hand", "lagers", "twos"))
            self.todo, self.last_play = d.get("todo"), d.get("last_play")
            self.going, self.murky = d.get("going"), d.get("murky", d["round"] > 1 or bool(d.get("wait_score")))      # 舊存檔打到一半：不知道之前有沒有漏讀
            self.plan, self.skip_net = d.get("plan"), d.get("skip_net")
            self.old_plan = self.plan is not None
            self.learn()

    def new_game(self):
        """新的一局：記憶從空的開始，舊的留一份在紀錄資料夾。"""
        if SAVE.exists():
            (self.dir / f"game_{time.strftime('%H%M%S')}.json").write_text(SAVE.read_text(encoding="utf-8"), encoding="utf-8")
        self.informants, self.levels, self.seen, self.round, self.wait_score = (), {}, [], 0, None
        self.texts, self.history, self.deck_changes, self.pending = {}, [], [], None
        self.deck, self.seals, self.want, self.selling, self.outlook, self.risk = list(sc_brain.DECK), [], None, None, None, []
        self.using, self.logs, self.again = None, [str(self.dir)], False
        self.won, self.doomed, self.plan, self.suspect, self.rerolls = False, False, None, False, 0
        self.stage, self.goal, self.last_mine = sc_stage.load(), 0, None
        self.deck = list(sc_rivals.deck(self.rival))
        who = sc_rivals.get(self.rival)
        less = any("棄牌次數-1" in e.replace(" ", "") for e in self.stage.get("effects", []))
        self.base = {"hand": who["hand"], "plays": who["plays"], "discards": who["discards"] - less, "seen": False}
        self.left_shop, self.dropped, self.goals, self.hint, self.misses, self.page = False, None, {}, None, {}, None
        self.murky, self.going = False, None
        self.mute = self.todo = self.last_play = self.skip_net = self.look150 = None
        self.tail = self.knocks = self.top_hand = self.lagers = self.twos = 0
        self.rounds = self.stage.get("rounds") or self.rounds
        self.learn()
        self.save()
        self.say("新的一局，記憶已清空", stage=self.stage)

    def learn(self):
        self.lessons = "；".join(sc_learn.lessons(sc_learn.games(), self.rounds))

    def remember(self, won):
        """打完一局：整理成經驗存起來。整理失敗不影響後面領獎。"""
        try:
            lines = []
            for folder in self.logs:
                path = Path(folder) / "play.jsonl"
                if path.exists():
                    lines += [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
            sc_learn.add(sc_learn.last_game(lines), won, self.stage.get("title", ""))
            self.say("這一局已整理進經驗")
        except Exception as e:
            self.say(f"整理經驗失敗（{type(e).__name__}：{e}），略過")

    def save(self):
        write(SAVE, {
            "tail": self.tail, "top_hand": self.top_hand, "lagers": self.lagers, "twos": self.twos, "todo": self.todo, "last_play": self.last_play, "going": self.going, "murky": self.murky, "plan": self.plan, "skip_net": self.skip_net,
            "informants": [[i.name, i.stack, i.enchant, i.fate] for i in self.informants], "base": self.base, "left_shop": self.left_shop, "page": self.page, "dropped": self.dropped, "goals": self.goals, "levels": self.levels, "round": self.round,
            "seen": [text(c) for c in self.seen], "wait_score": self.wait_score, "rounds": self.rounds,
            "texts": self.texts, "history": self.history, "deck_changes": self.deck_changes, "pending": self.pending, "stage": self.stage,
            "deck": [text(c) for c in self.deck], "seals": self.seals, "want": self.want, "selling": self.selling, "rerolls": self.rerolls, "won": self.won, "doomed": self.doomed, "using": self.using, "risk": self.risk, "suspect": self.suspect, "logs": self.logs, "full": self.full})

    @property
    def rival(self):
        """這一局對手的名字；選難度時沒記到就是紅薔薇。"""
        return self.stage.get("rival", sc_rivals.FIRST)

    @property
    def targets(self):
        """各輪目標分：依畫面讀到的難度和總輪數找。"""
        m = re.search(r"難度(VIII|VII|VI|IV|V|III|II|I|[Ⅰ-Ⅷ])", self.stage.get("title", "").replace(" ", ""))
        name = unicodedata.normalize("NFKC", m[1]) if m else ""
        no = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8}.get(name)
        tiers = sc_rivals.get(self.rival)["tiers"]
        want, rounds = self.all_targets.get(tiers[no - 1], []) if no and no <= len(tiers) else [], self.tail or self.rounds
        if len(want) != rounds:                               # 難度沒讀到：挑和看過的目標分合得來的，都合就用最高的
            same = [v for v in self.all_targets.values() if len(v) == rounds]
            fit = [v for v in same if all(v[int(r) - 1] == g for r, g in self.goals.items() if int(r) <= len(v))]
            want = max(fit or same, key=sum, default=[])
        out = [self.goals.get(str(r), v) for r, v in enumerate(want, 1)]
        return sc_boom.finale(self.level, out, {int(r): g for r, g in self.goals.items() if int(r) > self.tail}) if self.tail and out else out

    @property
    def level(self):
        """難度表的第幾號（1～8）；不知道回 0。五位對手的 I～III 是 6～8。"""
        rounds = self.tail or self.rounds
        tiers, tier = sc_rivals.get(self.rival)["tiers"], self.stage.get("tier")
        if tier and tier <= len(tiers) and len(self.all_targets.get(tiers[tier - 1], [])) == rounds:
            return tiers[tier - 1]
        name = unicodedata.normalize("NFKC", self.stage.get("title", "").replace(" ", ""))
        m = re.search(r"難度(VIII|VII|VI|IV|V|III|II|I)", name)
        no = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII").index(m[1]) if m else 99
        return tiers[no] if no < len(tiers) and len(self.all_targets.get(tiers[no], [])) == rounds else 0

    def past(self, t):
        """盡頭的回合數接在正規後面算。畫面怎麼寫還沒看過：繼續往上數（13/12）、重新數（1/8）、只有一個數字都接得住。"""
        if not self.tail:
            return t
        a, b = t.round, t.rounds
        if a == 1 and not t.owned and not t.mine and self.informants:                         # 其實是新的一局
            self.tail = 0
            return t
        whole = self.tail + len(sc_boom.FINALE.get(self.level, ()))
        no = a if a > self.tail else self.tail + a
        if self.round and no not in (self.round, self.round + 1):
            self.shot("endless_round")
            raise NeedHelp(f"盡頭的回合數讀到 {a}/{b}，和上一次的第 {self.round} 輪接不起來")
        return sc_brain.replace(t, round=no, rounds=max(no, whole, b if a > self.tail else self.tail + b))

    # ---- 看 ----
    def look(self, reader, tries=24, gap=0.15):
        """同一個讀數連續兩次一樣才採用。"""
        last, why = None, ""
        for _ in range(tries):
            img = self.g.grab()
            try:
                now = reader(img)
            except tb.Unreadable as e:
                now, why = None, str(e)
            if now is not None and now == last:
                return now, img
            last = now
            self.g.sleep(gap)
        raise NeedHelp(f"看不清楚：{why or '讀數一直在變'}")

    def phase(self, wait=30):
        """等到認得的畫面，而且連續兩次一樣。"""
        end, last, since = time.monotonic() + wait, None, 0
        while time.monotonic() < end:
            if self.g.ready():
                now = self.eyes.phase(self.g.grab())
                if now != last:
                    last, since = now, time.monotonic()
                elif now and (now != "continue" or time.monotonic() - since > 2.5):      # 過關頁剛出來時會先像「其他要點空白的頁」半秒
                    return now
            self.g.sleep(0.2)
        raise NeedHelp("等不到認得的畫面")

    def spot(self, name):
        """這個按鈕在畫面上的位置；找不到就停。"""
        for _ in range(8):
            img = self.g.grab()
            hit = self.eyes.find(img, name, 0.6) if name == "tb_continue" else None      # 已經先認出是過關或回合頁；字疊在淺色背景上只有 0.7 多
            rect = hit.rect if hit else self.eyes.button(img, name)
            if rect:
                return rect
            self.g.sleep(0.4)
        raise NeedHelp(f"找不到按鈕 {name}")

    def press(self, name):
        """在畫面上找到這個按鈕才按。"""
        self.g.tap(self.spot(name))

    def until(self, reader, good, seconds=3.0):
        """等讀數連續兩次一樣而且符合 good；時間到就回傳最後的讀數，由呼叫的人判斷。"""
        end, last = time.monotonic() + seconds, None
        while True:
            img = self.g.grab()
            now = reader(img)
            if now is not None and now == last and good(now) or time.monotonic() > end:
                return now, img
            last = now
            self.g.sleep(0.12)

    def state(self, t=None):
        plays, discards = (t.plays, t.discards) if t else (max(1, self.base[k] + sc_brain.rule(self.informants, k)) for k in ("plays", "discards"))
        return State(self.informants, self.levels, plays, discards, dict(Counter(c.mark for c in self.deck if c.mark)),
                     max(0, len(sc_rivals.deck(self.rival)) - len(self.deck)))

    def known(self, hand):
        """畫面上認不出印記，照牌組記憶補上。同樣的牌有的蓋了、有的沒蓋，就當作沒蓋。"""
        marks = {}
        for c in self.deck:
            marks.setdefault(bare(c), set()).add(c.mark)
        return tuple(sc_brain.replace(c, mark=m) if not c.mark and len(marks.get(c, ())) == 1 and (m := next(iter(marks[c]))) in sc_brain.MARK_NO else c for c in hand)

    def survived(self, img):
        """上一手打出獻身牌之後，看整副牌少了幾張，知道有沒有被摧毀。讀不到就下次再看。"""
        if not self.risk or (total := self.read.deck_total(img)) is None:
            return
        cards, gone = [card_of(c) for c in self.risk], len(self.deck) - total
        self.risk = []
        if not 0 <= gone <= len(cards):
            self.say(f"整副牌畫面是 {total} 張、紀錄是 {len(self.deck)} 張，對不起來，先不改")
            return self.save()
        for c in cards[:gone]:
            self.deck.remove(c)
            self.deck_changes.append(f"第 {self.round} 輪：{c} 的獻身印記發動，被摧毀")
        self.say(f"打出獻身牌 {'、'.join(map(str, cards))}：" + (f"摧毀了 {gone} 張" if gone else "沒有被摧毀"))
        if gone:
            self.outlook = None
            self.happen("destroy", gone)
            self.happen("destroy_face", sum(11 <= c.rank <= 13 for c in cards[:gone]))
        self.save()

    def happen(self, what, count=1):
        """出牌以外的事讓知情者成長（用印章、摧毀牌、棄人物牌……）。"""
        self.informants = sc_brain.happen(self.informants, what, count)

    def see_table(self):
        """讀牌桌。只有回合數一直讀不到時，用上一次的回合和目前進度推算，並寫進紀錄。"""
        self.read.endless = bool(self.tail)                   # 只有在盡頭才放寬回合數的讀法
        if self.hint:
            t, img = self.look(lambda im: self.read.table(im, self.hint))
            return self.past(t), img
        try:
            t, img = self.look(self.read.table)
            return self.past(t), img
        except NeedHelp as e:
            if not re.fullmatch("看不清楚：讀不到 round「[^」]*」", str(e)):
                raise
            why = str(e)
        new = self.left_shop or not self.round
        guess = self.round + new, self.rounds
        if guess[0] > self.rounds or self.tail:               # 盡頭的回合數不能猜：目標分沒有可靠的表可以核對
            raise NeedHelp(why)
        t, img = self.look(lambda im: self.read.table(im, guess))
        if new and t.mine:                                    # 新回合一開始我方一定是 0 分，不是就不敢猜
            raise NeedHelp(f"{why}，也推算不出是第幾回合")
        known = self.goals.get(str(t.round)) or (self.targets[t.round - 1] if len(self.targets) >= t.round else 0)
        if known and known != t.target:
            raise NeedHelp(f"{why}，推算是第 {t.round} 回合，但目標分 {t.target} 和 {known} 對不起來")
        self.hint = guess
        self.say(f"回合數讀不到，照進度推算是第 {t.round}/{t.rounds} 回合（目標 {t.target}）", guessed_round=t.round)
        self.shot("round_guess", img)
        return t, img

    def expected(self):
        """剛出的這手之後，我方分可能是多少：照算的，和幸運之冠剛好升級的。"""
        w = self.wait_score
        return {w[0] + v for v in (w[1], w[8] if len(w) > 8 else None) if v is not None} if w else set()

    def steady(self, t):
        """計分動畫會先跳出一半的數字（4484 讀成 44）：和算的不同時，要連續四次一樣才採用。"""
        same, hope = 0, self.expected()
        if not hope or t.mine in hope:
            return t
        first = t.mine
        for _ in range(14):
            self.g.sleep(0.35)
            again, _ = self.see_table()
            same = same + 1 if again.mine == t.mine else 0
            t = again
            if t.mine in hope or same >= 3 and t.mine >= self.wait_score[0]:
                break
        if t.mine != first:
            self.say(f"我方分先讀到 {first}，等數字穩定後是 {t.mine}")
        return t

    def lost(self):
        """認不得的畫面是不是輸了：最後一手算過到不了目標，或畫面上寫著失敗。"""
        if self.won:
            return False
        img = self.g.grab()
        if not self.doomed and not self.failed(img):
            return False
        self.shot("lost", img)
        self.check_score(self.last_mine, True)
        if self.history or self.round:
            if self.tail:
                self.say(f"紅藤盡頭停在第 {self.round} 輪（正規 {self.tail} 輪），單手最高 {self.top_hand}")
            self.remember(bool(self.tail))
            self.history, self.round = [], 0
        self.won = bool(self.tail)
        self.save()
        return True

    def ended(self):
        """打完了：進過盡頭的算贏，沒有的算輸。"""
        return GameOver("紅藤盡頭打完了，正規已經過關") if self.tail else GameLost("這一局輸了")

    def failed(self, img):
        """畫面上寫著「競祕失敗」。整頁辨識會漏掉或讀成「兢敗」，所以標題再放大單獨讀一次。"""
        words = "".join(l[4] for l in self.read.ocr.lines(img, 1.0)).replace(" ", "")
        title = getattr(self.eyes, "title", None)
        return bool(sc_eyes.LOST.search(words) or title and sc_eyes.LOST.search(title(img, self.read.ocr)))

    # ---- 動作 ----
    def step(self):
        try:
            what = self.phase(15)
        except NeedHelp:
            if self.lost():
                raise self.ended() from None
            # 等了 15 秒還是認不得，也不是輸了：照突發情況處理
            self.advisor = self.advisor or sc_ask.Advisor(self.say)
            if not sc_odd.handle(self, self.advisor.odd):
                raise NeedHelp("沒看過的畫面，DeepSeek 也不確定") from None
            self.save()
            return
        if self.last_mine is not None and self.last_mine < self.goal:
            self.last_mine = None                             # 過關了分數卻不到目標：只讀到動畫中的一半，不算
        if self.going and what in ("round", "win", "table", "choice", "final"):              # 已經不在商店：上次按的「下一回合」有成功
            if self.going["what"] == "leave":
                self.gone()
            self.going = None
        if what == "choice":
            self.check_score(self.last_mine)
            self.won, self.doomed = True, False
            self.shot("choice")
            if self.endless and self.knocks < 3 and self.level in sc_boom.FINALE:
                if not self.tail:
                    self.tail = self.round or self.rounds
                self.knocks += 1
                self.say(f"正規 {self.tail} 輪打贏了，選「紅藤盡頭」接著打")
                self.save()
                self.press("tb_endless")
                self.g.sleep(2.0)
                return
            self.say("打贏了，選「結算」")
            self.press("tb_settle")
            self.g.sleep(2.0)
        elif what == "final":
            self.check_score(self.last_mine, True)
            self.shot("final")
            self.won = self.won or bool(self.tail)            # 進過盡頭就是正規已經贏了
            if not self.won and self.stage.get("endless") is False and self.round >= self.rounds and not self.doomed and not self.failed(self.g.grab()):
                self.won = True                               # 這一關沒有「紅藤盡頭」，打贏不會出現二選一
                self.say("這一關沒有紅藤盡頭，最後一回合過了就是贏")
            if not self.won:
                raise NeedHelp("整局結束，但沒看到過「結算」，不確定是不是贏了")
            if self.history or self.round:                    # 只整理一次
                self.remember(True)
                self.history, self.round = [], 0
                self.save()
            raise GameOver("整局打贏，停在結算畫面，領獎由人決定")
        elif what in ("round", "win"):
            self.doomed = False
            if what == "win":
                if self.wait_score and len(self.wait_score) > 7:      # 過關時才成長的知情者
                    self.informants = sc_brain.round_end(self.informants, *self.wait_score[6:8])
                self.check_score(self.last_mine)
                self.shot("win")
            else:
                self.seen = []
            self.press("tb_continue")
            self.g.sleep(0.2)
        elif what == "table":
            self.turn()
        elif what == "shop":
            self.shop()
        else:
            if self.lost():
                raise self.ended()
            if self.tail and self.won and self.knocks:        # 剛選「紅藤盡頭」，還沒看到牌桌：可能有一頁說明要點掉
                self.shot("endless_page")
                self.knocks += 1
                if self.knocks > 6:
                    raise NeedHelp("進紅藤盡頭的頁面點不掉")
                self.press("tb_continue")
                self.g.sleep(1.0)
                return
            raise NeedHelp("沒看過的頁面")
        self.save()

    def mine(self, img):
        return self.read.points(img)["mine"]

    def page_best(self, want):
        """最後一手直接跳到結算頁時，用那一頁的「最高傳聞價值」當這一手的實際分數。
        那是整局的最高分，所以只有這一手算出來比之前每一手都高、而且之前每一手都讀到過，才分得出是這一手；不然回 None。"""
        if self.murky or want <= self.top_hand:
            return None
        best, _ = self.until(self.read.best, lambda v: True)
        return best if best and best > self.top_hand and best == self.read.best(self.g.grab()) else None      # 時間到才回來的可能還在跳動，再讀一次

    def check_score(self, mine, page=False):
        """核對剛出的那一手。page：現在停在結算頁。"""
        if not self.wait_score:
            return
        before, want, how = self.wait_score[:3]
        up, hand = self.wait_score[8:10] if len(self.wait_score) > 9 else (None, None)
        self.wait_score = None
        got = None if mine is None else mine - before
        if got is None and page and (got := self.page_best(want)) is not None:
            how += "（看結算頁的最高分）"
        if up is not None and got == up != want:
            self.levels = {**self.levels, hand: self.levels.get(hand, 1) + 1}
            self.say(f"幸運之冠發動：{hand} 升到 {self.levels[hand]} 級")
            want = up
        ok = got == want
        self.top_hand, self.murky = max(self.top_hand, want if got is None else got), self.murky or got is None
        if self.last_play:
            row, self.last_play = {**self.last_play, "got": got, "ok": ok, "at": time.strftime("%Y-%m-%d %H:%M:%S")}, None
            try:
                ENDS.parent.mkdir(parents=True, exist_ok=True)
                with open(ENDS, "a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
            except OSError as e:
                self.say(f"盡頭紀錄寫不進去（{type(e).__name__}），略過")
        self.say(f"計分核對：{how}，算 {want}、實際 {got}　{'一致' if ok else '沒讀到' if got is None else '★不一致'}", want=want, got=got, ok=ok)
        if not ok:
            self.shot("score_diff")
            self.suspect = got is not None

    def undo_play(self, t):
        """上次停在按「出牌」之前：這手其實沒出，累積值要還原。"""
        if self.wait_score and len(self.wait_score) > 3 and self.wait_score[3:5] == [t.round, t.plays]:
            self.informants = tuple(sc_brain.replace(i, stack=n) for i, n in zip(self.informants, self.wait_score[5]))
            self.wait_score = None
            self.say("上一手沒有真的出牌，累積值已還原")
        if self.dropped:
            if self.dropped[:2] == [t.round, t.discards]:         # 停在按「棄牌」之前
                self.informants = tuple(sc_brain.replace(i, stack=n) for i, n in zip(self.informants, self.dropped[2]))
            self.dropped = None

    def settle(self, clues, owned):
        """核對上次按下的購買有沒有成功，成功才記進記憶。回傳有沒有買到；沒有待核對的就回 None。"""
        if not self.pending:
            return None
        d, before, had = self.pending["item"], self.pending["clues"], self.pending["owned"]
        pick = tb.Item(*d)
        if clues == before and owned == had:
            self.pending = None
            self.save()
            return False
        if clues != before - pick.price or owned != had + (pick.kind == "informant"):
            raise NeedHelp(f"買 {pick.name} 之後對不起來：線索 {before}→{clues}，知情者 {had}→{owned}")
        self.history.append(f"第 {self.round} 輪後花 {pick.price} 買 {pick.name}" + (f"（附魔 {pick.enchant}）" if pick.enchant else "") + ("（宿命，不能賣）" if pick.fate else "") + f"：{pick.text}")
        if pick.kind == "informant":
            self.texts[pick.name] = (INFORMANTS[pick.name].get("text", "") + "｜畫面：" + pick.text)       # 文字辨識會漏字，兩個都留
            self.informants = (*self.informants, tb.owned_informant(pick))
        elif pick.kind == "seal":
            self.seals.append(pick.name)
        else:
            hand = DATA["lagers"][pick.name]
            self.levels = {**self.levels, hand: self.levels.get(hand, 1) + 1}
            self.lagers += 1
        self.pending = None
        self.step_done(pick.name)
        self.save()
        return True

    def step_done(self, name):
        """清單上的這一步做成了，劃掉。"""
        if self.todo and self.todo["steps"] and self.todo["steps"][0][1] == name:
            what, _, cell = self.todo["steps"].pop(0)
            if what != "sell" and "shelf" in self.todo:
                self.todo["shelf"] = [x for x in self.todo["shelf"] if x[0] != cell]

    def fast(self):
        """倍速是 1.0x 就切到 2.0x；認不清楚就不動。"""
        one, two = (self.eyes.find(self.g.grab(), n, 0.1) for n in ("tb_speed1", "tb_speed2"))
        if one and one.score > 0.9 and one.score > (two.score if two else 0) + 0.03:
            self.say("切到 2.0 倍速")
            self.g.tap(one.rect)
            self.g.sleep(0.4)

    def shop_at(self, want):
        """等商店線索變成 want（動畫跑完），最多約 8 秒；回傳最後的讀數。"""
        for _ in range(12):
            got, self.shop_img = self.look(self.read.shop)
            if got[0] == want:
                break
            self.g.sleep(0.2)
        return got

    def open_seal(self, rect):
        """點開手上的印章，按「使用」。"""
        for _ in range(3):
            self.g.tap(rect)
            self.g.sleep(0.6)
            if self.eyes.button(self.g.grab(), "tb_use"):
                return self.press("tb_use")
        raise NeedHelp("點了印章沒有出現「使用」")

    def flood(self, clues):
        """在商店用掉「溢流」，核對線索有加倍。"""
        self.using = {"name": "溢流", "clues": clues}
        self.save()
        self.open_seal((1590, 330, 36, 60))
        self.g.sleep(0.6)
        self.park()
        now, *_ = self.shop_at(clues + min(clues, 20))
        if now <= clues:
            raise NeedHelp(f"用了溢流，線索還是 {now}")
        self.flooded(clues, now)

    def flooded(self, clues, now):
        self.seals.remove("溢流")
        self.using = None
        self.happen("seal")
        self.history.append(f"第 {self.round} 輪後用溢流，線索 {clues}→{now}")
        self.say(f"用溢流：線索 {clues} → {now}")
        self.save()

    def mark_want(self, name, t):
        """獻禮、熄跡要蓋哪一張；沒有適合的回空的。"""
        self.outlook = self.outlook or self.new_outlook()
        return sc_brain.mark_target(name, t.hand, self.state(t), self.outlook, self.deck, max(0, t.rounds - t.round))

    def new_outlook(self):
        return sc_brain.Outlook(hand_size=self.base["hand"], discards=self.base["discards"], plays=self.base["plays"], deck=tuple(self.deck))

    def stamp(self, t):
        """在牌桌上蓋印章：選牌、核對、確定，再核對手牌有照預期改變。"""
        name = self.seals[0]
        mark = sc_brain.MARK_SEALS.get(name)
        want = self.mark_want(name, t) if mark else sc_brain.seal_targets(name, t.hand)
        after = [(sc_brain.replace(c, mark=mark) if mark else sc_brain.after_seal(name, c)) if i in want else c for i, c in enumerate(t.hand)]
        self.say(f"用印章 {name}：蓋在 {'、'.join(str(t.hand[i]) for i in want)}")
        self.open_seal((1590, 240, 36, 60))
        self.g.sleep(0.9)
        for i in want:
            self.tap_card(i, t.hand, tb.SEAL_UP)
            self.g.sleep(random.uniform(0.12, 0.4))
        self.park()
        self.g.sleep(0.5)
        picked, img = self.look(lambda im: self.read.selected(im, len(t.hand), tb.SEAL_UP))
        if picked != want:
            raise NeedHelp(f"蓋印章選到的牌不對：要 {list(want)}，畫面是 {list(picked)}")
        self.shot("stamp", img)
        self.using = {"name": name, "want": list(want), "hand": [text(c) for c in t.hand], "after": [c and text(c) for c in after]}
        self.save()
        self.press("tb_ok")
        self.g.sleep(1.5)
        self.park()
        self.phase(12)
        now, img = self.look(self.read.table)
        self.shot("stamped", img)
        self.stamped(now.hand)

    def stamped(self, now):
        """核對手牌照預期改變了，才改牌組記憶。上次停在按下去之後的，也從這裡補。"""
        u = self.using
        left, mark = [text(bare(c)) for c in now], u["name"] in sc_brain.MARK_SEALS
        if self.look(self.read.seals_left)[0] if mark else sorted(left) == sorted(text(bare(card_of(c))) for c in u["hand"]):       # 沒蓋成；印記看不出來，改看印章還在不在
            self.using = None
            return self.save()
        for c in u["after"]:
            if c:
                c = text(bare(card_of(c)))
                if c not in left:
                    raise NeedHelp(f"蓋完 {u['name']} 後手牌和預期不同：少了 {c}")
                left.remove(c)
        if len(left) > sum(c is None for c in u["after"]):
            raise NeedHelp(f"蓋完 {u['name']} 後手牌和預期不同：多了 {left}")
        pairs = [(card_of(u["hand"][i]), u["after"][i] and card_of(u["after"][i])) for i in u["want"]]
        for old, new in pairs:
            if old in self.deck:
                self.deck.remove(old)
            if new:
                self.deck.append(new)
        self.seals.remove(u["name"])
        self.using, self.outlook = None, None                 # 牌組變了，重新模擬
        gone = [old for old, new in pairs if not new]
        self.happen("seal")
        self.happen("destroy", len(gone))
        self.happen("destroy_face", sum(11 <= c.rank <= 13 and not c.chaos for c in gone))
        self.deck_changes.append(f"第 {self.round} 輪用 {u['name']}：" + "、".join(f"{old}→{new or '摧毀'}" for old, new in pairs))
        self.save()

    def snapshot(self, t, m):
        """這一手決定時的完整局面，給之後訓練用。結果看下一筆：出牌的有「計分核對」，棄牌的看下一手的手牌。"""
        return {"title": self.stage.get("title", ""), "rival": self.rival, "round": t.round, "rounds": t.rounds, "mine": t.mine, "target": t.target,
                "plays": t.plays, "discards": t.discards, "clues": t.clues, "hand": [text(c) for c in t.hand], "pick": list(m.cards), "kind": m.kind,
                "chance": round(float(m.chance), 4), "why": m.why, "type": m.score.hand if m.score else None, "seals": list(self.seals), "levels": dict(self.levels),
                "informants": [[i.name, i.stack, i.enchant, i.fate] for i in self.informants], "seen": [text(c) for c in self.seen], "deck": [text(c) for c in self.deck]}

    def tap_card(self, i, hand, dy=0):
        """點一張手牌。"""
        n = len(hand)
        rect = tb.slot(i, n, dy, getattr(self.read, "lefts", tb.lefts)(n))
        if hand[i].chaos:
            return self.g.tap(rect, flow=True)
        self.g.tap(rect)

    def sold(self, clues, owned):
        """核對上次按下的出售有沒有成功；有才從記憶拿掉。"""
        if not self.selling:
            return
        j, before, had = self.selling
        self.selling = None
        if owned == had:                                      # 按了沒賣掉：手沒點，或「出售」是暗的（宿命）
            return self.missed(j, "按了「出售」人還在")
        if owned != had - 1 or not before < clues <= before + 10:
            raise NeedHelp(f"賣知情者之後對不起來：線索 {before}→{clues}，知情者 {had}→{owned}")
        old = self.informants[j]
        self.informants = self.informants[:j] + self.informants[j + 1:]
        self.history.append(f"第 {self.round} 輪後賣掉 {old.name}，得 {clues - before}")
        self.say(f"賣掉 {old.name}：線索 {before} → {clues}")
        self.step_done(old.name)
        self.save()

    def audit(self, owned):
        """逐位點開知情者讀名字，和記憶不同就以畫面為準。"""
        self.suspect, seen = False, []
        for j in range(owned):
            self.g.tap(tb.owned_rect(j, owned))
            self.g.sleep(0.6)
            names = []
            for _ in range(2):
                img = self.g.grab()
                hit = self.eyes.button(img, "tb_sell")
                names.append(self.read.owned_name(img, hit, 0.99) if hit else "")
                self.g.sleep(0.2)
            seen.append(names[0] if names[0] == names[1] else "")            # 一個字都不能差，而且兩次一樣
        self.g.tap(tb.parking())                                 # 點旁邊空的地方收起說明框
        self.g.sleep(0.6)
        self.park()
        if self.eyes.button(self.g.grab(), "tb_sell"):
            raise NeedHelp("核對知情者後說明框沒有收起來")
        if not all(seen):
            return self.say("核對知情者：有的名字讀不到，記憶不改")
        old = {i.name: i for i in self.informants}
        if seen == [i.name for i in self.informants]:
            return self.say("核對知情者：和記憶一致")
        self.informants = tuple(old.get(n) or Informant.fresh(n) for n in seen)
        self.outlook = None
        self.say(f"核對知情者：記憶不對，改成 {'、'.join(seen)}")
        self.save()

    def sell(self, j, clues, owned, want):
        rect = tb.owned_rect(j, owned)
        self.g.tap(rect)
        self.g.sleep(0.6)
        img = self.g.grab()
        hit = self.eyes.button(img, "tb_sell")
        if not hit or abs(hit[1] + hit[3] / 2 - rect[1] - 12) > 25:
            return self.unsold(j, "沒有出現「出售」")
        name = self.read.owned_name(img, hit)                 # 名字對了才賣，賣錯救不回來
        if not name:
            return self.unsold(j, "讀不到名稱")
        if name != self.informants[j].name:
            self.shot("sell_wrong", img)
            raise NeedHelp(f"要賣 {self.informants[j].name}，點開的卻是「{name or '讀不到'}」，沒有賣")
        self.shot("sell", img)
        self.selling, self.want = [j, clues, owned], want
        self.save()
        self.press("tb_sell")
        self.g.sleep(1.0)
        self.park()
        for _ in range(6):
            after, img = self.look(self.read.shop)
            now, count = after[:2]
            if count != owned:
                break
            self.g.sleep(0.4)
        self.sold(now, count)
        return after, img

    def unsold(self, j, why):
        """這次賣不成：收起說明框。"""
        self.missed(j, why)
        self.g.tap(tb.parking())
        self.g.sleep(0.6)
        self.park()

    def missed(self, j, why):
        """賣不成先再試；同一位三次都不成，就當成宿命（不能賣），不要整局卡在這裡。"""
        name = self.informants[j].name
        self.misses[name] = self.misses.get(name, 0) + 1
        self.want = None
        if self.misses[name] >= 3:
            self.informants = tuple(sc_brain.replace(x, fate=True) if k == j else x for k, x in enumerate(self.informants))
        self.say(f"{name} 沒有賣成（{why}），" + ("三次都一樣，當成不能賣" if self.misses[name] >= 3 else "等一下再試"))
        self.save()

    def sane(self, t):
        """目標分讀低最傷（以為過關就出弱牌）：和上一輪、難度表對不起來時重讀，還是比上一輪低就停。"""
        table = self.targets[t.round - 1] if t.round <= len(self.targets) else 0
        before = self.goal if t.round >= self.round else 0

        low = 0.5 if self.tail else 1                         # 盡頭的目標分會變少一點（查到的難度 VIII 是 12 萬之後 11 萬）

        def odd(v):
            return v < 100 or v < before * low or before and v > 8 * before
        if not odd(t.target) and t.target == (table or t.target):
            return t
        for _ in range(3):
            self.g.sleep(0.4)
            again, _ = self.see_table()
            if again.target != t.target:
                raise NeedHelp(f"目標分每次讀都不同：{t.target}、{again.target}")
        if odd(t.target):
            self.shot("target_odd")
            raise NeedHelp(f"第 {t.round} 輪的目標分讀到 {t.target}，上一次是 {before}，不合理")
        if self.tail and str(table) != str(t.target) and str(table).endswith(str(t.target)):
            self.say(f"第 {t.round} 輪目標分讀到 {t.target}，像是 {table} 漏了前面的字，先照 {table} 打")
            self.shot("target_odd")
            return sc_brain.replace(t, target=table)
        far = max(t.target, table) >= 2 * min(t.target, table)
        self.say(f"第 {t.round} 輪目標分是 {t.target}，{'查到的表推算' if self.tail else '難度表寫'} {table}；重讀都一樣，" + ("差太多，先照高的打" if far and not self.tail else "照畫面打"))
        return t

    def aim(self, t):
        """出牌時要打到幾分：重讀過的畫面為準；和難度表差兩倍以上時兩邊都不敢信，照高的打。"""
        table = self.targets[t.round - 1] if t.round <= len(self.targets) and not self.tail else 0          # 盡頭一律照畫面
        return max(t.target, table) if table and max(t.target, table) >= 2 * min(t.target, table) else t.target

    def turn(self):
        self.fast()
        img = self.g.grab()
        count = getattr(self.read, "count", lambda im: 8)(img) or 8
        if count != tb.MOST and count not in getattr(self.read, "spread", {}):
            try:
                self.read.measure(img, count)
            except tb.Unreadable:
                pass
        up = self.read.selected(img, count)
        if up:                                                # 上次停在選牌中途：先放下
            self.press("tb_reset")
            self.g.sleep(0.8)
        self.park()
        self.hint = None
        t, img = self.see_table()
        if t.round == 1 and (self.round > 1 or self.informants or self.history):
            self.new_game()
        t = self.steady(self.sane(t))
        t = sc_brain.replace(t, hand=self.known(t.hand))
        self.goals[str(t.round)] = self.aim(t)
        self.goal, self.won, self.doomed, self.knocks = t.target, False, False, 0
        if t.mine >= t.target:                                # 已經達標，等過關頁，不再出牌
            self.last_mine = t.mine
            self.idle = self.idle + 1 if self.tail else 0
            if self.idle > 25:                                # 盡頭的目標分可能讀錯了，不要一直等
                raise NeedHelp(f"盡頭第 {t.round} 輪看起來已經達標（{t.mine}/{t.target}），畫面卻一直停在牌桌")
            return self.g.sleep(0.5)
        self.idle = 0
        self.undo_play(t)
        self.check_score(t.mine)
        self.settle(t.clues, t.owned)
        if t.owned != len(self.informants):
            raise NeedHelp(f"畫面上有 {t.owned} 個知情者，紀錄是 {len(self.informants)} 個")
        self.rounds = t.rounds
        if t.round == 1 and not self.base["seen"] and not t.mine and not self.informants and t.round != self.round:
            now = {"hand": len(t.hand), "plays": t.plays, "discards": t.discards}
            if any(self.base[k] != v for k, v in now.items()):
                self.say(f"開局數值和表不同，照畫面：{now}（表是 {self.base}）")
            self.base, self.outlook = {**now, "seen": True}, None
        if t.round != self.round:
            self.round, self.seen, self.full, self.left_shop, self.rerolls = t.round, [], t.plays, False, 0
            if more := sc_brain.rule(self.informants, "chaos_each_round"):          # 混沌召喚：每回合牌組多一張混沌
                self.deck, self.outlook = [*self.deck, *[tb.CHAOS] * more], None
                self.happen("add", more)
        if self.using and "hand" in self.using:
            self.stamped(t.hand)
            t = sc_brain.replace(t, hand=self.known(t.hand))
        self.survived(img)
        if self.seals and (self.seals[0] not in sc_brain.MARK_SEALS or self.mark_want(self.seals[0], t)):
            self.stamp(t)
            return
        for c in set(t.hand):                                 # 同樣的牌可能不只一張
            self.seen += [c] * (t.hand.count(c) - self.seen.count(c))
        st = self.state(t)
        usable = [i for i, c in enumerate(t.hand) if not c.chaos or self.g.can_flow()]
        m = self.bigger([t.hand[i] for i in usable], st, self.aim(t) - t.mine) or sc_brain.decide([t.hand[i] for i in usable], st, self.aim(t) - t.mine, self.seen, deck=self.deck)
        m = sc_brain.replace(m, cards=tuple(usable[i] for i in m.cards))
        cards = [t.hand[i] for i in m.cards]
        word = "出牌" if m.kind == "play" else "棄牌"
        self.say(f"第 {t.round}/{t.rounds} 輪 {t.mine}/{t.target}，出牌 {t.plays} 棄牌 {t.discards}｜手牌 {' '.join(map(str, t.hand))}")
        self.say(f"→ {word} {' '.join(map(str, cards))}" + (f"（{m.score.hand} 約 {m.score.total}）" if m.score else "") + f"，{m.why}，過關率約 {m.chance:.0%}",
                 kind=m.kind, cards=[text(c) for c in cards], total=m.score.total if m.score else None,
                 turn=self.snapshot(t, m))
        self.g.sleep(random.uniform(0.15, 0.6))
        for i in random.sample(m.cards, len(m.cards)) if random.random() < 0.3 else m.cards:
            self.tap_card(i, t.hand)
            self.g.sleep(random.uniform(0.02, 0.15))
        button = [int(v) for v in self.spot("tb_play" if m.kind == "play" else "tb_discard")]
        self.g.order("move", rect=button)                     # 先移到按鈕上，核對完直接按
        picked, img = self.until(lambda im: self.read.selected(im, len(t.hand)), lambda p: p == tuple(sorted(m.cards)))
        if picked != tuple(sorted(m.cards)):
            raise NeedHelp(f"選到的牌不對：要 {sorted(m.cards)}，畫面是 {list(picked)}")
        left = [c for i, c in enumerate(t.hand) if i not in m.cards]
        if m.kind == "play":
            seen, _ = self.until(self.read.preview, lambda p: p[0] == m.score.hand)
            if not seen:
                raise NeedHelp("讀不到牌型預覽")
            if seen[0] != m.score.hand:
                raise NeedHelp(f"牌型不同：算的是 {m.score.hand}，畫面是 {seen[0]}")
            if seen[1] != self.levels.get(seen[0], 1):
                self.say(f"{seen[0]} 畫面是 {seen[1]} 級，更正紀錄")
                self.levels = {**self.levels, seen[0]: seen[1]}
                m = sc_brain.Move("play", m.cards, score(cards, self.state(t), left))
            self.risk = [text(cards[i]) for i in m.score.scoring if cards[i].mark == "獻身"] if any(c.mark for c in cards) else []
            up = lucky_score(cards, self.state(t), left)
            self.twos += any(i.name == "偏愛之冠" for i in self.informants) and classify(cards)[0] == "雙發"
            self.last_play = {"title": self.stage.get("title", ""), "rival": self.rival, "level": self.level, "regular": self.tail, "round": t.round, "target": t.target,
                              "mine": t.mine, "plays": t.plays, "discards": t.discards, "hand": [text(c) for c in t.hand], "cards": [text(c) for c in cards], "type": m.score.hand,
                              "levels": dict(self.levels), "informants": [[i.name, i.stack, i.enchant, i.fate] for i in self.informants], "calc": m.score.total} if self.tail else None
            self.wait_score = [t.mine, m.score.total, f"{seen[0]} {seen[1]} 級", t.round, t.plays, [i.stack for i in self.informants], self.full - t.plays + 1, t.discards, up and up.total, m.score.hand]
            self.informants = tuple(sc_brain.replace(i, stack=n) if "stack" in INFORMANTS.get(i.name, {}) else i for i, n in zip(self.informants, m.score.stacks)) if m.score.stacks else self.informants
        else:
            self.dropped = [t.round, t.discards, [i.stack for i in self.informants]]
            self.happen("discard_face", sum(11 <= c.rank <= 13 and not c.chaos for c in cards))
        self.doomed = m.kind == "play" and t.plays == 1 and max(self.expected()) < t.target
        self.hint = None                                      # 出完可能就換回合了
        self.save()
        self.g.tap(button)
        # 等牌桌換成下一個狀態
        end = time.monotonic() + 30
        self.last_mine, last, same, hope = None, None, 0, self.expected()
        self.park()               # 停在按鈕上字會變淡，讀不到
        self.g.sleep(0.3)
        if m.kind == "play" and self.poke:
            self.poke()
        while time.monotonic() < end:
            img = self.g.grab()
            if m.kind == "play" and (v := self.mine(img)) is not None:
                same, last = same + 1 if v == last else 1, v
                if v in hope or same >= 4 and v >= t.mine:     # 數字會跳：和算的一樣，或連續四次一樣才採用
                    self.last_mine = v
            now = self.eyes.phase(img)
            if now and now != "table":
                return
            if now == "table" and not self.read.selected(img, len(t.hand)):
                try:
                    if (n := self.read.table(img)) and (n.plays, n.discards) != (t.plays, t.discards):
                        return
                except tb.Unreadable:
                    pass
            self.g.sleep(0.15)
        if self.eyes.phase(self.g.grab()) is None:
            return                                            # 跳出沒看過的畫面，交給下一步處理
        raise NeedHelp(f"按了{word}之後畫面沒有變")

    def bigger(self, hand, st, need):
        """爆分打法：兩張核心都有、手上已經能過關時，留著那一手去湊更大的。算不出來就照原本的判斷。"""
        if not self.net or self.rival in sc_boom.SAFE:
            return None
        try:
            return sc_boom.fish(hand, st, need)
        except Exception as e:
            self.say(f"湊大牌算不出來（{type(e).__name__}：{e}），照原本的出法")
            return None

    def still(self, before, gone, after, clues):
        """買完或賣完核對時讀到的商店能不能直接接著用：其他商品要和剛才一模一樣，買走的那一格要空出來。
        剩下的線索買不起的會變紅字，價格讀不到（0）也算沒變。"""
        rest = [it for it in before if it is not gone]
        same = lambda a, b: (a.cell, a.name, a.enchant, a.fate) == (b.cell, b.name, b.enchant, b.fate) and (a.price == b.price or not b.price and a.price > clues)
        return len(rest) == len(after) and all(a.kind != "unknown" and same(a, b) for a, b in zip(rest, after))

    def shelf(self, items):
        """架上的商品記成可以存檔的樣子。"""
        return [[it.cell, it.kind, it.name, it.price, it.enchant, it.fate] for it in items]

    def matches(self, shelf, items, clues):
        """架上的商品和記下來的是不是同一批。買不起的價格是紅字，可能讀不到，不算不同。"""
        def same(a, it):
            cell, kind, name, price, enchant, fate = a
            if cell != it.cell or kind == it.kind == "unknown":
                return cell == it.cell
            if price and price == it.price and "unknown" in (kind, it.kind):
                return True                                   # 有一次名稱沒認出來，價格相同
            return name == it.name and ("unknown" in (kind, it.kind) or (enchant, fate) == (it.enchant, it.fate) and (price == it.price or not price or not it.price and price > clues))
        return len(shelf) == len(items) and all(map(same, shelf, items))

    def gone(self):
        """已經離開商店。"""
        self.rerolls, self.left_shop, self.plan, self.todo = 0, True, None, None
        self.save()

    def rerolled(self):
        """已經換成新的一批。"""
        self.rerolls, self.going, self.plan, self.todo = self.rerolls + 1, None, None, None
        self.happen("reroll")
        self.save()

    def carry_on(self, clues, owned, items):
        """上次停在按「更換」或「下一回合」的前後：看畫面判斷按成了沒有。沒按成就再按一次並回傳 True；其他情況照常往下做。"""
        g, word = self.going, "更換" if self.going["what"] == "reroll" else "下一回合"
        same = owned == g["owned"] and self.matches(g["shelf"], items, clues)
        if same and clues == g["clues"]:
            self.say(f"上次決定好要按「{word}」，還沒按成，接著按")
            self.act(clues, owned, items, None, g["what"] == "reroll", g["price"])
            return True
        if g["what"] == "reroll" and not same and owned == g["owned"] and clues < g["clues"] and len(items) >= len(g["shelf"]):
            self.say("上次的「更換」已經按成，補記一次" + ("" if clues == g["clues"] - g["price"] else f"（價格記成 {g['price']}，實際少了 {g['clues'] - clues}）"))
            self.rerolled()
            return False
        self.say(f"上次停在按「{word}」，但畫面上的商品和紀錄對不上，重新決定")
        if g["what"] == "leave":
            self.rerolls, self.left_shop = g["rerolls"], False
        self.going = self.plan = self.todo = None
        return False

    def study(self, owned):
        """還沒在遊戲確認過的知情者，買到後點開說明一次，存文字和截圖；標「遊戲」的不點。回傳有沒有點開。"""
        known = json.loads(STUDY.read_text(encoding="utf-8")) if STUDY.exists() else {}
        new = [j for j, i in enumerate(self.informants) if INFORMANTS.get(i.name, {}).get("src") != "遊戲" and i.name not in known]
        for j in new:
            name = self.informants[j].name
            self.g.tap(tb.owned_rect(j, owned))
            self.g.sleep(0.8)
            img = self.g.grab()
            x0, y0, x1, y1 = 240, 60, 900, 1000                   # 左邊知情者欄和旁邊的說明框
            words = " ".join(l[4] for l in self.read.ocr.lines(img[y0:y1, x0:x1], 2.0))
            known[name] = {"text": words, "shot": str(self.shot(f"card_{name}", img)), "at": time.strftime("%Y-%m-%d %H:%M")}
            write(STUDY, known)
            self.say(f"第一次看到 {name} 的說明：{words[:160]}")
        if new:
            self.g.tap(tb.parking())
            self.g.sleep(0.6)
        return bool(new)

    def record_shop(self, clues, owned, slots, items):
        """每次看到的商店都完整記下來，之後估商品出現機率用。fresh：剛進店或剛換一批的新商品；false 是同一批買掉幾樣之後。"""
        page = [self.round, self.rerolls]
        fresh, self.page = page != self.page, page
        self.say(f"商店紀錄：第 {self.round} 回合，第 {self.rerolls + 1} 批" + ("（新商品）" if fresh else "（同一批）"), shop={
            "round": self.round, "rounds": self.rounds, "title": self.stage.get("title", ""), "rival": self.rival, "batch": self.rerolls + 1, "fresh": fresh,
            "clues": clues, "owned": owned, "slots": slots, "informants": [[i.name, i.stack, i.enchant, i.fate] for i in self.informants],
            "items": [{"cell": it.cell, "kind": it.kind, "name": it.name, "price": it.price, "enchant": it.enchant, "fate": it.fate, "text": it.text,
                       "rarity": INFORMANTS.get(it.name, {}).get("rarity", "")} for it in items]})

    def net_plan(self, clues, owned, slots, items, img):
        """問網路這一批怎麼買，記成清單。算不出來就回 False，這一批改用舊打法。"""
        at, start = [self.round, self.rerolls], time.perf_counter()
        tries = self.todo["tries"] + 1 if self.todo and self.todo["at"] == at else 0
        who = {**sc_rivals.get(self.rival), "hand": self.base["hand"], "plays": self.base["plays"], "slots": slots - sc_boom.sc_sim.room(self.informants, 0)}      # 上限照畫面
        try:
            if tries > 5:
                raise sc_boom.Unable("同一批重算太多次")
            deck = tuple(sc_rivals.deck(self.rival))
            self.look150 = self.look150 or sc_boom.outlook(who, self.base["discards"], deck)
            ctx = sc_boom.Ctx(self.rival, self.level, who, self.round, self.targets, self.look150, self.base["discards"], tuple(self.deck), len(deck),
                              {"lagers": self.lagers, "twos": self.twos}, self.rerolls, self.top_hand)
            ban = (() if self.g.can_flow() else ("嬗變",)) + (("溢流",) if self.seals else ())      # 手上有別枚印章時不買溢流：兩枚怎麼排沒看過，會點錯
            while True:
                name, a = sc_boom.pick(ctx, self.state(), clues, [x for x in items if x.name not in ban], self.seals, ban)
                doubt = next((it for what, n, cell in a.did if what == "seal" for it in items if it.name == n and it.cell == cell and not self.clear_seal(it, img)), None)
                doubt = doubt.name if doubt else sc_boom.blocked(ctx, self.state(), a.did, items)
                if doubt is None:
                    break
                ban = (*ban, doubt)
        except sc_boom.Unable as e:
            self.say(f"爆分網路這一批不能用（{e}），改用舊打法")
            self.todo, self.skip_net = None, at
            return False
        self.todo = {"at": at, "steps": [list(d) for d in a.did], "end": a.end, "tries": tries, "shelf": self.shelf(items)}
        self.say(f"{name}網路：" + ("、".join({"sell": "賣 ", "seal": "印章 "}.get(d[0], "買 ") + d[1] for d in a.did) or "不買") + ("，再換一批" if a.end == "reroll" else "，然後離開")
                 + f"（{time.perf_counter() - start:.1f} 秒）", net={"style": name, "did": a.did, "end": a.end, "top_hand": self.top_hand, "levels": dict(self.levels), "targets": self.targets,
                                                                  "deck": [text(c) for c in self.deck], "seals": list(self.seals), "lagers": self.lagers, "twos": self.twos, "base": self.base})
        self.save()
        return True

    def clear_seal(self, it, img):
        """印章的說明要和已知的效果相同才買；文字辨識讀不出關鍵字時才問 DeepSeek 看圖。"""
        word = sc_ask.SEALS.get(it.name, "")
        if word and word in it.text or it.name in SEAL_SEEN and SEAL_SEEN[it.name] in it.text:
            return True
        key = f"{it.name}{it.text}"
        if key not in self.sealed:
            self.advisor = self.advisor or sc_ask.Advisor(self.say)
            d = self.advisor.ask(f"附圖是商店的四格商品。{sc_ask.PLACES[it.cell]}那一格是「{it.name}」，照抄它的效果文字。只回 JSON：{{\"effect\": \"效果文字，看不清楚就空字串\"}}", img)
            self.sealed[key] = bool(word) and word in str((d or {}).get("effect", ""))
            self.say(f"「{it.name}」的說明讀不清楚，問 DeepSeek：" + ("和已知的效果相同" if self.sealed[key] else "還是不能確定，這次不買"), answer=d)
        return self.sealed[key]

    def strange(self, items, img):
        """不認得的商品：問一次 DeepSeek 上面寫什麼，記下來給人看。不會買。"""
        try:
            known = json.loads(STRANGE.read_text(encoding="utf-8")) if STRANGE.exists() else {}
        except (OSError, ValueError):
            known = {}
        known = known if isinstance(known, dict) else {}
        for it in items:
            if it.name in INFORMANTS or it.name in DATA["seals"] or it.name in DATA["lagers"]:      # 認得，只是價格沒讀到
                continue
            if it.kind != "unknown" or (it.name or it.text) in known or not (it.name or it.text):
                continue
            self.say(f"沒看過的商品：{it.name}（{it.text}）")
            shot = self.shot("unknown_item", img)
            self.advisor = self.advisor or sc_ask.Advisor(self.say)
            d = self.advisor.ask(f"附圖是商店的四格商品。看{sc_ask.PLACES[it.cell]}那一格，照抄名稱、種類（知情者、拉格、火漆印章）和效果。只回 JSON：{{\"name\": \"\", \"kind\": \"\", \"effect\": \"\"}}", img)
            known[it.name or it.text] = {"text": it.text, "answer": d, "shot": str(shot), "at": time.strftime("%Y-%m-%d %H:%M")}
            write(STRANGE, known)

    def net_shop(self, clues, owned, slots, items, img):
        """照網路的清單做下一步。回傳 (要買的商品, 要不要換一批, 做完了沒)；None 是改用舊打法。"""
        at = [self.round, self.rerolls]
        if self.skip_net == at:
            return None
        if self.todo and self.todo["at"] == at and not self.matches(self.todo.get("shelf", self.shelf(items)), items, clues):
            self.say("畫面上的商品和這一批的紀錄對不上，重新決定")
            if not self.net_plan(clues, owned, slots, items, img):
                return None
        for _ in range(2):
            if (not self.todo or self.todo["at"] != at) and not self.net_plan(clues, owned, slots, items, img):
                return None
            if not self.todo["steps"]:
                return None, self.todo["end"] == "reroll", False
            what, name, cell = self.todo["steps"][0]
            if what == "sell":
                j = next((j for j, i in enumerate(self.informants) if i.name == name and not i.fixed), None)
                if j is not None:
                    self.say(f"賣 {name}，換位子或湊線索")
                    got, here = self.sell(j, clues, owned, None), len(self.informants)
                    if not got:                               # 沒賣成：重新想
                        self.todo["at"] = [self.round, -1]
                    elif got[0][1] == here == owned - 1 and self.still(items, None, got[0][3], got[0][0]):
                        self.shop(got)
                    return None, False, True
            else:
                it = next((x for x in items if x.name == name and x.cell == cell and 0 < x.price <= clues and (x.kind != "informant" or owned < slots)), None)
                if it and not (what == "seal" and name != "溢流" and self.seals):
                    return it, False, False
            self.say(f"清單上的「{name}」現在做不到，重新想")
            if not self.net_plan(clues, owned, slots, items, img):
                return None
        self.say("重新想過還是做不到，這一批改用舊打法")
        self.todo, self.skip_net = None, at
        return None

    def shop(self, ready=None):
        """逛商店，一次做一個決定。ready：上一個動作核對時已經讀好的 (讀數, 畫面)，不用再移開滑鼠重讀一次。"""
        if not ready:
            for _ in range(3):                               # 上次停在知情者說明框打開的時候：先收起來，不然會蓋住商品
                if not self.eyes.button(self.g.grab(), "tb_sell"):
                    break
                self.g.tap(tb.parking())
                self.g.sleep(0.6)
            self.park()
            self.g.sleep(0.15)
        (clues, owned, slots, items), img = ready or self.look(self.read.shop)
        if self.wait_score and len(self.wait_score) > 7:      # 沒經過過關頁就到商店（例如中途重啟），成長要補記
            self.informants, self.wait_score = sc_brain.round_end(self.informants, *self.wait_score[6:8]), None
            self.murky = True                                # 那一手的實際分數沒讀到
        name = self.pending and self.pending["item"][2]
        bought = self.settle(clues, owned)
        if bought:
            self.say("上次買的已經補記")
        elif bought is False and self.plan is not None and not self.again:
            self.again, self.plan = True, [name, *self.plan]  # 上次沒點成，再試一次
        self.sold(clues, owned)
        if self.using and self.using["name"] == "溢流":
            if clues > self.using["clues"]:
                self.flooded(self.using["clues"], clues)
            self.using = None
        if "溢流" in self.seals:
            return self.flood(clues)
        kept = self.going["shelf"] if self.going else self.todo.get("shelf") if self.todo and self.todo["at"] == [self.round, self.rerolls] else None
        if not ready and kept is not None and not self.matches(kept, items, clues):      # 和紀錄對不上：可能是看錯或被擋住，點空白處再讀一次才算數
            self.g.tap(tb.parking())
            self.g.sleep(0.6)
            self.park()
            (clues, owned, slots, items), img = self.look(self.read.shop)
        if self.old_plan:
            self.old_plan = False
            if self.plan and any(n != sc_ask.REROLL and n not in [it.name for it in items] for n in self.plan):
                self.say("畫面上的商品和上次的清單對不上，重新決定")
                self.plan = None
        if owned != len(self.informants):
            raise NeedHelp(f"商店顯示 {owned} 個知情者，紀錄是 {len(self.informants)} 個")
        if self.going and self.carry_on(clues, owned, items):
            return
        self.record_shop(clues, owned, slots, items)
        if self.buy and owned and self.study(owned):
            return
        if self.suspect and self.buy and owned:
            self.audit(owned)
        if self.net and self.buy:
            self.strange(items, img)
            if got := self.net_shop(clues, owned, slots, items, img):
                pick, reroll, done = got
                return None if done else self.act(clues, owned, items, pick, reroll)
        self.outlook = self.outlook or self.new_outlook()
        rates, last_shop = [], self.round >= self.rounds - 1
        pick, notes = sc_brain.shop_pick(self.state(), clues, slots, items, self.round, self.outlook, rates, last_shop, sc_rivals.get(self.rival)["interest"], self.targets,
                                         *((tuple(self.deck), len(self.seals)) if self.mark_seals else ()))
        power, way = self.outlook.power(self.state())
        price = next((p for p in (self.read.reroll_price(self.g.grab()) for _ in range(4)) if p is not None), None)
        can = price is not None and price <= clues and self.rerolls < sc_brain.TUNE["max_reroll"]
        reroll = can and pick is None and sc_brain.want_reroll(clues, price, self.round, owned, slots, last_shop, power, self.targets, sc_rivals.get(self.rival)["interest"])
        self.say(f"商店：線索 {clues}，知情者 {owned}/{slots}｜" + "；".join(notes))
        order = sc_brain.best_order(self.informants, self.state(), self.outlook)
        if order != self.informants:                          # 遊戲裡怎麼調順序還沒看過，先只記下建議
            more = self.outlook.power(sc_brain.replace(self.state(), informants=order))[0] / max(power, 1) - 1
            if more >= 0.02:
                self.say(f"知情者換個順序約 +{more:.0%}：" + "、".join(i.name for i in order))
        for it in items:
            if it.kind == "informant" and INFORMANTS.get(it.name, {}).get("src") != "遊戲":
                self.shot(f"goods_{it.name}", img)            # 還沒確認過的卡，商店原文留圖
            if it.kind == "unknown":
                self.say(f"沒看過的商品：{it.name}（{it.text}）")
                self.shot("unknown_item", img)
        chosen = next((it for it in items if it.name == self.want and it.kind == "informant" and 0 < it.price <= clues), None) if self.want and owned < slots else None
        self.want = None
        rich = next((it for it in items if it.name == "溢流" and "加倍" in it.text and 0 < it.price <= clues and sc_brain.flood_gain(it, clues) >= 3), None)
        if rich and not self.seals and not chosen:            # 畫面上的說明寫著加倍、而且淨賺，才直接買
            chosen = rich
        trade = sc_brain.swap(self.state(), clues, items, self.outlook, self.round, self.targets, last_shop) if owned >= slots and not chosen else None
        if not trade and not chosen and pick and pick.name in sc_brain.MARK_SEALS:
            chosen = pick                                     # 本機自己會算，不問 DeepSeek
        if trade and self.buy:
            j, it, gain = trade
            self.say(f"知情者滿了：把 {self.informants[j].name} 換成 {it.name}（約 +{gain:.0%}）")
            (after, img), here = self.sell(j, clues, owned, it.name) or (None, None), len(self.informants)
            if after and after[1] == here == owned - 1 and self.still(items, None, after[3], after[0]):
                self.shop((after, img))
            return
        if chosen:
            pick, reroll = chosen, False
        elif self.plan is not None:                           # 照上次問到的清單做完，不再問
            pick, reroll = None, False
            while self.plan and not pick and not reroll:
                name = self.plan.pop(0)
                if name == sc_ask.REROLL:
                    reroll = can
                else:
                    pick = next((it for it in items if it.name == name and sc_ask.allowed(it, clues, owned, slots)
                                 and (sc_brain.with_item(self.state(), it) or it.kind == "seal" and not self.seals)
                                 and (it.name != "嬗變" or self.g.can_flow())), None)
        elif not self.net and self.mute != [self.round, self.rerolls] and sc_ask.should_ask(items, rates, self, power, way):
            self.advisor = self.advisor or sc_ask.Advisor(self.say)
            choice, answer = self.advisor.choose(self, clues, slots, items, notes, img, price if can else None)
            if getattr(self.advisor, "late", False):
                self.mute = [self.round, self.rerolls]        # 這一批問了沒等到：買掉幾樣之後不再重問，換一批或下一回合照常問
            if choice == sc_ask.REROLL:
                pick, reroll = None, True
            elif answer and choice is None:
                pick, reroll = None, False
            elif answer and choice.name == "嬗變" and not self.g.can_flow():
                self.say("這次啟動的「手」還不會點混沌牌，不買嬗變")
            elif answer and (choice.kind == "seal" or sc_brain.with_item(self.state(), choice)):
                pick, reroll, self.plan = choice, False, answer.get("plan", [])
            elif answer:
                self.say(f"{choice.name} 的效果本機還不會算，這次不買，照本機的結果")
        if pick is None and not reroll and last_shop and can and power < sc_ask.AHEAD * max(self.targets[self.round:], default=0):
            self.say("最後一間商店，線索留著沒用，改成換一批")
            reroll = True
        if not self.buy:
            raise NeedHelp("商店由監看的人操作")
        self.act(clues, owned, items, pick, reroll, price)

    def act(self, clues, owned, items, pick, reroll, price=None):
        """買這一樣、換一批，或離開。"""
        if reroll and price is None:                          # 網路決定的：這時才讀換一批要幾則
            price = next((p for p in (self.read.reroll_price(self.g.grab()) for _ in range(6)) if p is not None), None)
            if price is None or price > clues:
                self.say(f"換一批的價格{'讀不到' if price is None else f'是 {price}，線索不夠'}，不換了")
                reroll = False
        if pick is None:
            self.plan = None
            self.going = {"what": "reroll" if reroll else "leave", "clues": clues, "owned": owned, "price": price, "shelf": self.shelf(items),
                          "rerolls": self.going["rerolls"] if self.going else self.rerolls}
            self.save()                                       # 先記下來再按：停在按之前或之後，都接得下去
            if reroll:
                self.say(f"換一批商品（{price} 線索）")
                self.press("tb_reroll")
                self.park()
                self.g.sleep(0.4)
                now, *_ = self.shop_at(clues - price)
                if now != clues - price:
                    raise NeedHelp(f"更換後線索應該是 {clues - price}，畫面是 {now}")
                self.rerolled()
            else:
                self.say("離開商店，下一回合")
                self.press("tb_next")
                self.gone()                                   # going 留到看見下一頁才清掉
                self.g.sleep(0.3)
            return
        self.say(f"買 {pick.name}（{pick.price}）" + (f"，附魔 {pick.enchant}" if pick.enchant else ""), body=pick.text)
        self.g.sleep(random.uniform(0.1, 0.4))
        self.pending = {"item": list(vars(pick).values()), "clues": clues, "owned": owned}
        self.save()
        self.g.tap(tb.buy_rect(pick.cell))
        self.g.sleep(0.3)
        self.park()
        self.phase(12)
        after = self.shop_at(clues - pick.price)
        if not self.settle(*after[:2]):
            raise NeedHelp(f"按了購買但沒有買到 {pick.name}")
        self.again = False
        if "溢流" not in self.seals and self.still(items, pick, after[3], after[0]):      # 剩下的商品都沒變：直接決定下一步
            self.shop((after, self.shop_img))


def card_of(word):
    face, _, mark = word.partition("/")                       # 「KR/獻身」是蓋了獻身印記的薔薇 K
    return tb.CHAOS if word == "混沌" else tb.Card.parse(face, mark or None)


def bare(c):
    """去掉獻身、蟄伏印記的樣子：讀牌程式看到的就是這樣。"""
    return sc_brain.replace(c, mark=None) if c and c.mark in sc_brain.MARK_NO else c


def text(c):
    """寫回 card_of 看得懂的樣子。"""
    if c.chaos:
        return "混沌"
    if c.mark:
        return f"{text(sc_brain.replace(c, mark=None))}/{c.mark}"
    return next(f"{r}{s}" for r in ("2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A") for s in "RFSM"
                if tb.Card.parse(f"{r}{s}") == c)


def main(args):
    cgame.enable_dpi_awareness()
    eyes = sc_eyes.ScarletEyes()
    g = ScarletGame(eyes)
    g.locate()
    log_dir = HERE / "logs" / f"play_{time.strftime('%Y%m%d')}"
    log_dir.mkdir(parents=True, exist_ok=True)
    ocr = Ocr()
    p = Player(g, eyes, ocr, log_dir, buy="noshop" not in args)
    if "new" in args:
        p.new_game()
    left = next((int(a) for a in args if a.isdigit()), 999)
    try:
        while left:
            if not g.ready():
                raise NeedHelp("遊戲不在最前面")
            p.step()
            left -= 1
        print("步數到了，停在這裡")
    except Exception as e:                                    # 任何意外都停下、存圖，不再動滑鼠
        if not isinstance(e, (NeedHelp, Stopped, ClickRefused, OcrError)):
            traceback.print_exc()
        p.save()
        print(f"停下：{type(e).__name__}：{e}")
        try:
            print("截圖", p.shot("stop"))
        except Exception as e2:
            print("截圖失敗", e2)
    finally:
        ocr.close()


if __name__ == "__main__":
    main(sys.argv[1:])