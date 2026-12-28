"""讀畫面上的小數字：用實機畫面裁下來的 0~9 字樣比對（文字辨識會漏字，例如 8640 讀成 80）。"""
from pathlib import Path

import cv2
import numpy as np

SIZE = (30, 40)                     # 字樣統一的寬、高
MIN_SCORE, MIN_LEAD = 0.80, 0.04
LEFT = 0.55                         # 讀完後左邊那一格的像似度：空白和冒號最高 0.38，沒認出來的數字最低 0.64
TALL = (9, 22)                      # 數字在畫面上的高度範圍（像素）


def _parts(img, box, wide=False, cut_at=0.5):
    """框裡由左到右的亮字塊：[(x0, x1, 高, 字樣)]。wide：黏在一起的好幾個字（84）和筆畫斷掉的碎塊也算，只用來找最右邊在哪裡。
    cut_at：亮到什麼程度算是字，越小筆畫越粗。"""
    x0, y0, x1, y1 = box
    gray = cv2.resize(img[y0:y1, x0:x1].min(axis=2), None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    lo, hi = np.percentile(gray, 30), np.percentile(gray, 99.7)
    if hi - lo < 50:
        return []
    mask = (gray > lo + cut_at * (hi - lo)).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(mask)
    out = []
    for i in range(1, n):
        x, y, w, h, area = st[i]
        if not (4 if wide else TALL[0]) * 3 <= h <= TALL[1] * 3 or w > h * 1.1 and not wide or area < (30 if wide else 60):
            continue                                                # 逗號、冒號、分隔線、圖示
        cut = np.where(cv2.dilate((lab[y:y + h, x:x + w] == i).astype(np.uint8), np.ones((3, 3))) > 0, gray[y:y + h, x:x + w], lo)
        scale = SIZE[1] / h
        g = cv2.resize(cut.astype(np.float32), (max(1, min(SIZE[0], round(w * scale))), SIZE[1]), interpolation=cv2.INTER_AREA)
        pad = SIZE[0] - g.shape[1]
        out.append((x / 3, (x + w) / 3, h / 3, np.pad(g, ((0, 0), (pad // 2, pad - pad // 2)), constant_values=lo)))
    return sorted(out, key=lambda p: p[0])


def _like(a, b):
    a, b = a - a.mean(), b - b.mean()
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))


class Digits:
    def __init__(self, samples):
        """samples: [(圖, 框, "1500")]，框裡最右邊那幾個字塊就是這串數字。"""
        self.known = {}
        for img, box, text in samples:
            parts = _parts(img, box)[-len(text):]
            if len(parts) != len(text):
                raise ValueError(f"數字樣本 {text} 只切出 {len(parts)} 塊")
            for p, d in zip(parts, text):
                self.known.setdefault(d, []).append(p[3])

    def read(self, img, box):
        """框裡最右邊那串數字；有任何一個字不確定就 None。2K、4K 縮小後筆畫會變細、斷掉，所以筆畫切粗一點也各讀一次，門檻一樣；
        讀到的要都相同。單獨一個 1 不算：斷掉的 3 右半邊會像 1，價格也沒看過 1。"""
        got = {n for cut_at in (0.5, 0.4, 0.32) if (n := self._scan(img, box, cut_at)) is not None}
        return got.pop() if len(got) == 1 and got != {1} else None

    def _scan(self, img, box, cut_at):
        text, edge, height = "", None, None
        for x0, x1, h, glyph in reversed(_parts(img, box, cut_at=cut_at)):
            if edge is not None and (edge - x1 > 9 or abs(h - height) > 2.5):       # 隔太遠或大小不同：不是同一串
                break
            rank = sorted(((max(_like(glyph, k) for k in ks), d) for d, ks in self.known.items()), reverse=True)
            if rank[0][0] < MIN_SCORE or rank[0][0] - rank[1][0] < MIN_LEAD:
                if edge is None or rank[0][0] >= MIN_SCORE - 0.1:
                    return None
                break                                                # 數字左邊的中文字
            text, edge, height = rank[0][1] + text, x0, h
        return int(text) if text else None

HALF = 4.7                          # 半個數字寬
TALL_SLACK = 3                      # 上下容許差幾格（放大三倍後，3 格是 1 像素）
PITCH = 11                          # 「我方：1500」那排是等寬數字，每格 11 像素


class Points:
    """讀「我方／對方」後面的分數：數字太小會黏在一起，所以從最右邊照固定間距一格一格比。"""

    def __init__(self, samples):
        self.known = {}
        for img, box, text in samples:
            strip, right = self._strip(img, box)
            for k, d in enumerate(reversed(text)):
                self.known.setdefault(d, []).append(self._cell(strip, right - k * PITCH))

    @staticmethod
    def _strip(img, box):
        """放大三倍的一排字，和最右邊那個字的中心。"""
        x0, y0, x1, y1 = box
        gray = cv2.resize(img[y0:y1, x0:x1].min(axis=2), None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC).astype(np.float32)
        parts = _parts(img, box, wide=True)
        if not parts:
            return gray, None
        a, b, h, _ = parts[-1]
        return gray, (a + b) / 2 if h >= TALL[0] and b - a <= h * 1.1 else b - HALF      # 黏住或斷掉的字：從右緣往回推半個字

    @staticmethod
    def _cell(strip, center, grow=0, tall=0):
        a = round(center * 3) - 16 - grow
        return strip[6 - tall:len(strip) - 6 + tall, max(0, a):a + 32 + 2 * grow] if a + 32 > 0 else strip[:0, :0]

    def _rank(self, area):
        """這一格最像哪個數字：[(相似度, 數字, 左右偏多少)]，最像的在前面。"""
        rank = []
        for d, ks in self.known.items():
            hits = [cv2.minMaxLoc(cv2.matchTemplate(area, k, cv2.TM_CCOEFF_NORMED))[1::2] for k in ks if k.shape[1] == 32]
            s, at = max(hits, key=lambda h: h[0])
            rank.append((s, d, at[0] - 5))
        return sorted(rank, reverse=True)

    @staticmethod
    def _beside(img, box, center):
        """最左邊那個數字的左邊，緊貼著別的字嗎（分數放大的動畫中，421 只對得上 1）。冒號離數字有 20 像素。"""
        left = center + PITCH - HALF
        return any(h >= TALL[0] and a < left - 1.5 and b > left - 13 for a, b, h, _ in _parts(img, box, wide=True))

    def _more(self, strip, center):
        """讀完的數字左邊還有像數字的字嗎（155,534 會在逗號停下，只讀到 534）。"""
        near = self._cell(strip, center, 5, TALL_SLACK)
        if near.shape[1] >= 32 and near.std() >= 8 and self._rank(near)[0][0] > LEFT:
            return True
        end = round(center * 3) + 16
        area = strip[6 - TALL_SLACK:len(strip) - 6 + TALL_SLACK, max(0, end - 32 - 3 * PITCH):max(0, end)]
        return area.shape[1] >= 32 and area.std() >= 8 and self._rank(area)[0][0] > 0.75

    def read(self, img, box):
        """2K、4K 縮成 1920x1080 後，字會上下差不到一個像素，所以容許偏移再讀一次，門檻一樣。
        原本讀不到、或只讀到後半段（1120 讀成 0）時才用第二次的，其他照原本的。"""
        n, again = self._scan(img, box), self._scan(img, box, TALL_SLACK)
        return again if n is None or again is not None and str(again).endswith(str(n)) else n

    def _scan(self, img, box, tall=0):
        strip, center = self._strip(img, box)
        text = ""
        while center is not None and center > PITCH / 2:
            area = self._cell(strip, center, 5, tall)
            if area.shape[1] < 32 or area.std() < 8:
                break
            rank = self._rank(area)
            if rank[0][0] < 0.80:
                if not text or rank[0][0] > LEFT:           # 最右邊就認不出，或左邊還有像數字的字：整串不算
                    return None
                break                                        # 碰到冒號、中文字：讀完了
            if rank[0][0] - rank[1][0] < 0.03:
                return None
            text, center = rank[0][1] + text, center + (rank[0][2] if not text else rank[0][2] * 0.5) / 3 - PITCH
        if tall and text and (self._beside(img, box, center) or self._more(strip, center)):
            return None
        return int(text) if text and (text == "0" or text[0] != "0") else None

    def agrees(self, img, box, number):
        """文字辨識讀到 number，字樣也這樣認為嗎：每一格最像的都要是那個數字，而且左邊沒有漏掉的字。
        兩種讀法互相核對，所以每個字的門檻可以低一點。"""
        strip, center = self._strip(img, box)
        text = str(number)
        for i, d in enumerate(reversed(text)):
            if center is None or center <= PITCH / 2:
                return False
            area = self._cell(strip, center, 5, TALL_SLACK)
            if area.shape[1] < 32 or area.std() < 8:
                return False
            rank = self._rank(area)
            if rank[0][1] != d or rank[0][0] < 0.72 or rank[0][0] - rank[1][0] < 0.08:
                return False
            center += (rank[0][2] * (0.5 if i else 1)) / 3 - PITCH
        return not self._more(strip, center) and not self._beside(img, box, center)


class Clues:
    """線索數：單獨一個數字時文字辨識常讀不到。用實機截圖切出來的白色數字字樣比對（clue_digits.npz）。"""

    def __init__(self):
        d = np.load(Path(__file__).with_name("clue_digits.npz"))
        self.known = [(i, float(r), str(n)) for i, r, n in zip(d["img"], d["ratio"], d["name"])]

    @staticmethod
    def cut(img):
        """切出一個個白色數字，縮成一樣大：[(圖, 寬高比)]。"""
        low = img.min(axis=2)
        on, out, start = (low > 110).sum(axis=0) > 0, [], None
        for x, v in enumerate([*on, False]):
            if v and start is None:
                start = x
            elif not v and start is not None:
                ys = np.where((low[:, start:x] > 110).any(axis=1))[0]
                h = ys[-1] - ys[0] + 1
                if h >= 10 and x - start >= 3:
                    out.append((cv2.resize(low[ys[0]:ys[-1] + 1, start:x], (16, 24), interpolation=cv2.INTER_AREA).astype(np.float32), (x - start) / h))
                start = None
        return out

    def read(self, img, box, need=0.8, lead=0.06):
        """任何一個字不夠像就回 None。"""
        x0, y0, x1, y1 = box
        text = ""
        for g, ratio in self.cut(img[y0:y1, x0:x1]):
            best = {}
            for k, r, n in self.known:
                best[n] = max(best.get(n, -9), _like(g, k) - abs(ratio - r))
            rank = sorted(best.items(), key=lambda kv: -kv[1])
            if rank[0][1] < need or rank[0][1] - rank[1][1] < lead:
                return None
            text += rank[0][0]
        return int(text) if 0 < len(text) <= 3 else None
