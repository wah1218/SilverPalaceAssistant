"""畫面辨識。所有函式收「正規化成 1920x1080 的 BGR 圖」，回傳的座標也在這個座標系。

搜尋範圍（ROI）只是縮小尋找的區域；實際位置都由範本比對或顏色分析得出。
"""
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

W, H = 1920, 1080
TEMPLATES = Path(__file__).resolve().parent / "templates"

NAMES = {
    "bean_fruity": "果香型", "bean_winey": "酒香型", "bean_woody": "木香型",
    "cup_small": "小杯", "cup_medium": "中杯", "cup_large": "大杯",
    "milk": "牛奶", "ice": "冰塊", "hot_water": "熱水",
    "syrup_vanilla": "經典香草", "syrup_hazelnut": "馥郁榛果", "syrup_caramel": "琥珀焦糖",
    "snow_top": "雪頂",
}
PAGE = {
    "step1": [k for k in NAMES if k.startswith(("bean_", "cup_"))],
    "step2": [k for k in NAMES if not k.startswith(("bean_", "cup_"))],
}
SCREEN_TEMPLATES = ("settle_title", "settle_hint", "claim", "skip_exit", "retry2", "exit2", "refill_title", "quit_title",
                    "quit_btn", "close_x", "f_key", "f_label", "lobby_tab_idle")
ICON_SCALES =(0.75, 0.77, 0.79)      # 訂單圖示相對於面板圖示的大小
SLOT_X, SLOT_STEP, SLOTS = 202, 101, 4    # SLOT_X 只是舊值，留給別的程式；實際的欄位由咖啡豆圖示找到的位置決定
ORDER_BAND = (60, 190, 400, 830)          # 找訂單第一欄（咖啡豆）的範圍
CELL_SCALES = (1.0, 0.97, 1.03, 0.94, 1.06)
TIMER_BAND = (560, 40, 1360, 140)         # 找計時條的範圍
BAR_MIN_W, BAR_H = 250, (4, 12)           # 計時條候選至少多長、多粗
BAR_SIZE = (372, 5)                       # 計時條內側的大小（換算成 1920x1080 後固定）；長度差太多就是連到背景了，不算
BAR_AT = (774, 85, 1146, 90)              # 1920x1080 版面時計時條的位置：先看這裡，對不上再從畫面找
STAMINA_BAND = (1450, 15, 1910, 115)      # 找右上角「空閒行程 目前/上限」的範圍
BEAN_DX = {"bean_fruity": -3, "bean_winey": -5, "bean_woody": -4}   # 咖啡豆圖示的中心比格子中心偏左幾像素
DIGIT_PITCH = 13                         # 空閒行程數字的間距
BLANK_FROM_HINT = (-180, -180, 360, 120)  # 「點選空白處繼續」上方的空白區：相對於提示字中心 x、上緣 y 的 (dx, dy, 寬, 高)


def content_box(frame):
    """畫面不是 16:9 時，遊戲可能在上下或左右補黑邊。黑邊都是純黑才回傳中間 16:9 的 (x, y, 寬, 高)，否則 None。"""
    h, w = frame.shape[:2]
    if w / h > W / H:
        cw, ch = round(h * W / H), h
    else:
        cw, ch = w, round(w * H / W)
    x, y = (w - cw) // 2, (h - ch) // 2
    bars = (frame[:, :x], frame[:, x + cw:]) if cw < w else (frame[:y], frame[y + ch:])
    if min(b.shape[0] * b.shape[1] for b in bars) == 0:
        return None
    black = all(float((b.max(axis=2) <= 12).mean()) > 0.995 for b in bars)
    return (x, y, cw, ch) if black else None


# 地板很亮時，左下角半透明的聊天圖示會被洗白（像似度掉到 0.5），改看三個不透明的小圖示：
# 小地圖旁的 H、J，和左下角 Enter 鍵的裡面。三個都要清楚、亮度也正常；被選單、視窗蓋住或變暗就不會過
HUD = (("nav_map_h", None, 300, 25, 370, 85), ("nav_map_j", None, 60, 170, 125, 230), ("nav_world", (54, 5, 112, 27), 0, -100, 300, -5))
HUD_SCORE, HUD_LIGHT = 0.85, (0.75, 1.25)
_hud = {}


