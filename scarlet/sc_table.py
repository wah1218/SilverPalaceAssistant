"""讀牌桌、過場頁和商店。只看不點。座標都是 1920x1080。"""
import difflib
import random
import re
from dataclasses import dataclass, replace

import cv2
import numpy as np
import yaml

from sc_eyes import HERE, read_image
from sc_digits import Clues, Digits, Points
from sc_ocr import FIX, digits, fraction, number
from sc_score import DATA, Card, Informant, base_value

MID, PITCH, WIDTH = 969.5, 110.4, 111          # 手牌中線、間距、牌寬
GLYPH = (6, 811, 44, 845)                      # 點數字樣：相對牌左邊的 x0、y0、x1、y1
ICON = (28, 862, 84, 932)                      # 牌中央的大花色圖案（角落的小圖示縮放後會糊掉）
BOX = {"clues": (375, 40, 440, 76), "mine": (1520, 144, 1640, 170), "target": (1740, 144, 1885, 170),
       "round": (1636, 74, 1738, 102), "plays": (1150, 672, 1310, 712), "discards": (610, 672, 770, 712),
       "count": (918, 990, 1002, 1020), "deck": (1530, 1004, 1670, 1036), "owned": (260, 130, 400, 156)}
BEST = (530, 505, 935, 600)                    # 結算頁左邊那一格：最高傳聞價值
PREVIEW = {"name": (830, 96, 1090, 126), "chips": (770, 128, 928, 166), "mult": (988, 128, 1148, 166)}
CELLS = ((445, 286), (985, 286), (445, 508), (985, 508))
SHOP_CLUES, SHOP_OWNED = (338, 46, 402, 84), (260, 218, 400, 246)
EXTRA = {"恐懼": 2, "狡猾": 3, "愉悅": 5, "狂熱": 5}      # 附魔讓知情者貴多少（實機）；宿命不加價
ALIAS = {"互斥集": "相衝突集", "煉金": "鍊金"}       # 別的地方的叫法 -> 遊戲畫面上的名稱
MOST = 8                                       # 這個張數以內手牌間距固定；更多張會疊起來，要從畫面量
# 牌桌和商店都一直空著的地方（2026-12-23 用實機截圖核對）：不壓到手牌、分數、商品、知情者、印章、按鈕、左上角三個鈕和 UID
BLANKS = ((1740, 430, 150, 130), (1800, 790, 100, 220), (20, 210, 180, 270), (350, 1012, 140, 50))


def parking(at=None, rng=random):
    """滑鼠要讓開時停哪裡。已經在空白區就回 None（留在原地）；不然就近隨機挑一塊，在裡面再隨機挑一小格，每次不同。"""
    if at and any(x <= at[0] <= x + w and y <= at[1] <= y + h for x, y, w, h in BLANKS):
        return None
    far = [((x + w / 2 - at[0]) ** 2 + (y + h / 2 - at[1]) ** 2) ** 0.5 + 150 if at else 1 for x, y, w, h in BLANKS]
    x, y, w, h = rng.choices(BLANKS, [1 / f ** 2 for f in far])[0]
    return [rng.randint(x, x + w - 44), rng.randint(y, y + h - 28), 44, 28]


CHAOS = Card(2, "M", "混沌")                    # 混沌牌看不出原本是哪張，一律用這個代表
SEALS = (1500, 150, 1720, 420)                 # 牌桌右邊的火漆印章欄
SEAL_UP = -48                                  # 蓋印章選牌時，手牌整排往上移


class Unreadable(Exception):
    pass


@dataclass(frozen=True)
class Table:
    hand: tuple
    clues: int
    mine: int
    target: int
    round: int
    rounds: int
    plays: int
    discards: int
    deck: int
    owned: int
    slots: int


@dataclass(frozen=True)
class Item:
    cell: int
    kind: str              # informant / lager / seal / unknown
    name: str
    price: int
    enchant: str | None
    text: str
    fate: bool = False     # 宿命：不能賣


