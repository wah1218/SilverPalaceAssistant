"""每日領獎的畫面辨識。收「正規化成 1920x1080 的 BGR 圖」，座標也在這個座標系。

範本比對（TM_CCOEFF_NORMED）對亮度不敏感，灰掉的按鈕也會高分，所以命中後還要比較命中區與範本的
平均 LAB 顏色，差距超過 color_dist 就標成 lit=False（不可點）。
"""
from dataclasses import dataclass, replace
from pathlib import Path

import cv2
import numpy as np
import yaml

import daily_settings
from vision import W, H, hud, hud_clear, normalize, read_image  # noqa: F401  （咖啡的 vision）

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"
LABELS = HERE / "labels.yaml"
FULL = (0, 0, W, H)

# 危險畫面：看到就整個停止、什麼都不按。refill 直接用咖啡已有的範本；其餘目前缺檔，補截圖後放進 templates\
DANGER = ("danger_refill", "danger_buy", "danger_gacha", "danger_paid")
# 通用危險畫面：任何「取消」與「確定」成對出現的確認窗（從咖啡的 shots\refill.png 裁的字，見 labels.yaml）
DIALOG = ("danger_cancel", "danger_confirm")
DIALOG_SCORE = 0.75     # 取消／確定兩個字的比對門檻：固定值，不隨 match.score（真實視窗 1.0，其他截圖最高約 0.46）
DIM_MIN = 0.75         # 頁面標記區的亮度 / 範本亮度 低於這個比例就視為被蓋住或變暗（正常頁最低 0.91，變暗頁 0.46；見 README）
# 大世界的標記是疊在場景上的半透明圖示，不能和一般頁面一樣算：亮度只看圖示的筆畫（連背景一起算，站在很暗的地方會被當成
# 變暗，2026-12-25 實機在賭場樓梯停住）；背景很亮時像似度會掉到 0.67～0.81，不是大世界的畫面都不到 0.5
WORLD_SCORE, GLYPH, GLYPH_MIN = 0.65, ("world",), 150
DANGER_FALLBACK = {"danger_refill": daily_settings.COFFEE / "templates" / "refill_title.png"}
# 借用範本沒有 labels.yaml 的 roi，全螢幕比對每張要 ~180 毫秒（每張截圖都要做）。補充視窗是固定位置的對話框：
# 標題實測在 (485, 274, 181, 36)，咖啡自己只看 (440, 250, 720, 330)；這裡放寬成整條上半中央，labels.yaml 有寫 roi 就以它為準
DANGER_ROI = {"danger_refill": (400, 200, 1520, 400)}
DANGER_TEXT = {"danger_refill": "空閒行程補充", "danger_buy": "購買確認", "danger_gacha": "抽卡",
               "danger_paid": "付費貨幣確認", "danger_dialog": "確認視窗（取消／確定）"}


# 背包「使用」要不要按（False＝只選好食物就停，consume_use 不進可點名單）。
PRESS_USE = True

# 按「使用」之後的兩種視窗：範本全部同時命中才認得。這兩種視窗有「取消／確定」，會被通用危險偵測抓到，
# 只有 Eyes.consume_dialog 打開時（do_consume 按下「使用」到回到消耗品頁之間）才放行。
# 空閒行程補充也有同位置的取消／確定，所以選角色視窗一定要加上說明文字 consume_pick_hint。
# buff（2026-12-23 實機，日暮鮮榨啤酒）：全隊加成，不用選角色，說明文字是「全隊所有角色……」。
CONSUME_WINDOWS = {"buff": ("consume_pick_cancel", "consume_pick_ok", "consume_buff_hint"),
                   "pick": ("consume_pick_cancel", "consume_pick_ok", "consume_pick_hint"),
                   "hpfull": ("consume_hpfull_text", "consume_hpfull_ok")}
CONSUME_OK = {"consume_pick_ok": ("pick", "buff"), "consume_hpfull_ok": ("hpfull",)}