def hud(img):
    """大世界的三個小圖示：[(像似度, 亮度比例, 位置)]，順序是 H、J、Enter 鍵。每日、咖啡、紅藤、一鍵自動化共用。"""
    out = []
    for name, cut, x0, y0, x1, y1 in HUD:
        if name not in _hud:
            t = read_image(TEMPLATES / f"{name}.png")
            _hud[name] = t[cut[1]:cut[3], cut[0]:cut[2]] if cut else t
        t, h = _hud[name], img.shape[0]
        y0, y1 = (y + h if y < 0 else y for y in (y0, y1))
        area = img[max(0, y0):max(0, y1), x0:x1]
        if area.shape[0] < t.shape[0] or area.shape[1] < t.shape[1]:
            out.append((0.0, 0.0, (x0, max(0, y0), t.shape[1], t.shape[0])))
            continue
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(area, t, cv2.TM_CCOEFF_NORMED))
        spot = area[y:y + t.shape[0], x:x + t.shape[1]]
        out.append((float(score), float(spot.mean() / t.mean()), (x0 + x, y0 + y, t.shape[1], t.shape[0])))
    return out


def hud_clear(img):
    """三個小圖示都清楚而且亮度正常。只說「沒被蓋住」，有沒有別的頁面或視窗由呼叫的人再確認。"""
    return all(s >= HUD_SCORE and HUD_LIGHT[0] <= light <= HUD_LIGHT[1] for s, light, _ in hud(img))


def is_16_9(w, h):
    return abs(w / h - W / H) <= 0.03


class Layout:
    """任何比例的畫面 <-> 1920x1080 虛擬畫面。辨識都在虛擬畫面上做，點擊再用 to_screen 換回真正的像素。

    mode：
    - "fit"：16:9，或有黑邊時中間那塊 16:9（box）。等比例縮放，和 normalize 一樣。
    - "stretch"：整個畫面直接拉成 16:9（遊戲把介面拉伸時）。
    - "anchor"：介面等比例縮放、靠邊對齊（最常見）。比 16:9 寬時依高度縮放，畫面切成左、中、右三段，
      分別靠左、置中、靠右；比 16:9 高時依寬度縮放，切成上、中、下三段。splits 是虛擬畫面上的分界線。
    非 16:9 時實際是哪一種要看遊戲，用 candidates() 列出全部，再挑認得出畫面的那個。
    """

    def __init__(self, w, h, mode="fit", box=None, splits=None):
        self.w, self.h, self.mode = w, h, mode
        self.box = box or (0, 0, w, h)
        self.segs = []                           # (虛擬起點, 虛擬終點, 實際起點)，anchor 才用
        if mode == "anchor":
            wide = w / h > W / H
            if isinstance(splits, dict):
                splits = splits.get("wide" if wide else "tall")
            self.wide = wide
            self.s = h / H if wide else w / W
            extra = (w / self.s - W) if wide else (h / self.s - H)
            a, b = splits or ((640, 1280) if wide else (360, 720))
            size = W if wide else H
            self.segs = [(0, a, 0.0), (a, b, extra / 2), (b, size, extra)]

    def __repr__(self):
        return f"Layout({self.w}x{self.h}, {self.mode})"

    def to_virtual(self, frame):
        """實際畫面 -> 1920x1080 BGR。"""
        if self.mode != "anchor":
            x, y, w, h = self.box
            crop = frame[y:y + h, x:x + w]
            if (w, h) == (W, H):
                return crop.copy() if self.mode == "fit" and (x, y) != (0, 0) else crop
            return cv2.resize(crop, (W, H), interpolation=cv2.INTER_AREA if w > W else cv2.INTER_CUBIC)
        out = np.empty((H, W, 3), np.uint8)
        for a, b, off in self.segs:
            lo, hi = round((a + off) * self.s), round((b + off) * self.s)
            if self.wide:
                part, size = frame[:, lo:hi], (b - a, H)
                out[:, a:b] = cv2.resize(part, size, interpolation=cv2.INTER_AREA if self.s > 1 else cv2.INTER_CUBIC)
            else:
                part, size = frame[lo:hi], (W, b - a)
                out[a:b] = cv2.resize(part, size, interpolation=cv2.INTER_AREA if self.s > 1 else cv2.INTER_CUBIC)
        return out

    def to_screen(self, vx, vy):
        """虛擬座標 -> 實際畫面裡的像素位置（相對於畫面左上角）。"""
        if self.mode != "anchor":
            x, y, w, h = self.box
            return x + vx * w / W, y + vy * h / H
        v = vx if self.wide else vy
        off = next((o for a, b, o in self.segs if v < b), self.segs[-1][2])
        return ((vx + off) * self.s, vy * self.s) if self.wide else (vx * self.s, (vy + off) * self.s)

    @staticmethod
    def candidates(frame, splits=None):
        """可能的版面，最可能的放前面。16:9 只有一種；有純黑邊也只有一種；其他比例列出靠邊對齊和拉伸。"""
        h, w = frame.shape[:2]
        if is_16_9(w, h):
            return [Layout(w, h)]
        box = content_box(frame)
        if box:
            return [Layout(w, h, "fit", box)]
        return [Layout(w, h, "anchor", splits=splits), Layout(w, h, "stretch")]


