"""紅藤秘弈的畫面辨識：沿用每日領獎的 Eyes，範本用自己的，另外借它的主畫面、Esc 選單、城中動向和危險視窗範本。"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _p in (ROOT / "daily", ROOT / "coffee"):
    if str(_p) not in sys.path:
        sys.path.append(str(_p))

import cv2  # noqa: E402

import daily_vision  # noqa: E402
from daily_vision import Eyes, Hit, load_labels, read_image  # noqa: E402,F401

TEMPLATES, LABELS = HERE / "templates", HERE / "labels.yaml"
BORROW = ("world", "page_menu", "menu_city", "page_city", *daily_vision.DIALOG)
PAGES = ("page_menu", "page_city", "page_affairs", "page_map", "page_rivals", "page_stages", "world")
WORLD_SCORE = 0.65      # 背景很亮時聊天圖示只有約 0.74；不是大世界的畫面實測最高約 0.4
LOST = re.compile("失敗|[競兢].?敗")
WON = re.compile("成功|[競兢].{0,2}功")
MATCH = {"score": 0.82, "ask_score": 0.70, "color_dist": 20.0}


def hide_uid(img):
    """存檔前遮掉左下角的 UID（任何大小的整張遊戲畫面）；裁過的小圖不動。"""
    h, w = img.shape[:2]
    if w < 1200 or abs(w / h - 16 / 9) > 0.01:
        return img
    img = img.copy()
    img[round(h * 1051 / 1080):, :round(w * 330 / 1920)] = 0
    return img


# 個人資訊在哪裡（1920x1080 的座標）：左下角的 UID；主選單的頭像、稱號、暱稱，含開關選單時的移動範圍
UID_BOX, NAME_BOX = (0, 1031, 330, 1080), (350, 145, 860, 300)


def personal(x, y, w, h):
    """這個範圍有沒有碰到個人資訊的位置。"""
    return any(x < x1 and x0 < x + w and y < y1 and y0 < y + h for x0, y0, x1, y1 in (UID_BOX, NAME_BOX))


def private(img, low=NAME_BOX[3]):
    """要傳給別人的圖：塗黑個人資訊，任何 16:9 的大小都照比例。位置不確定（不是 16:9，或畫面裡有黑邊）回 None，不能傳。
    開選單的動畫途中認不出是哪一頁，所以不管什麼畫面都塗。low：暱稱那塊塗到哪裡。"""
    h, w = img.shape[:2]
    if w < 640 or h < 360 or abs(w / h - 16 / 9) > 0.01:
        return None
    dark, a, b = img.max(axis=2) <= 16, max(1, round(h * 0.03)), max(1, round(w * 0.03))
    top, bottom, left, right = (float(e.mean()) > 0.97 for e in (dark[:a], dark[-a:], dark[:, :b], dark[:, -b:]))
    if top and bottom or left and right:
        return None
    img = img.copy()
    for x0, y0, x1, y1 in (UID_BOX, (*NAME_BOX[:3], low)):
        img[int(y0 * h / 1080):-(-y1 * h // 1080), int(x0 * w / 1920):-(-x1 * w // 1920)] = 0
    return img


def save_pic(path, img):
    """整張遊戲畫面一律用這個存。"""
    cv2.imencode(Path(path).suffix, hide_uid(img))[1].tofile(str(path))


class ScarletEyes(Eyes):
    def __init__(self, match=MATCH):
        super().__init__(match, TEMPLATES, labels=LABELS)
        daily = Eyes(match)
        lost = [n for n in BORROW if n not in daily.t]
        if lost:
            raise FileNotFoundError(f"每日領獎少了範本：{'、'.join(lost)}")
        for n in BORROW:
            self.t[n], self.lab[n] = daily.t[n], daily.lab[n]
            if n in daily.rois:
                self.rois[n] = daily.rois[n]

    def page(self, img):
        """目前在哪一頁；認不得就回 None。"""
        for p in PAGES[:-1]:
            if self.normal(img, p):
                return p
        hit = self.find(img, "world", WORLD_SCORE)
        return "world" if hit and self.ratio(img, hit) >= daily_vision.DIM_MIN else None

    def near(self, img, name, rect, pad=16):
        """滑鼠移上去後按鈕會放大、移動一點：在原位附近用幾種大小再找一次，找不到回 None。"""
        x, y, w, h = rect
        x0, y0 = max(0, x - pad), max(0, y - pad)
        area, best = img[y0:y + h + pad, x0:x + w + pad], None
        for s in (1.0, 1.025, 1.05, 1.075, 1.1):
            t = cv2.resize(self.t[name], None, fx=s, fy=s, interpolation=cv2.INTER_LINEAR)
            res = self._map(area, t)
            if res is not None:
                _, v, _, (dx, dy) = cv2.minMaxLoc(res)
                if best is None or v > best[0]:
                    best = v, (x0 + dx, y0 + dy, t.shape[1], t.shape[0])
        return best[1] if best and best[0] >= 0.8 else None

    def phase(self, img):
        """牌局裡的哪一種畫面：table 牌桌、shop 商店、win 過關、choice 結算或紅藤盡頭、final 整局結束、reward 領獎、done 領完、round 回合開始、continue 其他要點空白處的頁；都不是回 None。"""
        if self.button(img, "tb_settle") and self.button(img, "tb_endless"):
            return "choice"
        if self.button(img, "rw_claim"):
            return "reward"
        if self.button(img, "rw_exit") and self.button(img, "rw_again"):
            return "done"
        if self.find(img, "tb_final", 0.8):
            return "final"
        for name in ("tb_table", "tb_shop"):
            if self.normal(img, name):
                return name[3:]
        if not self.find(img, "tb_continue", 0.75):          # 這行字會淡入淡出，不看亮度
            return None
        return next((n[3:] for n in ("tb_win", "tb_round") if self.find(img, n, 0.8)), "continue")

    def title(self, img, ocr):
        """整局結束頁中間的標題，放大單獨讀（「競祕失敗」整頁辨識常讀不到）。"""
        return "".join("".join(ocr.rows(img, [self._roi("tb_final")], z)) for z in (2.0, 3.0)).replace(" ", "")

    def lost_exit(self, img, ocr):
        """輸局結算頁上「退出」的位置，不是那一頁就 None。"""
        return self.lost_buttons(img, ocr).get("退出")

    def lost_buttons(self, img, ocr):
        """輸局結算頁的按鈕 {名稱: 位置}：標題、「退出」「重新挑戰」都認到才算；領完後沒有「領取獎勵」。不是那一頁回空的。"""
        return self._end(img, ocr, LOST)

    def won_buttons(self, img, ocr):
        """重打已經過關的難度，贏了會是和輸局一樣的版面：「跳過並退出」（這裡也叫「退出」）「重新挑戰」「領取獎勵」。"""
        return self._end(img, ocr, WON)

    def _end(self, img, ocr, title):
        y0, y1 = self._roi("rw_exit")[1::2]
        got = {re.sub("^跳過[並并]?退出$", "退出", l[4].replace(" ", "")): l[:4] for l in ocr.lines(img[y0:y1], 2.0)}
        if not {"退出", "重新挑戰"} <= set(got) or not title.search(self.title(img, ocr)):
            return {}
        return {n: (x, y + y0, max(w, 20), max(h, 12)) for n, (x, y, w, h) in got.items() if n in ("退出", "重新挑戰", "領取獎勵")}

    def lost_page(self, img, ocr):
        """輸局的兩頁之一：先是「競祕失敗」加「點選空白處繼續」，再來是結算頁。"""
        return bool(self.lost_exit(img, ocr) or self.find(img, "tb_goon", 0.75) and LOST.search(self.title(img, ocr)))

    def level(self, img):
        """選難度頁右邊寫的是第幾個難度（1～8）。「III」和「IV」很像，要最像的那個明顯勝出才算，否則回 None。"""
        return self.best(img, "diff_")

    def tiers(self, img, count):
        """選難度頁左邊清單前 count 格：done 綠勾（過關了）、lock 鎖頭（還沒解鎖）、open 空的（可以打、還沒過）。有一格認不清楚就回 None。
        實測 11 張：綠勾的綠色占 3.9% 以上、其他是 0；鎖頭相似度 0.74 以上、空的 0.11 以下。"""
        out = []
        for i in range(count):
            y = round(180 + 110.4 * i)
            cell = img[y - 32:y + 32, 72:134]
            h, s, v = cv2.split(cv2.cvtColor(cell, cv2.COLOR_BGR2HSV))
            green = float(((h > 30) & (h < 50) & (s > 110) & (v > 90)).mean())
            lock = float(cv2.matchTemplate(cell, self.t["st_lock"], cv2.TM_CCOEFF_NORMED).max())
            now = "done" if green > 0.02 and lock < 0.6 else "lock" if green < 0.005 and lock > 0.6 else "open" if green < 0.005 and lock < 0.3 else None
            if now is None:
                return None
            out.append(now)
        return tuple(out)

    def rival(self, img):
        """選對手頁現在是第幾位（1～6，照 rivals.yaml 的 order）；換人的動畫中認不清楚回 None。"""
        return self.best(img, "rival_")

    def best(self, img, kind):
        got = sorted(((h.score if (h := self.find(img, n, 0.1)) else 0, int(n[len(kind):])) for n in self.t if n.startswith(kind)), reverse=True)
        return got[0][1] if got[0][0] >= 0.85 and got[0][0] - got[1][0] >= 0.1 else None

    def button(self, img, name):
        """按鈕現在的位置（一般或滑鼠停在上面放大的樣子），沒有就 None。"""
        hit = self.normal(img, name)
        if hit:
            return hit.rect
        x0, y0, x1, y1 = self._roi(name)
        return self.near(img, name, (x0, y0, x1 - x0, y1 - y0), 0)

    def home(self, img):
        """初始畫面（大世界）：左上角有小地圖。小地圖的內容會變，所以認旁邊固定的 H、J 圖示。"""
        return self.page(img) == "world" and all(self.find(img, n, 0.7) for n in ("map_h", "map_j"))

    def prompt(self, img):
        """看到「F｜紅藤祕弈」：F 鍵和文字都要在，而且在同一排。"""
        a, b = self.find(img, "key_f", 0.8), self.find(img, "prompt_table", 0.75)
        return bool(a and b and abs((a.rect[1] + a.rect[3] / 2) - (b.rect[1] + b.rect[3] / 2)) < 12)