# 可點名稱白名單（寫死）。頁面標記（page_*、done、cooldown 等）不在裡面，不能點。
CLICKABLE = frozenset({
    "menu_city", "city_estate", "estate_income",
    "menu_mail", "mail_claim_all",
    "menu_events", "events_signin", "signin_ready",
    "menu_detective", "det_track", "det_tasks", "det_quick", "det_tab_day", "det_tab_week", "det_tab_season",
    "assist_entry", "assist_again",
    "menu_todo", "roam_tab", "roam_claim", "roam_gift_ready",
    "menu_bag", "bag_tab_consume", "green_cell",
    "consume_pick_ok", "consume_hpfull_ok",
} | ({"consume_use"} if PRESS_USE else set()))
# 這些按鈕不要求「亮」：城中漫遊第二個可領禮物格的顏色和範本差很多（會被判成不亮），灰色未達成的格子則根本比對不到。
NO_LIT = frozenset({"roam_gift_ready"})
# 禁點區：這些按鈕會正常出現在頁面上（不是看到就停），但任何點擊範圍都不可與它們重疊
FORBID = ("forbid_shop", "forbid_break", "forbid_level_buy", "forbid_beacon", "forbid_delete_read",
          "forbid_delete", "forbid_goto", "forbid_click_goto", "forbid_assist", "forbid_assist_again", "forbid_det_goto", "forbid_assist_btn", "forbid_assist_salon",
          "forbid_roam_goto", "forbid_bag_decompose", "forbid_bag_deepen", "forbid_bag_source", "forbid_currency_plus")
# 入口類（選單格子、標籤、分頁）：滑鼠停留會變亮、放大，所以多尺度比對、亮度容許放寬；領取類維持嚴格
ENTRY = frozenset({"menu_city", "menu_mail", "menu_events", "menu_detective", "city_estate",
                   "menu_todo", "menu_bag", "bag_tab_consume",
                   "events_signin", "det_track", "det_tasks", "det_tab_day", "det_tab_week", "det_tab_season"})
ENTRY_SCALES = (1.0, 0.96, 1.04, 1.08)
ENTRY_COLOR_X = 3.0
# 亮版和灰版長得不一樣的按鈕：名稱 -> (灰版範本, 亮度參考範本)。
# 有亮版範本時（正式情況）：像亮版才可點；不像亮版但像灰版＝灰的（見 Eyes._two_look）。
# 沒有亮版範本時的備援：用灰版找位置，亮或灰靠比較命中區與「亮度參考」按鈕的文字亮度。
SHAPE = {"mail_claim_all": ("mail_done", "forbid_delete_read")}
LIT_FRAC, GRAY_FRAC, MIN_SPREAD = 0.80, 0.25, 60.0     # 亮度比例 >= 0.8 才算亮；<= 0.25 算灰；中間不確定


# 偵探行令的紅點：只看這五個固定位置（左側三個分頁、上方「行錄」「紀事」圖示）。紅點只用來決定「要看哪一頁」，
# 不是點擊目標；付費按鈕、商城、第三個圖示、領取列上的紅點都不在這些範圍內，一律不理會。
DOTS = {"day": (407, 420), "week": (407, 516), "season": (407, 612), "log": (832, 27), "chronicle": (922, 27)}
DOT_R, DOT_MIN = 18, 60          # 取樣半徑；範圍內的紅色像素數至少這麼多才算有紅點（實測紅點約 130 像素）


# 背包「消耗品」的格子：第 c 欄 x = 50+144c、第 r 列 y = 128+166r，格子約 128x150，只看 GRID_ROI 裡面的。
# green_cell 不是範本，是「綠底格子」的點擊目標：點之前要確認還在消耗品頁、那一格還是綠底（見 Eyes.recheck）。
GRID_ROI = (40, 115, 1345, 620)
CELL_W, CELL_H = 128, 150
GREEN_H, GREEN_S = (62, 84), 55      # OpenCV 的 HSV；實測綠底 H 72~73、S 69~108，紫底 H 133、藍底 H 109


def is_green(img, rect):
    """格子左下角和右下角兩小塊都是綠色才算（只有一角符合就不算）。"""
    x, y = rect[:2]
    for x0 in (x + 5, x + 108):
        h, s, _ = np.median(cv2.cvtColor(img[y + 104:y + 120, x0:x0 + 14], cv2.COLOR_BGR2HSV).reshape(-1, 3), axis=0)
        if not (GREEN_H[0] <= h <= GREEN_H[1] and s >= GREEN_S):
            return False
    return True


def green_cells(img):
    """回傳所有綠底格子 [(列, 欄, (x, y, w, h))]，列、欄從 0 起算。"""
    out = []
    for r, y in enumerate(range(128, GRID_ROI[3] - CELL_H + 1, 166)):
        for c, x in enumerate(range(50, GRID_ROI[2] - CELL_W + 1, 144)):
            if is_green(img, (x, y, CELL_W, CELL_H)):
                out.append((r, c, (x, y, CELL_W, CELL_H)))
    return out