@dataclass
class Item:
    rect: tuple            # 可點的範圍 x, y, w, h
    selected: bool
    score: float


@dataclass
class Slot:
    item: str | None       # None = 有東西但認不出來
    score: float
    margin: float
    rect: tuple


@dataclass
class Order:
    y: int
    slots: list

    @property
    def items(self):
        return [s.item for s in self.slots if s.item]

    @property
    def certain(self):
        return all(s.item for s in self.slots)

    def text(self):
        return "＋".join(NAMES.get(s.item, "？") for s in self.slots)


@dataclass
class Gauge:
    x0: int
    x1: int
    inner: tuple           # 亮黃色區 (上, 下)
    outer: tuple           # 含兩側深黃色的範圍 (上, 下)
    arrow: float | None    # 箭頭尖端的 y


@dataclass
class Screen:
    # lobby / lobby_other / step1 / step2 / gauge / ingame / settle / settle_tap / reward / reward_done
    # / refill / quit / unknown
    kind: str
    timer: float | None = None
    label: str | None = None
    start: tuple | None = None
    tab: tuple | None = None
    next_lit: bool = False
    panel: dict = field(default_factory=dict)
    gauge: Gauge | None = None
    buttons: dict = field(default_factory=dict)   # 這個畫面上找到的按鈕：名稱 -> (x, y, w, h)


def read_image(path, flag=cv2.IMREAD_COLOR):
    return cv2.imdecode(np.fromfile(str(path), np.uint8), flag)


def normalize(frame):
    h, w = frame.shape[:2]
    if abs(w / h - W / H) > 0.03:
        raise ValueError(f"遊戲畫面是 {w}×{h}，不是 16:9，目前不支援")
    if (w, h) == (W, H):
        return frame
    return cv2.resize(frame, (W, H), interpolation=cv2.INTER_AREA if w > W else cv2.INTER_CUBIC)


def _crop(img, roi):
    x0, y0, x1, y1 = roi
    return img[max(0, y0):y1, max(0, x0):x1]