def lefts(n):
    return [MID - n * PITCH / 2 + i * PITCH for i in range(n)]


def slot(i, n, dy=0, at=None):
    """第 i 張牌可以點的範圍（沒選和選起來時都在牌裡面）。"""
    return round((at or lefts(n))[i] + 26), 860 + dy, 58, 56


def _hsv(img, y0, y1, x0, x1):
    """這塊的彩度中位數、很亮的比例。"""
    v = cv2.cvtColor(img[y0:y1, round(x0):round(x1)], cv2.COLOR_BGR2HSV).reshape(-1, 3)
    return float(np.median(v[:, 1])), float((v[:, 2] > 215).mean())


def _glyph(img, left, pad=0):
    x0, y0, x1, y1 = GLYPH
    left = round(left)
    return cv2.cvtColor(img[y0 - pad:y1 + pad, left + x0 - pad:left + x1 + pad], cv2.COLOR_BGR2GRAY)


class Reader:
    endless = False            # 會打到紅藤盡頭：回合數可能寫成 13/12 或只有一個數字（還沒看過）

    def __init__(self, ocr):
        self.ocr, self.glyphs, self.spread, self.clues = ocr, {}, {}, Clues()
        seen = yaml.safe_load((HERE / "digits_seen.yaml").read_text(encoding="utf-8"))
        self.nums, self.tags, self.swap = (kind([(read_image(HERE / ("templates" if a.startswith("digit_") else "shots") / a), b, c) for a, b, c in seen[k]])
                                for k, kind in (("points", Points), ("prices", Digits), ("reroll", Digits)))
        for shot, text in yaml.safe_load((HERE / "cards_seen.yaml").read_text(encoding="utf-8")).items():
            img, cards = read_image(HERE / "shots" / shot), text.split()
            for left, c in zip(lefts(len(cards)), cards):
                self.glyphs.setdefault(c[:-1], _glyph(img, left))

    def best(self, img):
        """結算頁的「最高傳聞價值」：整局單手最高分。標題要在、三種倍率至少兩種讀到同一個數字才算，不然回 None。"""
        x0, y0, x1, y1 = BEST
        seen = []
        for zoom in (1.5, 2.0, 3.0):
            words = [l[4].replace(" ", "").replace(",", "") for l in self.ocr.lines(img[y0:y1, x0:x1], zoom)]
            nums = [w for w in words if re.fullmatch(r"[0-9]+", w)]
            if len(nums) == 1 and any("高傳聞價" in w for w in words):
                seen.append(int(nums[0]))
        return next((n for n in seen if seen.count(n) >= 2), None)

    def card(self, img, left):
        gray, white = _hsv(img, 815, 965, left + 8, left + 100)
        if gray <= 5 and white < 0.15:                          # 整張灰色流動花紋，沒有白底
            return CHAOS
        area = _glyph(img, left, 7)
        found = sorted(((float(cv2.minMaxLoc(cv2.matchTemplate(area, t, cv2.TM_CCOEFF_NORMED))[1]), r)
                        for r, t in self.glyphs.items()), reverse=True)
        if found[0][0] < 0.86 or found[0][0] - found[1][0] < 0.03:
            raise Unreadable(f"認不出點數（最像 {found[0][1]} {found[0][0]:.2f}、{found[1][1]} {found[1][0]:.2f}）")
        x0, y0, x1, y1 = ICON
        hsv = cv2.cvtColor(img[y0:y1, round(left) + x0:round(left) + x1], cv2.COLOR_BGR2HSV).reshape(-1, 3)
        hue = hsv[hsv[:, 1] > 60][:, 0].astype(int)
        if len(hue) < 60:
            raise Unreadable("認不出花色")
        votes = {"R": int(((hue < 8) | (hue > 165)).sum()), "M": int(((hue >= 14) & (hue <= 34)).sum()),
                 "F": int(((hue >= 65) & (hue <= 95)).sum()), "S": int(((hue >= 100) & (hue <= 125)).sum())}
        suit = max(votes, key=votes.get)
        if votes[suit] < 0.7 * len(hue):
            raise Unreadable(f"花色不確定 {votes}")
        return Card.parse(found[0][1] + suit)

    def measure(self, img, n):
        """手牌各張左緣。8 張固定；其他張數的間距不同（少的比較寬，多的會疊起來）：用點數字樣在畫面上找每張牌，再照等距排好。
        少於 8 張時量不出來就用固定間距。"""
        if n == MOST:
            return lefts(n)
        if n < MOST:
            try:
                return self._spread(img, n)
            except Unreadable:
                self.spread.pop(n, None)
                return lefts(n)
        return self._spread(img, n)

    def _spread(self, img, n):
        x0, x1 = 420, 1520
        strip = cv2.cvtColor(img[GLYPH[1] - 7:GLYPH[3] + 7, x0:x1], cv2.COLOR_BGR2GRAY)
        like = np.max([cv2.matchTemplate(strip, t, cv2.TM_CCOEFF_NORMED).max(0) for t in self.glyphs.values()], axis=0)
        spots = []
        while like.max() > 0.86:
            i = int(like.argmax())
            spots.append(i + x0 - GLYPH[0])
            like[max(0, i - 30):i + 31] = 0
        spots.sort()
        for pitch in sorted(np.diff(spots)) if len(spots) > n // 2 else ():           # 混沌牌沒有點數，會少幾個；整排是置中的
            first = MID - ((n - 1) * pitch + WIDTH) / 2
            no = [round((s - first) / pitch) for s in spots]
            if len(set(no)) == len(no) and no[0] >= 0 and no[-1] < n and no[0] < no[-1]:
                step, start = np.polyfit(no, spots, 1)
                if max(abs(start + step * k - s) for k, s in zip(no, spots)) <= 4 and abs(start + ((n - 1) * step + WIDTH) / 2 - MID) < 12:
                    self.spread[n] = [float(start + step * i) for i in range(n)]
                    return self.spread[n]
        raise Unreadable(f"{n} 張手牌的位置量不出來")

    def lefts(self, n):
        """上次量到的位置；8 張固定。"""
        return lefts(n) if n == MOST or n not in self.spread else self.spread[n]

    def count(self, img):
        """手牌張數；讀不到回 None。"""
        for zoom in (2.0, 3.0):
            if f := self._field("count", self.ocr.rows(img, [BOX["count"]], zoom)[0]):
                return f[0]
        return None

    def points(self, img):
        """我方分和目標分；不確定就 None。文字辨識會漏字（8640 -> 80），所以用自己的數字字樣。"""
        return {k: self.nums.read(img, BOX[k]) for k in ("mine", "target")}

    @staticmethod
    def _field(k, text):
        """一欄文字變成數字，不合理就 None。"""
        text = text.lstrip("丨|'")                              # 框邊的細線會被讀成「丨」
        if k in ("round", "count", "deck", "owned"):
            f, top = fraction(text), {"round": 30, "count": 11, "deck": 99, "owned": 9}[k]
            return f if f and f[0] <= top and f[1] <= top and (k == "count" or f[0] <= f[1]) and (k != "count" or f[0] >= 1) else None
        if k in ("plays", "discards"):                          # 只認括號裡的：按鈕的邊會被讀成「1棄牌(3)」
            m = re.search(r"\((\d{1,2})(?!\d)", text.translate(FIX))
            return int(m[1]) if m and int(m[1]) <= 12 else None
        return number(re.split("[:：方]", text)[-1])

    @staticmethod
    def far(text):
        """盡頭的回合數：13/12、13/∞、回合13。後面的數字沒有就當成和前面一樣。正規一定是「第幾/共幾」，單獨一個數字要兩位數才算。"""
        if (f := fraction(text)) and 1 <= f[0] <= 60 and f[1] <= 60:
            return f
        m = re.search(r"(\d{2})(?!\d)", text)
        return (int(m[1]), int(m[1])) if m and "/" not in text[:m.start()] and 1 <= int(m[1]) <= 60 else None

    def table(self, img, hint=None):
        """整張牌桌；有任何一項讀不到就丟 Unreadable。hint：回合數讀不到時改用的 (第幾回合, 共幾回合)。"""
        v, t = {}, {}
        for zoom in (2.0, 2.5, 1.5, 3.0):                       # 同一塊字換個倍率常常就讀得到
            todo = [k for k in BOX if v.get(k) is None]
            if not todo:
                break
            for k, text in zip(todo, self.ocr.rows(img, [BOX[k] for k in todo], zoom)):
                t[k], v[k] = text, self._field(k, text) or (self.far(text) if k == "round" and self.endless else None) if k == "round" else self._field(k, text)
        for k in ("round", "count", "owned"):                    # 「回合9/14」會漏掉 9：框移一點再放大
            x0, y0, x1, y1 = BOX[k]
            for d, zoom in ((-20, 4.0), (0, 4.0), (16, 3.0), (30, 3.0), (-20, 3.0)):
                if v.get(k) is None:
                    v[k] = self._field(k, self.ocr.rows(img, [(x0 + d, y0 - 2, x1 + d // 2, y1 + 2)], zoom)[0])
        for k in ("plays", "discards"):
            x0, y0, x1, y1 = BOX[k]
            for d, zoom in ((-16, 2.5), (16, 3.0), (30, 2.0), (-30, 4.0), (8, 4.0)):
                if v.get(k) is None:
                    v[k] = self._field(k, self.ocr.rows(img, [(x0 + d, y0 + 2, x1 - d, y1 - 2)], zoom)[0])
        if v["round"] is None and hint and re.sub(r".*/|\D", "", t["round"]) in ("", str(hint[1])):
            v["round"] = hint
        if (n := self.clues.read(img, BOX["clues"])) is not None:       # 字樣比文字辨識準：12 曾被讀成 72
            v["clues"] = n
        for k, n in self.points(img).items():
            v[k] = v[k] if n is None and v[k] is not None and self.nums.agrees(img, BOX[k], v[k]) else n       # 字樣差一點：和文字辨識一樣才算
        lost = [f"{k}「{t[k]}」" for k in BOX if v[k] is None and k != "deck"]       # 牌堆張數只供參考
        if lost:
            raise Unreadable("讀不到 " + "、".join(lost))
        n = v["count"][0]
        hand = []
        for i, left in enumerate(self.measure(img, n)):
            try:
                hand.append(self.card(img, left))
            except Unreadable as e:
                raise Unreadable(f"第 {i + 1} 張牌：{e}") from None
        return Table(tuple(hand), v["clues"], v["mine"], v["target"], *v["round"], v["plays"], v["discards"],
                     v["deck"][0] if v["deck"] else -1, *v["owned"])

    def seals_left(self, img):
        """牌桌右邊「火漆印章 1/2」的前一個數字；讀不到就丟 Unreadable。"""
        for zoom in (2.0, 2.5, 3.0, 1.5):
            for x0, y0, x1, y1, words in self.ocr.lines(img[SEALS[1]:SEALS[3], SEALS[0]:SEALS[2]], zoom):
                if m := re.search(r"章\D*([0-2oO])\s*/\s*2", words):
                    return int(m[1]) if m[1].isdigit() else 0
        raise Unreadable("讀不到火漆印章剩幾枚")

    def deck_total(self, img):
        """右下角「44/52」的後一個數字：現在整副牌幾張。讀不到就 None。"""
        x0, y0, x1, y1 = BOX["deck"]
        got = []
        for d, zoom in ((0, 2.0), (-20, 3.0), (0, 3.0), (-10, 4.0), (0, 2.5)):
            f = fraction(self.ocr.rows(img, [(x0 + d, y0 - 2, x1 - d, y1 + 2)], zoom)[0])
            if f and f[0] <= f[1] and 20 <= f[1] <= 99:
                got.append(f[1])
                if got.count(f[1]) >= 2:                          # 兩次一樣才算
                    return f[1]
        return None

    def selected(self, img, n, dy=0):
        """哪些牌浮起來了。"""
        out = []
        for i, left in enumerate(self.lefts(n)):
            x = round(left + WIDTH / 2)
            white = img[746 + dy:760 + dy, x - 20:x + 20].min(axis=2).mean() > 185
            white = white and img[958 + dy:972 + dy, x - 20:x + 20].min(axis=2).mean() < 150       # 下緣還是牌面：只是對手的白衣服，牌沒有浮起來
            # 混沌牌沒有白邊：上緣變灰、下緣露出桌面，才是浮起來
            if white or (_hsv(img, 746 + dy, 760 + dy, x - 20, x + 20)[0] <= 6 and _hsv(img, 958 + dy, 972 + dy, x - 30, x + 30)[0] > 60):
                out.append(i)
        return tuple(out)

    def preview(self, img):
        """選牌後上方顯示的 (牌型, 等級, 傳聞, 可信度)；讀不到就 None。"""
        name = self.ocr.rows(img, [PREVIEW["name"]])[0]
        hand = next((h for h in DATA["hands"] if h in name), None) or \
            next(iter(difflib.get_close_matches(re.sub(r"[\d級\s]", "", name), DATA["hands"], 1, 0.5)), None)
        if hand is None:
            return None
        c, m = digits(self.ocr, img, [PREVIEW["chips"], PREVIEW["mult"]])
        level = next((lv for lv in range(1, 40) if base_value(hand, lv) == (c, m)), None) or number(name)
        return (hand, level, *base_value(hand, level)) if level else None
    def shop(self, img):
        """(線索數, 已有知情者, 上限, 商品列表)。"""
        full = [i for i, (x, y) in enumerate(CELLS)              # 購買鈕上有亮字才是有商品
                if (img[y + 176:y + 206, x + 420:x + 478].min(axis=2) > 135).sum() > 80]
        boxes = {"clues": SHOP_CLUES, "owned": SHOP_OWNED} | \
            {i: (CELLS[i][0] + 150, CELLS[i][1] + 6, CELLS[i][0] + 345, CELLS[i][1] + 42) for i in full}
        v = {}
        for zoom in (2.0, 2.5, 1.5, 3.0):
            todo = [k for k in boxes if not v.get(k) and v.get(k) != 0]
            if not todo:
                break
            for k, text in zip(todo, self.ocr.rows(img, [boxes[k] for k in todo], zoom)):
                v[k] = number(text) if k == "clues" else self._field(k, text) if k == "owned" else re.sub(r"[^\u4e00-\u9fff]", "", text)
        for k, d, zoom in ((k, d, z) for k in ("clues", "owned") for d in (4, 8, -4) for z in (2.0, 3.0, 4.0)):
            if v[k] is None:                                    # 換個裁切範圍再試
                x0, y0, x1, y1 = boxes[k]
                text = self.ocr.rows(img, [(x0 + d, y0 + d // 4, x1 - d, y1 - d // 4)], zoom)[0]
                v[k] = number(text) if k == "clues" else self._field(k, text)
        if (n := self.clues.read(img, SHOP_CLUES)) is not None:
            v["clues"] = n
        lost = [k for k in ("clues", "owned") if v[k] is None]        # 名稱讀不到的商品之後當成不認得
        if lost:
            raise Unreadable("商店讀不到 " + "、".join(lost))
        clues, owned = v["clues"], v["owned"]
        spots = [(CELLS[i][0] + 382, CELLS[i][1] + 176, CELLS[i][0] + 412, CELLS[i][1] + 206) for i in full]
        prices = {}
        for i, spot, a in zip(full, spots, digits(self.ocr, img, spots)):
            b = self.tags.read(img, spot)                        # 兩種讀法互相核對，不一樣就當讀不到
            prices[i] = a if b is None else b if a in (None, b) else None
            if prices[i] is None:
                prices[i] = self.red_price(img, spot)
        items, red = [], {i for i, spot in zip(full, spots) if self.is_red(img, spot)}
        for i in red:                                          # 紅字是買不起：讀到的沒有比線索多，就是漏了字（12 讀成 2）
            if prices[i] is not None and prices[i] <= clues:
                prices[i] = 0
        for i in full:
            (x, y), name = CELLS[i], v[i]
            for zoom in (2.0, 2.5, 1.5, 3.0):                   # 幾格疊在一起讀，字會混到隔壁（博愛＋苦修→博苦愛修）：不是商品的名字就單獨重讀
                if exact_name(name):
                    break
                one = re.sub(r"[^\u4e00-\u9fff]", "", self.ocr.rows(img, [boxes[i]], zoom)[0])
                name = one if exact_name(one) or len(name) > 4 else name or one
            for zoom in (1.5, 2.0, 2.5, 3.0):                   # 名稱單獨讀不到：連同說明一起讀，取最上面那行
                if name:
                    break
                top = [l for l in self.ocr.lines(img[y:y + 172, x + 150:x + 490], zoom) if l[1] + l[3] / 2 < 42 and l[0] < 180]
                name = re.sub(r"[^\u4e00-\u9fff]", "", "".join(l[4] for l in sorted(top)))
            for zoom in (1.5, 2.0, 2.5, 3.0):
                body = "".join(l[4] for l in self.ocr.lines(img[y + 42:y + 172, x + 150:x + 490], zoom))
                it = self.item(i, name, prices[i], body)
                if it.kind != "informant" or not it.price or it.price - DATA["informants"][it.name].get("price", 0) == EXTRA.get(it.enchant, 0):
                    break
            else:                                               # 說明一直讀不到附魔：用價格差反推，對不到就照讀到的
                more = it.price - DATA["informants"][it.name].get("price", 0)
                guess = next((e for e, v in EXTRA.items() if v == more), None)
                it = replace(it, enchant=it.enchant or guess)
            if i in red and not it.price and it.kind == "informant":      # 紅字讀不到：價目表加附魔的價錢，也要真的買不起才用
                table = DATA["informants"][it.name].get("price", 0) + EXTRA.get(it.enchant, 0)
                it = replace(it, price=table if table > clues else 0)
            items.append(it)
        return clues, owned[0], owned[1], items

    @staticmethod
    def is_red(img, box):
        x0, y0, x1, y1 = box
        cut = img[y0:y1, x0:x1].astype(int)
        return ((cut[:, :, 2] > 120) & (cut[:, :, 2] - cut[:, :, :2].max(axis=2) > 50)).sum() >= 12

    def red_price(self, img, box):
        """線索不夠時價格是紅字：確定是紅的就換成白字再讀，讀不到回 0（買不起）；不是紅字回 None。"""
        x0, y0, x1, y1 = box
        if not self.is_red(img, box):
            return None
        again = img.copy()
        again[y0:y1, x0:x1] = img[y0:y1, x0:x1].max(axis=2)[..., None]
        return self.tags.read(again, box) or digits(self.ocr, again, [box])[0] or 0

    def owned_name(self, img, sell, like=0.6):
        """點開知情者後，說明框上的名字；sell 是「出售」兩個字的位置。讀不到就空字串。
        「○○之冠」只差兩個字，讀錯一個就會像到別位：有讀到一字不差的名字就用它，不然取最多次最像的；互相矛盾回空字串。"""
        y, words = sell[1] + sell[3] // 2, []
        for zoom in (2.0, 2.5, 1.5, 3.0):
            words.append(self.ocr.rows(img, [(460, y + 26, 636, y + 60)], zoom)[0])
            words += [l[4] for l in self.ocr.lines(img[y + 18:y + 66, 405:690], zoom)]
        words = [w for w in (re.sub(r"[^\u4e00-\u9fff]", "", w) for w in words) if w]
        exact = {w for w in words if w in DATA["informants"]}
        if exact:
            return exact.pop() if len(exact) == 1 else ""
        near = [n[0] for w in words if (n := difflib.get_close_matches(w, DATA["informants"], 1, like))]
        return max(set(near), key=near.count) if near and near.count(max(set(near), key=near.count)) * 2 > len(near) else ""

    def reroll_price(self, img):
        """更換要幾則線索（同一間店裡每換一次會變貴）。"""
        box = (612, 950, 637, 986)
        got = self.swap.read(img, box)
        return digits(self.ocr, img, [box])[0] if got is None else got

    @staticmethod
    def item(cell, name, price, body):
        name = plain_name(name)
        pools = {"informant": DATA["informants"], "lager": DATA["lagers"], "seal": DATA["seals"]}
        near = [name] if exact_name(name) else by_text(body)     # 名稱讀不清楚：先用效果原文認，再找最像的名字
        if not near:
            like = difflib.get_close_matches(name, [n for p in pools.values() for n in p], 2, 0.6)
            same = [difflib.SequenceMatcher(None, n, name).ratio() for n in like]
            near = [] if len(like) == 2 and same[0] == same[1] else like[:1]      # 兩個一樣像（各種「○○之冠」）就當不認得
        kind = next((k for k, p in pools.items() if near and near[0] in p), "unknown")
        fate = kind == "informant" and bool(re.search("無法賣|宿命|宿叩", body))       # 「宿命」會被讀成「宿叩」
        enchant = next((e for e in DATA["enchants"] if e != "宿命" and e in body), "宿命" if fate else None) if kind == "informant" else None
        return Item(cell, kind if price is not None else "unknown", near[0] if near else name, price or 0, enchant, body, fate)


def _plain(text):
    return re.sub(r"[^\u4e00-\u9fff\d]", "", re.split("目前(?:可信度|傳聞)|[恐狡愉狂]\\S[:：]|[:：]無法賣", text)[0])


def plain_name(name):
    """只留中文字，並換掉固定會讀錯的字：「結晶」常被讀成「結品」、「枷鎖」讀成「枷鎮」。"""
    name = re.sub(r"[^\u4e00-\u9fff]", "", name).translate(str.maketrans("品錬鋉煉鎮", "晶鍊鍊鍊鎖"))
    return ALIAS.get(name, name)


def exact_name(name):
    return any(plain_name(name) in DATA[k] for k in ("informants", "lagers", "seals"))


def by_text(body):
    """用效果原文找是哪一個商品，回傳 [名稱]；不夠像、或有兩個差不多像就回 []。"""
    if m := re.search(r"等級\D*(\d+)傳聞\D*(\d+)可信度", body):
        got = [n for n, h in DATA["lagers"].items() if DATA["hands"][h][2:] == [int(m[1]), int(m[2])]]
        return got if len(got) == 1 else []
    word = _plain(body)
    if len(word) < 8:
        return []
    rank = sorted(((difflib.SequenceMatcher(None, word, _plain(c["text"])).ratio(), n) for g in ("informants", "seals") for n, c in DATA[g].items()), reverse=True)
    return [rank[0][1]] if rank[0][0] >= 0.85 and rank[0][0] - rank[1][0] >= 0.1 else []


def buy_rect(cell):
    x, y = CELLS[cell]
    return x + 428, y + 180, 42, 22


def owned_rect(i, n):
    """商店左邊 n 位知情者的第 i 位。5 位以內間距固定，更多時會排密一點。"""
    return 315, 266 + round((63.7 if n <= 5 else 272 / (n - 1)) * i), 50, 24


def owned_informant(item):
    return Informant.fresh(item.name, item.enchant, item.fate)