# 消耗品頁右側的詳情區：點格子前後比這一塊，有明顯改變才算選到了。
# 實測灰階平均差：同一個物品的兩張截圖約 1.0，換成別的物品約 23.6。
DETAIL_ROI = (1395, 130, 1880, 350)
DETAIL_CHANGED = 5.0
# 按「使用」前後比數量：詳情區太大，x12 -> x11 整區平均差只有 1.25，要另外只比名稱區和數量區。
# 實測數量區灰階平均差：同一物品兩張截圖 0.02～0.08，x12 -> x11 是 7.9。
NAME_ROI = (1400, 140, 1640, 215)
COUNT_ROI = (1405, 290, 1500, 335)
COUNT_CHANGED = 2.0
COUNT_STABLE = 1.0
ART_FOUND = 0.97          # 格子圖案的比對門檻：同一物品 >= 0.999，最像的別種物品約 0.93


def cell_art(img, rect):
    """格子中間的圖案（不含外框與底部數字），用來判斷這個物品還在不在清單上。"""
    x, y = rect[:2]
    return img[y + 20:y + 100, x + 15:x + 113].copy()


def detail_diff(a, b):
    x0, y0, x1, y1 = DETAIL_ROI
    ga, gb = (cv2.cvtColor(im[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY).astype(int) for im in (a, b))
    return float(np.abs(ga - gb).mean())


def red_dot(img, key):
    return _red_at(img, *DOTS[key])


def _red_at(img, cx, cy):
    """以 (cx, cy) 為中心取樣，紅色像素夠多才算有紅點。"""
    c = img[max(0, cy - DOT_R):max(0, cy + DOT_R), max(0, cx - DOT_R):max(0, cx + DOT_R)].astype(int)
    return int(((c[..., 2] > 200) & (c[..., 1] < 100) & (c[..., 0] < 100)).sum()) >= DOT_MIN


# ---- 自由版面模式（非 1920x1080） ----
# 固定位置的查看區在別的寬高比下位置不明，改成先找旁邊的圖示，再用 labels.yaml 裡兩者的相對位置推出來。
DOT_ANCHOR = {"day": "det_tab_day", "week": "det_tab_week", "season": "det_tab_season",
              "log": "det_tasks", "chronicle": "det_track"}
# 同組的圖示排版固定在一起（位移相同），選取中的那一個比對不到時可以拿同組的推位置
DOT_GROUPS = (("day", "week", "season"), ("log", "chronicle"))
TAB_NAMES = tuple(DOT_ANCHOR[k] for k in DOT_GROUPS[0])     # 紀事左側三個分頁的範本


def free_layout(img, eyes=None):
    """畫面不是 1920x1080，或 eyes.free 打開時，是自由版面模式。"""
    return img.shape[:2] != (H, W) or bool(eyes is not None and eyes.free)


class DailyError(Exception):
    """每日領獎自己的錯誤（拒絕點擊等）。"""


class ClickRefused(DailyError):
    pass


class MouseMoved(DailyError):
    """送出前發現游標被使用者移開：不拉回、不重試，整個停止。"""


class DangerScreen(DailyError):
    pass


@dataclass(frozen=True)
class Hit:
    name: str
    rect: tuple            # x, y, w, h（1920x1080 座標）
    score: float
    lit: bool              # False = 顏色和範本差太多（灰掉／變暗），不可點
    confirmed: bool = False  # 分數介於 ask_score 與 score 之間，但 DeepSeek 確認過；重新確認時用 ask_score 當門檻
    unsure: bool = False     # 只有「形狀範本＋亮度參考」的按鈕會用到：亮度介於亮與灰之間，不點也不當作已領完


def with_virtual(have):
    """加上靠形狀範本＋亮度參考湊出來的別名（只看檔名時用）。"""
    have = set(have)
    return have | {k for k, (a, b) in SHAPE.items() if a in have and b in have}


def load_labels(path=LABELS):
    """讀 labels.yaml：回傳 {範本名: {"shot":檔名, "box":(x0,y0,x1,y1), "roi":(x0,y0,x1,y1) 或 None}}。格式不對就報錯。"""
    p = Path(path)
    if not p.exists():
        return {}
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise daily_settings.ConfigError(f"labels.yaml 格式錯誤：{e}") from e
    if data is None:
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("templates") or {}, dict):
        raise daily_settings.ConfigError("labels.yaml 要有 templates: 區塊")
    out = {}
    for name, v in (data.get("templates") or {}).items():
        if not isinstance(v, dict) or not isinstance(v.get("shot"), str) or "box" not in v:
            raise daily_settings.ConfigError(f"labels.yaml：{name} 需要 shot（截圖檔名）和 box")
        out[str(name)] = {"shot": v["shot"], "box": _rect(name, "box", v["box"]),
                          "roi": _rect(name, "roi", v["roi"]) if v.get("roi") is not None else None}
    return out