class Vision:
    def __init__(self, match, folder=TEMPLATES):
        self.cfg = match
        self.t = {p.stem: read_image(p, cv2.IMREAD_UNCHANGED) for p in Path(folder).glob("*.png")}
        missing = ({f"{a}_{k}" for k in NAMES for a in ("cell", "icon")} | set(SCREEN_TEMPLATES)) - set(self.t)
        if missing or "arrow" not in self.t:
            raise FileNotFoundError("缺少範本，請先執行 make_templates.py")
        self.icons = {k: [self._scaled_icon(self.t[f"icon_{k}"], s) for s in ICON_SCALES] for k in NAMES}
        a = self.t["arrow"]
        self.arrow_mask = (a[:, :, 3] > 0).astype(np.float32)
        self.arrow_color = np.median(a[a[:, :, 3] > 0][:, :3], axis=0)
        ys = np.nonzero(self.arrow_mask[:, -4:].any(axis=1))[0]
        self.arrow_tip = float(ys.mean())       # 尖端在範本裡的高度
        self._cells = {}                        # 上次找到的格子位置，先在附近找，省時間
        self._bar = BAR_AT                      # 上次找到的計時條位置

    @staticmethod
    def _scaled_icon(rgba, s):
        bgr = cv2.resize(rgba[:, :, :3], None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        mask = cv2.resize(rgba[:, :, 3], (bgr.shape[1], bgr.shape[0])) > 200
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
        return bgr.astype(np.float32), mask, lab

    # ---- 一般範本 ----
    def find(self, img, name, roi, scales=(1.0,)):
        """回傳 (分數, (x, y, w, h))。"""
        src, best = _crop(img, roi), (-1.0, None)
        for s in scales:
            t = self.t[name][:, :, :3]
            if s != 1.0:
                t = cv2.resize(t, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            if t.shape[0] > src.shape[0] or t.shape[1] > src.shape[1]:
                continue
            _, v, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(src, t, cv2.TM_CCOEFF_NORMED))
            if v > best[0]:
                best = (float(v), (x + max(0, roi[0]), y + max(0, roi[1]), t.shape[1], t.shape[0]))
            if v > 0.95:          # 已經幾乎完全一樣，不用再試其他大小
                break
        return best

    # ---- 整體畫面 ----
    def classify(self, img, with_panel=True):
        thr = self.cfg["screen_score"]
        ts = self.timer(img)
        for step, roi in (("step1", (1400, 130, 1700, 205)), ("step2", (1400, 130, 1700, 205))):
            if self.find(img, f"panel_{step}", roi, (1.0, 0.97, 1.03))[0] >= thr:
                label = self.label(img)
                if label and label != step:
                    # 換頁動畫中：右邊面板已經換了，左下角還是上一步，先不要動作
                    return Screen("ingame", timer=ts, label=label)
                sc = Screen(step, timer=ts, label=step, next_lit=self.next_lit(img))
                if with_panel:
                    sc.panel = self.panel(img, step)
                return sc
        hit = lambda name, roi: (lambda r: r[1] if r[0] >= thr else None)(self.find(img, name, roi))
        if ts is None:
            # 視窗類放最前面：它們會蓋在其他畫面上
            if hit("refill_title", (440, 250, 720, 330)):
                return Screen("refill")
            if hit("quit_title", (850, 380, 1070, 450)):
                b = hit("quit_btn", (960, 600, 1300, 680))
                return Screen("quit", buttons={"quit": b} if b else {})
        if self.find(img, "lobby_title", (70, 30, 260, 100))[0] >= thr:
            s, start = self.find(img, "lobby_start", (1440, 890, 1860, 990), (1.0, 0.97, 1.03))
            busy, tab = self.find(img, "lobby_tab_busy", (300, 90, 560, 160))
            active = busy >= thr
            if not active:                       # 不在「繁忙時段營業」分頁：找沒選中時的分頁樣子
                tab = hit("lobby_tab_idle", (300, 90, 560, 160))
            close = hit("close_x", (1790, 20, 1900, 110))
            return Screen("lobby" if active and s >= thr else "lobby_other", start=start if s >= thr else None,
                          tab=tab, buttons={"close": close} if close else {})
        if ts is None and hit("settle_title", (850, 160, 1070, 240)):
            claim = hit("claim", (1130, 950, 1470, 1030))
            skip, again = hit("skip_exit", (455, 950, 790, 1030)), hit("retry2", (795, 950, 1125, 1030))
            if claim or (skip and again):      # 還沒領獎：左「跳過並退出」、中「重新挑戰」、右「領取獎勵」（不能領時可能變暗）
                found = {"claim": claim, "skip_exit": skip, "skip_retry": again}
                return Screen("reward", buttons={k: r for k, r in found.items() if r})
            retry, leave = hit("retry2", (1040, 950, 1390, 1030)), hit("exit2", (540, 950, 880, 1030))
            if retry and leave:          # 兩個按鈕的版本（領完獎）；三個按鈕的版本「重新挑戰」在中間，不會對上
                return Screen("reward_done", buttons={"retry": retry, "exit": leave})
            hint = hit("settle_hint", (850, 970, 1070, 1035))
            if hint:
                dx, dy, w, h = BLANK_FROM_HINT
                return Screen("settle_tap", buttons={"blank": (hint[0] + hint[2] // 2 + dx, hint[1] + dy, w, h)})
            return Screen("settle")      # 動畫還在跑，等提示字出來
        g = self.gauge(img)
        label = self.label(img)
        if g and (ts is not None or label):
            return Screen("gauge", timer=ts, label=label, gauge=g)
        if ts is not None:
            return Screen("ingame", timer=ts, label=label)
        return Screen("unknown")

    def busy_locked(self, img):
        """在「繁忙時段營業」分頁，但按鈕是紅底的「需要過關經典模式」：還沒解鎖。"""
        thr = self.cfg["screen_score"]
        if (self.find(img, "lobby_title", (70, 30, 260, 100))[0] < thr or self.find(img, "lobby_tab_busy", (300, 90, 560, 160))[0] < thr
                or self.find(img, "lobby_start", (1440, 890, 1860, 990), (1.0, 0.97, 1.03))[0] >= thr):
            return False
        for x0, x1 in ((1465, 1545), (1775, 1825)):              # 按鈕文字左右兩邊的底色
            hue, sat, val = cv2.split(cv2.cvtColor(img[924:956, x0:x1], cv2.COLOR_BGR2HSV))
            if float((((hue < 8) | (hue > 172)) & (sat > 90) & (val > 60)).mean()) < 0.8:
                return False
        return True

    # 挑版面時比對的範本和範圍：大部分畫面至少會有一個
    LAYOUT_PROBES = (("lobby_title", (70, 30, 260, 100)), ("lobby_start", (1440, 890, 1860, 990)),
                     ("close_x", (1790, 20, 1900, 110)), ("panel_step1", (1400, 130, 1700, 205)),
                     ("panel_step2", (1400, 130, 1700, 205)), ("label_step1", (36, 850, 230, 905)),
                     ("label_step2", (36, 850, 230, 905)), ("label_step4", (36, 850, 230, 905)),
                     ("next_key", (1480, 950, 1830, 1030)), ("settle_title", (850, 160, 1070, 240)),
                     ("settle_hint", (850, 970, 1070, 1035)), ("claim", (1130, 950, 1470, 1030)),
                     ("retry2", (1040, 950, 1390, 1030)), ("exit2", (540, 950, 880, 1030)),
                     ("quit_title", (850, 380, 1070, 450)), ("quit_btn", (960, 600, 1300, 680)),
                     ("refill_title", (440, 250, 720, 330)))

    def layout_score(self, img):
        """這張虛擬畫面像不像換對了版面：認不出畫面回傳 0，否則是各範本比對分數超過 0.5 的部分加總（越對越高）。"""
        if self.classify(img, False).kind == "unknown":
            return max(0.0, self.find(img, "f_label", (500, 250, 1700, 900))[0] - 0.5) + 1e-6 if self.f_prompt(img) else 0.0
        return sum(max(0.0, self.find(img, n, roi)[0] - 0.5) for n, roi in self.LAYOUT_PROBES) + 1e-6

    def f_prompt(self, img):
        """一般遊戲畫面裡的「F｜咖啡工坊」互動提示。F 鍵圖示和右邊的標籤要同時找到、位置對得上。"""
        thr = self.cfg["screen_score"]
        s1, label = self.find(img, "f_label", (500, 250, 1700, 900))
        if s1 < thr:
            return None
        x, y = label[:2]
        s2, key = self.find(img, "f_key", (x - 110, y - 20, x - 40, y + 50))
        return label if s2 >= thr else None

    def timer(self, img):
        """上方進度條剩餘比例；不在小遊戲裡回傳 None。進度條的位置從畫面上找，找到後記住，下次先看同一處。"""
        if self._bar:
            t = self._bar_ratio(img, self._bar)
            if t is not None:
                return t
        box = self.find_bar(img)
        t = self._bar_ratio(img, box) if box else None
        if t is not None:
            self._bar = box
        return t

    @staticmethod
    def find_bar(img, band=TIMER_BAND):
        """在畫面上方找計時條：一段又長又細、上下邊整齊的白／黑橫條。回傳內側的 (x0, y0, x1, y1)，找不到回傳 None。"""
        bx0, by0, bx1, by1 = band
        a = img[by0:by1, bx0:bx1].astype(np.int16)
        ok = ((a.min(axis=2) > 200) | (a.max(axis=2) < 60)).astype(np.uint8)
        ok = cv2.morphologyEx(ok, cv2.MORPH_CLOSE, np.ones((1, 5), np.uint8))   # 白黑交界縮放後會糊成灰色，補起來
        runs = []
        for row in ok:
            d = np.diff(np.r_[0, row.astype(np.int8), 0])
            s, e = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]
            i = int(np.argmax(e - s)) if len(s) else -1
            runs.append((int(s[i]), int(e[i])) if i >= 0 and e[i] - s[i] >= BAR_MIN_W else None)
        same = lambda p, q: p and q and abs(p[0] - q[0]) <= 2 and abs(p[1] - q[1]) <= 2
        best, y = None, 0
        while y < len(runs):
            if not runs[y]:
                y += 1
                continue
            end = y
            while end + 1 < len(runs) and same(runs[y], runs[end + 1]):
                end += 1
            h, (s, e) = end - y + 1, runs[y]
            edges = y > 0 and end < len(runs) - 1 and not same(runs[y], runs[y - 1]) and not same(runs[y], runs[end + 1])
            box = (bx0 + s + 2, by0 + y + 1, bx0 + e - 2, by0 + end)          # 往內縮，避開邊緣的半個像素
            if box[2] - box[0] > BAR_SIZE[0] + 12 and a[(y + end) // 2, s + 3].min() > 200:
                box = (box[0], box[1], box[0] + BAR_SIZE[0], box[3])      # 右邊的黑色連到深色背景：左端是白的，照固定長度截
            size_ok = abs(box[2] - box[0] - BAR_SIZE[0]) <= 12 and abs(box[3] - box[1] - BAR_SIZE[1]) <= 2
            if BAR_H[0] <= h <= BAR_H[1] and edges and 0 < s and e < ok.shape[1] and size_ok:
                best = box
            y = end + 1
        return best

    @staticmethod
    def _bar_ratio(img, box):
        x0, y0, x1, y1 = box
        bar = img[y0:y1, x0:x1].astype(int).mean(axis=0)
        white, dark = bar.min(axis=1) > 200, bar.max(axis=1) < 60
        n = int(white.sum())
        if (white | dark).mean() < 0.96 or n < 2 or not white[:max(1, n - 3)].all():
            return None
        return n / len(white)

    @staticmethod
    def stamina_digits(crop):
        """數「目前/上限」斜線左邊有幾位數；看不清楚回傳 None。不認數字，只數筆畫區塊。"""
        mask = (crop.max(axis=2) > 130).astype(np.uint8)
        n, _, st, _ = cv2.connectedComponentsWithStats(mask)
        boxes = sorted(tuple(int(v) for v in st[i]) for i in range(1, n))
        slash = [b for b in boxes if 20 <= b[3] <= 26 and b[2] <= 12]
        if len(slash) != 1:
            return None
        sx, sy = slash[0][:2]
        # 數字高約 16、寬 4~13（1 比較窄），而且和斜線同一行
        digit = [b for b in boxes if 13 <= b[3] <= 19 and 4 <= b[2] <= 14 and 0 <= b[1] - sy <= 5]
        left, right = [b for b in digit if b[0] < sx], [b for b in digit if b[0] > sx]
        chain = [b[0] for b in left] + [sx]
        near = all(b - a <= 18 for a, b in zip(chain, chain[1:]))
        count = len(left) if 1 <= len(left) <= 4 and 2 <= len(right) <= 4 and near else None
        est = Vision._digits_by_width(boxes, slash[0])
        # 解析度低時筆畫會斷開，上面只數完整的數字會少算；用寬度估得很確定又不一樣時，以寬度為準
        return est if est is not None and est != count else count

    @staticmethod
    def _digits_by_width(boxes, slash):
        """解析度低時數字會斷成好幾塊：改用「斜線到最左邊筆畫的距離 ÷ 字距」估位數，算不準就回傳 None。"""
        sx, sy, sw, sh = slash[:4]
        parts =[b for b in boxes if b != slash and b[2] * b[3] >= 4 and b[1] >= sy - 2 and b[1] + b[3] <= sy + sh + 2]

        def reach(side):
            edge, used = (sx, []) if side < 0 else (sx + sw, [])
            for b in sorted(parts, key=lambda b: -(b[0] + b[2]) if side < 0 else b[0]):
                gap = edge - (b[0] + b[2]) if side < 0 else b[0] - edge
                if (side < 0 and b[0] >= sx) or (side > 0 and b[0] + b[2] <= sx + sw):
                    continue
                if gap > 6:
                    break
                edge, used = (min(edge, b[0]) if side < 0 else max(edge, b[0] + b[2])), used + [b]
            tall = used and max(b[1] + b[3] for b in used) - min(b[1] for b in used) >= 12
            n = abs(edge - (sx if side < 0 else sx + sw)) / DIGIT_PITCH
            return round(n) if tall and abs(n - round(n)) < 0.4 else None

        left, right = reach(-1), reach(1)
        return left if left and 1 <= left <= 4 and right and 2 <= right <= 4 else None

    @staticmethod
    def find_stamina(img, band=STAMINA_BAND):
        """右上角「空閒行程 目前/上限」：找一條左下到右上的斜線，兩邊都有數字。回傳裁切範圍 (x0, y0, x1, y1)，找不到回傳 None。"""
        bx0, by0, bx1, by1 = band
        mask = (img[by0:by1, bx0:bx1].max(axis=2) > 130).astype(np.uint8)
        n, _, st, _ = cv2.connectedComponentsWithStats(mask)
        boxes = [tuple(int(v) for v in st[i][:4]) for i in range(1, n)]
        for sx, sy, sw, sh in boxes:
            if not (20 <= sh <= 26 and 3 <= sw <= 12):
                continue
            top, bottom = mask[sy, sx:sx + sw], mask[sy + sh - 1, sx:sx + sw]
            if not (top.any() and bottom.any() and np.nonzero(top)[0].mean() > np.nonzero(bottom)[0].mean()):
                continue                         # 不是左下到右上的斜線
            beside = lambda b, lo, hi: lo <= b[0] < hi and b[1] >= sy - 2 and b[1] + b[3] <= sy + sh + 2 and b[3] >= 8
            if any(beside(b, sx - 20, sx) for b in boxes) and any(beside(b, sx + sw, sx + sw + 20) for b in boxes):
                left = sx                        # 往左接上連續的數字，左邊的圖示不要裁進來
                parts = [b for b in boxes if b[0] < sx and b[2] * b[3] >= 4 and b[3] <= 19
                         and b[1] >= sy - 2 and b[1] + b[3] <= sy + sh + 2]       # 數字（低解析度時會斷成小塊）
                for b in sorted(parts, key=lambda b: -(b[0] + b[2])):
                    if left - (b[0] + b[2]) > 6:
                        break
                    left = min(left, b[0])
                return bx0 + max(sx - 50, left - 6), by0 + sy - 12, bx0 + sx + 56, by0 + sy + 33
        return None

    def label(self, img):
        scores = {s: self.find(img, f"label_{s}", (36, 850, 230, 905))[0] for s in ("step1", "step2", "step4")}
        best = max(scores, key=scores.get)
        return best if scores[best] >= 0.6 else None

    def next_lit(self, img):
        s, r = self.find(img, "next_key", (1480, 950, 1830, 1030))
        if s < 0.6:
            return False
        x, y, w, h = r
        return float(np.percentile(img[y:y + h, x + w // 2:x + w].max(axis=2), 95)) > 160

    # ---- 右側面板 ----
    def panel(self, img, step):
        out = {}
        for k in PAGE[step]:
            name, best = f"cell_{k}", (-1.0, None)
            if k in self._cells:
                x, y, w, h = self._cells[k]
                best = self.find(img, name, (x - 6, y - 6, x + w + 6, y + h + 6), (w / self.t[name].shape[1],))
            if best[0] < 0.9:
                best = max(best, self.find(img, name, (1420, 190, 1880, 830), CELL_SCALES), key=lambda b: b[0])
            score, r = best
            if score < self.cfg["cell_score"]:
                continue
            self._cells[k] = r
            x, y, w, h = r
            s = w / self.t[name].shape[1]
            cx, cy, d = int(x + 103 * s), int(y - 16 * s), int(12 * s)     # 選取標記相對於格子範本的位置
            mark = img[cy - d:cy + d + 1, cx - d:cx + d + 1]
            out[k] = Item(r, float(mark.max(axis=2).mean()) > self.cfg["mark_brightness"], score)
        return out

    # ---- 訂單 ----
    def _icon_score(self, src, lab, key, scales=(0, 1, 2)):
        best = (-9.0, (0, 0, 0, 0))
        for bgr, mask, tlab in (self.icons[key][i] for i in scales):
            h, w = mask.shape
            if h > src.shape[0] or w > src.shape[1]:
                continue
            m3 = np.repeat(mask[:, :, None], 3, axis=2).astype(np.float32)
            q = cv2.matchTemplate(src, bgr, cv2.TM_CCOEFF_NORMED, mask=m3)
            q[~np.isfinite(q)] = -1
            _, c, _, (x, y) = cv2.minMaxLoc(q)
            diff = np.linalg.norm(lab[y:y + h, x:x + w] - tlab, axis=2)[mask].mean()
            s = float(c - diff / 100)          # 形狀相似度扣掉顏色差
            if s > best[0]:
                best = (s, (x, y, w, h))
        return best

    def read_slot(self, img, cx, cy):
        x0, y0 = cx - 50, max(0, cy - 51)
        crop = img[y0:cy + 51, x0:cx + 50]
        src, lab = crop.astype(np.float32), cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).astype(np.float32)
        for scales in ((1,), (0, 1, 2)):       # 先試最常見的大小，不夠像才試全部
            ranked = sorted(((*self._icon_score(src, lab, k, scales), k) for k in NAMES), key=lambda r: -r[0])
            s, _, k = ranked[0]
            margin = s - ranked[1][0]
            ok = s >= self.cfg["icon_score"] and margin >= self.cfg["icon_margin"]
            if ok:
                break
        rect = (x0, y0, crop.shape[1], crop.shape[0])
        return Slot(k if ok else None, round(s, 3), round(margin, 3), rect)

    @staticmethod
    def occupied(img, cx, cy):
        c = img[cy - 34:cy + 34, cx - 24:cx + 24].max(axis=2)
        return float((c > 120).mean()) > 0.04

    def orders(self, img, limit=None):
        """由上到下的訂單。先在第一欄找咖啡豆圖示定出每張卡的高度，再讀後面的格子。limit=1 只讀最上面一張。"""
        x0, y0, x1, y1 = ORDER_BAND
        crop = img[y0:y1, x0:x1]
        src, lab = crop.astype(np.float32), cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).astype(np.float32)
        hits = []
        for k in ("bean_fruity", "bean_winey", "bean_woody"):
            bgr, mask, tlab = self.icons[k][1]
            h, w = mask.shape
            m3 = np.repeat(mask[:, :, None], 3, axis=2).astype(np.float32)
            q = cv2.matchTemplate(src, bgr, cv2.TM_CCOEFF_NORMED, mask=m3)
            q[~np.isfinite(q)] = -1
            for _ in range(6):
                _, c, _, (x, y) = cv2.minMaxLoc(q)
                if c < 0.6:
                    break
                diff = np.linalg.norm(lab[y:y + h, x:x + w] - tlab, axis=2)[mask].mean()
                hits.append((float(c - diff / 100), y0 + y + h // 2, x0 + x + w // 2 - BEAN_DX[k]))
                q[max(0, y - 60):y + 60] = -1
        rows = {}
        for s, cy, cx in sorted(hits, reverse=True):
            if s >= self.cfg["icon_score"] * 0.6 and all(abs(cy - r) > 70 for r in rows):
                rows[cy] = cx                    # 這張卡第一欄的中心，由咖啡豆圖示的位置決定
        best = next(iter(rows.values()), SLOT_X)      # 最像咖啡豆的那一列；背景有時也像咖啡豆，離它太遠的欄位不採用
        out, col = [], round(float(np.median([c for c in rows.values() if abs(c - best) <= 20] or [best])))   # 每張卡對齊同一欄
        for cy in sorted(rows)[:limit]:
            slots = []
            for i in range(SLOTS):
                cx = col + SLOT_STEP * i
                if i and not self.occupied(img, cx, cy):
                    break
                slots.append(self.read_slot(img, cx, cy))
            out.append(Order(cy, slots))
        return out

    # ---- 打發量條 ----
    def gauge(self, img, hint=None):
        """找量條、黃色區、箭頭。hint=上次的 (x0, x1)，給了就只看那一條，比較快。"""
        ox, oy = (hint[0] - 60, 230) if hint else (1000, 230)
        roi = img[oy:840, ox:(hint[1] + 12 if hint else 1560)]
        return self.gauge_in(roi, ox, oy, hint)

    def gauge_in(self, roi, ox=0, oy=0, hint=None):
        a = roi.astype(np.int16)
        inner = np.abs(a - (138, 207, 239)).max(axis=2) < 22
        if hint:
            x0, x1 = hint[0] - ox, hint[1] - ox
        else:
            n, _, st, _ = cv2.connectedComponentsWithStats(inner.astype(np.uint8))
            found = None
            for i in sorted(range(1, n), key=lambda i: -st[i, 4]):
                x, y, w, h, area = st[i]
                if not (26 <= w <= 42 and h >= 8 and area > 0.6 * w * h):
                    continue
                # 量條本身是黑的：黃色區以外的右半邊應該幾乎全黑
                col = a[:, x + w // 2 + 3:x + w - 4].max(axis=2)
                if (col.max(axis=1) < 45).sum() > 120:
                    found = (int(x), int(x + w))
                    break
            if not found:
                return None
            x0, x1 = found
        half = slice((x0 + x1) // 2 + 4, x1 - 4)       # 箭頭只會蓋到左半邊，所以用右半邊量黃色區
        rows = inner[:, half].mean(axis=1) > 0.7
        outer = (np.abs(a[:, half] - (91, 135, 166)).max(axis=2) < 22).mean(axis=1) > 0.7
        ys = np.nonzero(rows)[0]
        if len(ys) < 6:
            return None
        top, bottom = int(ys[0]), int(ys[-1])          # 深黃色只算緊貼著亮黃色的部分，避免連到背景
        while top > 0 and outer[top - 1]:
            top -= 1
        while bottom < len(rows) - 1 and outer[bottom + 1]:
            bottom += 1
        strip = a[:, max(0, x0 - 52):x0 + 26]
        near = (np.abs(strip - self.arrow_color).max(axis=2) < 34).astype(np.float32)
        arrow = None
        if near.sum() > 100 and near.shape[1] >= self.arrow_mask.shape[1]:
            _, v, _, (_, y) = cv2.minMaxLoc(cv2.matchTemplate(near, self.arrow_mask, cv2.TM_CCOEFF_NORMED))
            if v >= 0.6:
                arrow = oy + y + self.arrow_tip
        return Gauge(ox + x0, ox + x1, (oy + int(ys[0]), oy + int(ys[-1])), (oy + top, oy + bottom), arrow)