def _rect(name, key, v):
    ok = isinstance(v, list) and len(v) == 4 and all(isinstance(n, int) and not isinstance(n, bool) for n in v)
    if not ok or not (0 <= v[0] < v[2] <= W and 0 <= v[1] < v[3] <= H):
        raise daily_settings.ConfigError(f"labels.yaml：{name} 的 {key} 要是 1920x1080 內的 [x0, y0, x1, y1]")
    return tuple(v)


class Eyes:
    def __init__(self, match, folder=TEMPLATES, rois=None, labels=LABELS, *, free=False):
        self.cfg = match
        self.free = free            # True：就算是 1920x1080 也用自由版面模式
        self.why = None             # 自由版面的查看區看不出來時的原因（red_dot、green_cells、detail_diff 每次呼叫會重設）
        self.consume_dialog = False  # True：使用消耗品的視窗期間，通用確認窗不算危險（只有 do_consume 會打開，finally 關掉）
        self.odd_ok = None                  # (按鈕名稱, 視窗灰階圖)：沒看過的視窗，這一次可以按
        self._labels = labels
        self._boxes = None          # labels.yaml 的 box，自由版面推位置用（要用到才讀）
        self.t = {p.stem: read_image(p) for p in Path(folder).glob("*.png")}
        for name, path in DANGER_FALLBACK.items():
            if name not in self.t and path.exists():
                self.t[name] = read_image(path)
        self.t = {k: v for k, v in self.t.items() if v is not None}
        if rois is None:
            rois = {k: v["roi"] for k, v in load_labels(labels).items() if v["roi"]}
        self.rois = {**DANGER_ROI, **rois}
        self.lab = {k: cv2.cvtColor(v, cv2.COLOR_BGR2LAB).reshape(-1, 3).mean(axis=0) for k, v in self.t.items()}

    # ---- 範本 ----
    def names(self):
        """可用的範本名稱（含靠形狀範本＋亮度參考湊出來的別名）。"""
        return set(self.t) | {k for k, (a, b) in SHAPE.items() if a in self.t and b in self.t}

    def missing(self, names):
        have = self.names()
        return [n for n in names if n not in have]

    def _tpl(self, name):
        t = self.t.get(name)
        if t is None and name in SHAPE and SHAPE[name][1] in self.t:
            t = self.t.get(SHAPE[name][0])
        return t

    def _roi(self, name, img=None):
        """搜尋範圍。自由版面模式（要傳 img）時，擴大成同時涵蓋靠左／置中／靠右（靠上／置中／靠下）三種擺法。"""
        if name not in self.t and name in SHAPE:
            name = SHAPE[name][0]
        x0, y0, x1, y1 = self.rois.get(name) or FULL
        if img is None or not free_layout(img, self):
            return max(0, x0), max(0, y0), min(W, x1), min(H, y1)
        h, w = img.shape[:2]
        dx, dy = w - W, h - H
        return (max(0, x0 + min(0, dx)), max(0, y0 + min(0, dy)),
                min(w, x1 + max(0, dx)), min(h, y1 + max(0, dy)))

    # ---- 固定查看區（1920x1080 照原函式；自由版面靠旁邊的圖示定位） ----
    def _shift(self, img, anchor):
        """找到 anchor 時回傳它相對 labels.yaml box 中心的位移 (dx, dy)；找不到回 None 並記原因。
        用中心算：入口類是多尺度比對，縮放後左上角會偏，中心不會。"""
        hit = self.find(img, anchor, self.cfg["score"])
        if self._boxes is None:
            self._boxes = {k: v["box"] for k, v in load_labels(self._labels).items()}
        box = self._boxes.get(anchor)
        if hit is None or box is None:
            self.why = f"非 16:9 版面找不到錨點 {anchor}"
            return None
        x, y, w, h = hit.rect
        return round(x + w / 2 - (box[0] + box[2]) / 2), round(y + h / 2 - (box[1] + box[3]) / 2)

    def _wrong_tab(self, img, name, rect, score, tol=4):
        """只在自由版面、只對三個紀事分頁：它們的字很像，搜尋範圍擴大後「本週」的範本可能比中「本期」那一列
        （實測 0.87）。同一位置別的分頁範本分數更高，就當作沒找到。"""
        if name not in TAB_NAMES or not free_layout(img, self):
            return False
        x, y, w, h = rect
        area = img[max(0, y - tol):y + h + tol, max(0, x - tol):x + w + tol]
        for other in TAB_NAMES:
            if other != name and other in self.t:
                res = self._map(area, self.t[other])
                if res is not None and float(res.max()) > score + 0.01:
                    return True
        return False

    def red_dot(self, img, key):
        """True／False；自由版面整組錨點都找不到時回 None（看不出來）。"""
        self.why = None
        if not free_layout(img, self):
            return red_dot(img, key)
        group = next(g for g in DOT_GROUPS if key in g)
        for k in (key, *(g for g in group if g != key)):       # 先用自己的錨點，再用同組的
            shift = self._shift(img, DOT_ANCHOR[k])
            if shift is not None:
                self.why = None
                cx, cy = DOTS[key][0] + shift[0], DOTS[key][1] + shift[1]
                h, w = img.shape[:2]
                if not (DOT_R <= cx <= w - DOT_R and DOT_R <= cy <= h - DOT_R):
                    self.why = f"非 16:9 版面紅點 {key} 的取樣區超出畫面"
                    return None
                return _red_at(img, cx, cy)
        self.why = f"非 16:9 版面找不到錨點 {'、'.join(DOT_ANCHOR[k] for k in group)}"
        return None

    def green_cells(self, img):
        """同模組的 green_cells（座標是圖片座標）；自由版面找不到錨點時回空清單，原因在 self.why。"""
        self.why = None
        if not free_layout(img, self):
            return green_cells(img)
        return self._free_cells(img)[1]

    def _free_cells(self, img):
        """自由版面的 (格子區位移, 綠底格子)。跟著左上標題、靠左／中／右、靠上／中／下都試，取綠格最多的；
        最多的有兩種擺法就是看不出來（錯開的位置也可能剛好碰到綠色）。"""
        shift = self._shift(img, "page_consume")
        if shift is None:
            return None, []
        ex, ey = img.shape[1] - W, img.shape[0] - H
        places = [shift] + [(dx, dy) for dx in sorted({0, ex // 2, ex}) for dy in sorted({0, ey // 2, ey})
                            if abs(dx - shift[0]) > 3 or abs(dy - shift[1]) > 3]
        found = sorted(((p, self._cells_at(img, p)) for p in places), key=lambda f: -len(f[1]))
        if found[0][1] and len(found) > 1 and len(found[1][1]) == len(found[0][1]):
            self.why = "非 16:9 版面看不出消耗品格子的位置"
            return None, []
        return found[0] if found[0][1] else (shift, [])

    @staticmethod
    def _cells_at(img, shift):
        h, w = img.shape[:2]
        out = []
        for r, y0 in enumerate(range(128, GRID_ROI[3] - CELL_H + 1, 166)):
            for c, x0 in enumerate(range(50, GRID_ROI[2] - CELL_W + 1, 144)):
                x, y = x0 + shift[0], y0 + shift[1]
                if 0 <= x <= w - CELL_W and 0 <= y <= h - CELL_H and is_green(img, (x, y, CELL_W, CELL_H)):
                    out.append((r, c, (x, y, CELL_W, CELL_H)))
        return out

    def _detail_shift(self, img):
        """詳情區的位移：左右看同在右邊的「使用」；上下看格子區（它們的上緣對齊，「使用」則貼著底部）。"""
        shift = self._shift(img, "consume_use")
        if shift is None or img.shape[0] == H:
            return shift
        grid = self._free_cells(img)[0]
        return None if grid is None else (shift[0], grid[1])

    def _roam_dx(self, img):
        """城中漫遊清單左右位移：看「前往」「領取」那一欄，都沒有就看左邊的禮物格。"""
        self.why = None
        for name in ("forbid_roam_goto", "roam_claim", "roam_gift_done", "roam_gift_ready"):
            if name in self.t:
                shift = self._shift(img, name)
                if shift is not None:
                    self.why = None
                    return shift[0]
        self.why = "非 16:9 版面看不出城中漫遊清單的位置"
        return None

    def list_box(self, img, box):
        """清單文字的範圍。比 16:9 高的畫面，清單可能靠上、置中或靠下，取三種擺法都涵蓋到的中間那段。"""
        if not free_layout(img, self):
            return box
        dx, ey = self._roam_dx(img), img.shape[0] - H
        if dx is None:
            return None
        x0, y0, x1, y1 = box
        top = y0 + max(0, ey)
        if y1 - top < 150:                                        # 太窄就看不準有沒有捲動
            self.why = "畫面太高，看不準城中漫遊清單"
            return None
        return x0 + dx, top, x1 + dx, y1

    def scroll_zone(self, img, zone):
        """捲動時游標要停的範圍（一定在清單上）。"""
        if not free_layout(img, self):
            return zone
        dx, ey = self._roam_dx(img), max(0, img.shape[0] - H)
        if dx is None:
            return None
        x0, y0, x1, y1 = zone
        return x0 + dx, max(y0, 295 + ey + 20), x1 + dx, max(y1, 295 + ey + 60)

    def detail_diff(self, a, b):
        """詳情區的灰階平均差；自由版面任一張找不到錨點（或詳情區超出畫面）回 None。"""
        self.why = None
        if not (free_layout(a, self) or free_layout(b, self)):
            return detail_diff(a, b)
        x0, y0, x1, y1 = DETAIL_ROI
        crops = []
        for im in (a, b):
            shift = self._detail_shift(im)
            if shift is None:
                return None
            (dx, dy), (h, w) = shift, im.shape[:2]
            if not (0 <= x0 + dx and x1 + dx <= w and 0 <= y0 + dy and y1 + dy <= h):
                self.why = "非 16:9 版面詳情區超出畫面"
                return None
            crops.append(cv2.cvtColor(im[y0 + dy:y1 + dy, x0 + dx:x1 + dx], cv2.COLOR_BGR2GRAY).astype(int))
        return float(np.abs(crops[0] - crops[1]).mean())

    def detail_region(self, img, box):
        """詳情區裡的一塊（灰階）；自由版面用 consume_use 錨點換算，算不出回 None。"""
        self.why = None
        x0, y0, x1, y1 = box
        if free_layout(img, self):
            shift = self._detail_shift(img)
            if shift is None:
                return None
            (dx, dy), (h, w) = shift, img.shape[:2]
            x0, y0, x1, y1 = x0 + dx, y0 + dy, x1 + dx, y1 + dy
            if not (0 <= x0 and x1 <= w and 0 <= y0 and y1 <= h):
                self.why = "非 16:9 版面詳情區超出畫面"
                return None
        return cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY).astype(int)

    def has_art(self, img, art):
        res = self._map(img, art)
        return res is None or float(res.max()) >= ART_FOUND

    def _lit(self, img, name, rect):
        x, y, w, h = rect
        lab = cv2.cvtColor(img[y:y + h, x:x + w], cv2.COLOR_BGR2LAB).reshape(-1, 3).mean(axis=0)
        limit = self.cfg["color_dist"] * (ENTRY_COLOR_X if name in ENTRY else 1.0)
        return bool(np.linalg.norm(lab - self.lab[name]) <= limit)

    @staticmethod
    def _map(src, t):
        if t.shape[0] > src.shape[0] or t.shape[1] > src.shape[1]:
            return None
        return np.nan_to_num(cv2.matchTemplate(src, t, cv2.TM_CCOEFF_NORMED), nan=-1.0, posinf=-1.0, neginf=-1.0)

    @staticmethod
    def _bright(region, cw=100, ch=30):
        """文字亮度：命中區正中央 100x30 的 95 百分位亮度（最亮的色版）。"""
        h, w = region.shape[:2]
        y0, x0 = max(0, h // 2 - ch // 2), max(0, w // 2 - cw // 2)
        return float(np.percentile(region[y0:y0 + ch, x0:x0 + cw].max(axis=2), 95))

    def _shape_lit(self, img, name, rect):
        """回傳 (亮, 不確定)。亮度參考找不到、或亮灰差距太小就不確定。"""
        shape, ref_name = SHAPE[name]
        ref = self.find(img, ref_name, self.cfg["score"])
        if ref is None:
            return False, True
        x, y, w, h = rect
        rx, ry, rw, rh = ref.rect
        gray, lit, now = self._bright(self.t[shape]), self._bright(img[ry:ry + rh, rx:rx + rw]), self._bright(img[y:y + h, x:x + w])
        if lit - gray < MIN_SPREAD:
            return False, True
        r = (now - gray) / (lit - gray)
        return r >= LIT_FRAC, GRAY_FRAC < r < LIT_FRAC

    def _hit(self, img, name, rect, score, confirmed=False):
        if name not in self.t and name in SHAPE:
            lit, unsure = self._shape_lit(img, name, rect)
        else:
            lit, unsure = self._lit(img, name, rect), False
        return Hit(name, rect, round(float(score), 4), lit and not unsure, confirmed, unsure)

    def _two_look(self, img, name, min_score):
        """亮版、灰版是兩張不同範本的按鈕。像亮版但顏色不對＝不確定；像灰版＝灰的，文字卻偏亮也算不確定。"""
        hit = self._find(img, name, min_score)
        if hit is not None and hit.score >= self.cfg["score"]:
            return hit if hit.lit else replace(hit, unsure=True)
        gray = self._find(img, SHAPE[name][0], self.cfg["score"])
        if gray is None:
            return hit
        lit, unsure = self._shape_lit(img, name, gray.rect)
        return Hit(name, gray.rect, gray.score, False, False, lit or unsure)

    def find(self, img, name, min_score=None):
        if name in SHAPE and name in self.t and SHAPE[name][0] in self.t:
            return self._two_look(img, name, min_score)
        return self._find(img, name, min_score)

    def _find(self, img, name, min_score=None):
        """該名稱的搜尋範圍內最像的一處；分數低於 min_score（預設 ask_score）或沒有範本就回 None。"""
        t = self._tpl(name)
        if t is None:
            return None
        x0, y0, x1, y1 = self._roi(name, img)
        best = None
        for s in (ENTRY_SCALES if name in ENTRY else (1.0,)):
            ts = t if s == 1.0 else cv2.resize(t, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            res = self._map(img[y0:y1, x0:x1], ts)
            if res is None:
                continue
            _, v, _, (x, y) = cv2.minMaxLoc(res)
            if best is None or v > best[0]:
                best = (v, (x + x0, y + y0, ts.shape[1], ts.shape[0]))
        if best is None or best[0] < (self.cfg["ask_score"] if min_score is None else min_score):
            return None
        if self._wrong_tab(img, name, best[1], best[0]):
            return None
        return self._hit(img, name, best[1], best[0])

    def find_all(self, img, name, min_score=None, limit=None):
        """可重複的按鈕：非極大值抑制後由左到右。"""
        t = self._tpl(name)
        if t is None:
            return []
        x0, y0, x1, y1 = self._roi(name, img)
        res = self._map(img[y0:y1, x0:x1], t)
        if res is None:
            return []
        thr, (th, tw) = (self.cfg["ask_score"] if min_score is None else min_score), t.shape[:2]
        out = []
        while True:
            _, v, _, (x, y) = cv2.minMaxLoc(res)
            if v < thr or len(out) >= (limit or 64):
                break
            out.append(self._hit(img, name, (x + x0, y + y0, tw, th), v))
            res[max(0, y - th + 1):y + th, max(0, x - tw + 1):x + tw] = -1
        return sorted(out, key=lambda h: (h.rect[0], h.rect[1]))

    def recheck(self, img, hit, tol=4):
        """點之前重新確認：同名範本是否還在原位（容許 tol 像素）。回傳新的 Hit（含 lit），不在就 None。
        門檻：經 DeepSeek 確認過的用 ask_score，其餘用 score。"""
        if hit.name == "green_cell":
            ok = self.find(img, "page_consume", self.cfg["score"]) is not None and is_green(img, hit.rect)
            return hit if ok else None
        t = self._tpl(hit.name)
        if t is None:
            return None
        x, y, w, h = hit.rect
        if t.shape[:2] != (h, w):
            t = cv2.resize(t, (w, h), interpolation=cv2.INTER_AREA)       # 入口類是縮放後命中的
        x0, y0 = max(0, x - tol), max(0, y - tol)
        res = self._map(img[y0:y + h + tol, x0:x + w + tol], t)
        if res is None:
            return None
        _, v, _, (dx, dy) = cv2.minMaxLoc(res)
        if v < self.cfg["ask_score" if hit.confirmed else "score"]:
            return None
        if self._wrong_tab(img, hit.name, (x0 + dx, y0 + dy, w, h), v):
            return None
        return self._hit(img, hit.name, (x0 + dx, y0 + dy, w, h), v, hit.confirmed)

    def forbidden(self, img):
        """畫面上所有禁點區（forbid_* 範本命中處）。門檻用 ask_score，寧可多擋。"""
        out = []
        for name in FORBID:
            if name in self.t:
                out += self.find_all(img, name)
        return out

    def danger(self, img):
        """看到危險畫面回傳名稱，否則 None。門檻用 ask_score（寧可誤停，不可漏看）。"""
        for name in DANGER:
            if name in self.t and self.find(img, name):
                return name
        if not self.consume_dialog and self.dialog(img):
            return "danger_dialog"
        return None

    def dialog(self, img):
        """畫面上有「取消／確定」確認窗。"""
        return all(n in self.t for n in DIALOG) and all(self.find(img, n, DIALOG_SCORE) for n in DIALOG)

    def consume_window(self, img):
        """使用消耗品的視窗："pick"（選角色）、"hpfull"（血量已滿提示）或 None。"""
        for kind, names in CONSUME_WINDOWS.items():
            if all(self.find(img, n, self.cfg["score"]) for n in names):
                return kind
        return None

    def _approved(self, img, name):
        """沒看過的視窗：剛經 DeepSeek 或經驗本同意、而且畫面還是同一個視窗，才放行這一次。"""
        import daily_odd
        return (self.odd_ok is not None and self.odd_ok[0] == name and self.dialog(img)
                and daily_odd.same(self.odd_ok[1], daily_odd.gray(img)))

    def click_blocked(self, img, name):
        """點之前的消耗品視窗檢查；回傳拒絕原因或 None。兩個「確定」只在旗標打開且認得對應視窗時能點；
        旗標打開期間，確認窗上的其他東西一律不點。"""
        if name in CONSUME_OK:
            if not self.consume_dialog or (self.consume_window(img) not in CONSUME_OK[name] and not self._approved(img, name)):
                return f"{name}：不是使用消耗品流程中認得的視窗"
        elif self.consume_dialog and self.dialog(img):
            return f"{name}：畫面上有確認窗"
        return None

    def ratio(self, img, hit):
        """命中區的灰階平均亮度 / 範本的灰階平均亮度。比形狀的分數更能看出畫面被壓暗。"""
        x, y, w, h = hit.rect
        t = cv2.cvtColor(self._tpl(hit.name), cv2.COLOR_BGR2GRAY)
        now = cv2.cvtColor(img[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY)
        pen = t > GLYPH_MIN
        if hit.name in GLYPH and now.shape == t.shape and pen.any():
            t, now = t[pen], now[pen]
        return float(now.mean() / max(t.mean(), 1.0))

    def normal(self, img, name):
        """標記在、而且亮度正常（沒被蓋住或壓暗）才回傳 Hit。"""
        hit = self.find(img, name, min(self.cfg["score"], WORLD_SCORE) if name == "world" else self.cfg["score"])
        if hit is not None and self.ratio(img, hit) >= DIM_MIN:
            return hit
        return self.bright_world(img) if name == "world" else None

    def bright_world(self, img):
        """地板太亮、聊天圖示被洗白時的大世界：H、J、Enter 鍵都清楚，而且沒有任何頁面標記或視窗。不是就回 None。"""
        if not hud_clear(img) or self.dialog(img) or self.danger(img):
            return None
        if any(self.find(img, n, self.cfg["score"]) for n in self.names() if n.startswith(("page_", "popup_"))):
            return None
        score, _, (x, y, _, _) = hud(img)[2]
        return Hit("world", (max(0, x - 54), max(0, y - 5), 118, 34), score, True)


def overlaps(a, b, margin=2):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw + margin and bx < ax + aw + margin and ay < by + bh + margin and by < ay + ah + margin


def crop_hit(img, hit, pad=8):
    """裁下命中位置的小圖（給 DeepSeek 用，只含按鈕附近，不含 UID）。"""
    x, y, w, h = hit.rect
    return img[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad].copy()


def with_confirm(hit):
    return replace(hit, confirmed=True)
