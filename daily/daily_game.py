"""每日領獎的遊戲操作。繼承咖啡的 Game（視窗、截圖）；滑鼠軌跡用這裡的 human_path，但輸入完全重寫：

- 只能點 CLICKABLE 白名單內的按鈕；點之前重新截圖確認同名範本仍在原位、沒有灰掉、也沒有危險畫面。
- 鍵盤只有 Esc（掃描碼 0x01）。
- 咖啡原本的 click(rect, zone)、space、press_f 在這裡一律丟例外；不使用也不修改咖啡的 ALLOWED、KEYS。
- 只有遊戲在前景時才送輸入。
"""
import bisect
import ctypes
import math
import random
import time
from ctypes import wintypes
from dataclasses import dataclass

import cv2

import daily_settings
import game as cgame
from daily_vision import CLICKABLE, ENTRY, H, NO_LIT, W, ClickRefused, DailyError, DangerScreen, Hit, MouseMoved, overlaps
from game import Game, NotReady, Stopped, pick_point  # noqa: F401

ESC_SCAN = 0x01

HOVER_SHIFT = 12      # 入口類標籤滑鼠移上去會放大、移動（2026-12-23 實測「地產」下移 8 像素）：按下前容許中心差這麼多
MOVE_TOL = 4          # 點之前重新確認時，容許按鈕位置差幾像素
CURSOR_TOL = 3        # 按下前游標離預定落點超過這麼多像素就拒絕（使用者碰了滑鼠）


class Disabled(DailyError):
    """咖啡原本的輸入方法在每日領獎裡停用。"""


class NotForeground(DailyError, NotReady):
    pass


def _send_scan(scan, up):
    cgame._send(cgame._Input(1, cgame._Union(ki=cgame._Key(0, scan, 0x0008 | (0x0002 if up else 0), 0, 0))))


def _tremor(d, rng):
    """不規則的細抖動：沿途每隔隨機一小段距離換一個偏移量，中間平滑接起來。回傳 f(走了幾像素) -> 約 -1～1。"""
    size = min(1.0, max(0.3, d / 300))                             # 短距離時彎曲也跟著變短
    knots, at, side = [(0.0, 0.0)], 0.0, rng.choice((-1, 1))
    while at <= d:
        at += rng.uniform(18, 60) * size
        side = -side if rng.random() < 0.85 else side               # 多半左右交替，偶爾連續偏同一邊
        knots.append((at, side * rng.uniform(0.3, 1.0)))
    xs = [k[0] for k in knots]

    def f(s):
        i = min(max(bisect.bisect_right(xs, s) - 1, 0), len(knots) - 2)
        (s0, v0), (s1, v1) = knots[i], knots[i + 1]
        return v0 + (v1 - v0) * (1 - math.cos(math.pi * (s - s0) / (s1 - s0))) / 2
    return f


def _leg(a, b, seconds, rng):
    """一段手部移動，像筆跡：遠看接近直線，靠近看沿途是不規則的細小彎曲；加減速每次不同。
    回傳 [(x, y, 秒)]，最後一點就是 b。"""
    (x0, y0), (x1, y1) = a, b
    dx, dy = x1 - x0, y1 - y0
    d = math.hypot(dx, dy)
    nx, ny = (-dy / d, dx / d) if d else (0.0, 0.0)                # 垂直於行進方向
    bend = rng.uniform(-1, 1) * min(0.012 * d, 10)                  # 整體弧度很小，最多 10 像素
    amp = rng.uniform(2.5, 4.5) * min(1.0, d / 120)                 # 細抖動的幅度（像素）
    dts = [rng.uniform(0.7, 1.3) for _ in range(max(6, int(seconds / 0.003)))]
    shake = _tremor(d, rng)
    scale, skew = seconds / sum(dts), rng.uniform(0.75, 1.15)       # skew < 1：前面衝得快、後面慢慢靠近
    out, now = [], 0.0
    for dt in dts:
        now += dt * scale
        u = min(1.0, now / seconds) ** skew
        t = min(1.0, u * u * u * (u * (6 * u - 15) + 10))
        env = math.sqrt(max(0.0, math.sin(math.pi * t)))            # 頭尾歸零，準確停在落點
        w = bend * math.sin(math.pi * t) + amp * env * shake(d * t)
        out.append((x0 + dx * t + nx * w, y0 + dy * t + ny * w, dt * scale))
    out[-1] = (x1, y1, out[-1][2])
    return out


def human_path(a, b, seconds, bounds=None, rng=random):
    """像人的滑鼠軌跡，回傳 [(x, y, 停幾秒)]。細抖動、速度、途中停頓、衝過頭再拉回都隨機，每次都不一樣。
    總時間只會比 seconds 長、不會更短；最後一點一定是 b（四捨五入到像素）。bounds=(左, 上, 右, 下) 時軌跡不超出這個範圍。"""
    d = math.hypot(b[0] - a[0], b[1] - a[1])
    seconds *= 1 + 0.5 * min(1.0, d / 1500)                         # 越遠花越久
    if d > 180 and rng.random() < 0.35:                             # 衝過頭一點，再小段拉回來
        over, ang = rng.uniform(4, 12), math.atan2(b[1] - a[1], b[0] - a[0]) + rng.uniform(-0.7, 0.7)
        mid = (b[0] + over * math.cos(ang), b[1] + over * math.sin(ang))
        pts = _leg(a, mid, seconds, rng)
        x, y, dt = pts[-1]
        pts[-1] = (x, y, dt + rng.uniform(0.03, 0.10))
        pts += _leg(mid, b, rng.uniform(0.08, 0.18), rng)
    else:
        pts = _leg(a, b, seconds, rng)
    if d > 120 and rng.random() < 0.4:                              # 途中遲疑一下
        i = rng.randrange(len(pts) // 4, len(pts) * 3 // 4)
        x, y, dt = pts[i]
        pts[i] = (x, y, dt + rng.uniform(0.03, 0.12))
    if bounds:                                                     # 起點可能在視窗外，範圍要把頭尾都包進來
        x0, x1 = min(bounds[0], a[0], b[0]), max(bounds[2], a[0], b[0])
        y0, y1 = min(bounds[1], a[1], b[1]), max(bounds[3], a[1], b[1])
        pts = [(min(max(x, x0), x1), min(max(y, y0), y1), dt) for x, y, dt in pts]
    return [(round(x), round(y), dt) for x, y, dt in pts]


SCROLL_ZONE = (850, 480, 1150, 660)   # 捲動清單時游標停的範圍：清單中間的空白處，遠離右邊的「前往」「領取」
DRIFT_CHANCE = 0.35               # 點完之後，手有多少機會順勢挪開一小段
DRIFT_DIST = (12, 60)             # 挪多遠（1920x1080 的像素）
CENTRAL = {"det_quick": 0.5}      # 這些按鈕的落點限制在中央一半（半寬、半高的 0.5 倍）以內

# 要點的地方不在標籤上：地產的「目前可領取」只是面板上緣的小標籤，點標籤偏上的地方沒有反應（2026-12-25 實測，落在標籤裡 y=111 沒領到），
# 要點它下面的藍色面板。(左, 上, 右, 下)，以標籤左上角為原點、標籤寬高為單位。滑鼠在面板上時整塊會變亮。
AIM = {"estate_income": (0.0, 1.4, 0.9, 3.6)}
GLOW, GLOW_WAIT = 1.2, 0.8        # 面板變亮多少倍算遊戲感應到滑鼠（實測約 1.5 倍）；最多等幾秒


def aim_rect(hit):
    """滑鼠真正要落在哪一塊：多半就是按鈕本身。"""
    (x, y, w, h), box = hit.rect, AIM.get(hit.name)
    return (x + box[0] * w, y + box[1] * h, (box[2] - box[0]) * w, (box[3] - box[1]) * h) if box else hit.rect


def _bright(img, rect):
    x, y, w, h = (round(v) for v in rect)
    return float(img[y:y + h, x:x + w].mean())


MARKS = ("world", "page_menu", "popup_reward", "assist_report")      # 認版面用的標記，另外加上全部 page_*


@dataclass(frozen=True)
class View:
    """辨識用的畫面放在遊戲視窗的哪裡。看畫面和點擊都用同一個，才對得回真正的位置。"""
    mode: str              # full（16:9）／fit（有黑邊，只看中間）／free（介面照比例縮放、各自靠邊）／stretch（整張拉伸）
    x: float               # 那一塊在視窗裡的左上角與大小（實際像素）
    y: float
    w: float
    h: float
    vw: int = W            # 辨識用畫面的大小
    vh: int = H

    def to_screen(self, px, py):
        return self.x + px * self.w / self.vw, self.y + py * self.h / self.vh

    def to_view(self, x, y):
        return (x - self.x) * self.vw / self.w, (y - self.y) * self.vh / self.h


MODE_ZH = {"fit": "有黑邊，只看中間的 16:9", "free": "介面照比例縮放、各自靠邊", "stretch": "整張拉伸"}


class DailyGame(Game):
    ratio_unsure = ratio_note = None                 # 非 16:9：認不出版面的原因／選到哪一種版面（寫進紀錄用）
    _daily_view = _daily_lock = _daily_mark = None

    def __init__(self, cfg, stop, eyes):
        daily_settings.clamp_delays(cfg)             # 低於人類下限的延遲拉回下限
        super().__init__(cfg, stop)
        self.eyes = eyes
        self.glow = None                             # 上次點面板前有沒有看到它變亮（只有 AIM 裡的會看），寫進紀錄用
        self.nudged = None                           # 上次點完把滑鼠挪開幾個像素（沒挪是 None），寫進紀錄用
        self.ratio_note = None                       # 非 16:9 時選到哪一種版面，寫進紀錄用
        self._daily_view = None                      # 最近一張截圖用的 View；None = 16:9
        self._daily_lock = None                      # (視窗寬高, View)：認得出來的版面，視窗大小沒變就沿用
        self._daily_mark = None                      # 上一張認到的標記，下一張先看它，省時間

    # ---- 不是 16:9 的畫面 ----
    def grab(self, roi=None):
        """16:9 完全照咖啡原本的方式。其他比例：黑邊、靠邊、拉伸三種版面都試，挑認得出頁面標記的那一種。"""
        left, top, w, h = self.rect()
        if w < 640 or h < 360 or cgame.vision.is_16_9(w, h):
            self._daily_view = self.ratio_unsure = None
            return super().grab(roi)
        img = self._other_ratio(self._raw(left, top, w, h), (w, h))
        return img if roi is None else img[roi[1]:roi[3], roi[0]:roi[2]].copy()

    @staticmethod
    def _daily_views(raw):
        """可能的版面，最可能的放前面。"""
        h, w = raw.shape[:2]
        s = h / H if w / h > W / H else w / W                    # 比 16:9 寬就照高度縮放，比較高就照寬度
        box = cgame.vision.content_box(raw)
        return ([View("fit", *box)] if box else []) + [View("free", 0, 0, w, h, round(w / s), round(h / s)),
                                                       View("stretch", 0, 0, w, h)]

    @staticmethod
    def _daily_image(raw, v):
        h, w = raw.shape[:2]
        if v.mode == "free":
            return raw if (w, h) == (v.vw, v.vh) else cv2.resize(
                raw, (v.vw, v.vh), interpolation=cv2.INTER_AREA if w > v.vw else cv2.INTER_CUBIC)
        box = (v.x, v.y, v.w, v.h) if v.mode == "fit" else None
        return cgame.vision.Layout(w, h, v.mode, box).to_virtual(raw)

    @staticmethod
    def _still_bars(raw, v):
        """記住的那塊畫面外面是不是還是全黑（畫面本身變暗時不會誤判）。"""
        h, w = raw.shape[:2]
        x0, y0, x1, y1 = round(v.x), round(v.y), round(v.x + v.w), round(v.y + v.h)
        for part in (raw[:max(0, y0 - 2)], raw[y1 + 2:], raw[:, :max(0, x0 - 2)], raw[:, x1 + 2:]):
            if part.size and (part.max(axis=2) <= 16).mean() < 0.97:
                return False
        return True

    def _daily_score(self, img, first=False):
        """認得幾個頁面標記（分數加總）；first=True 時看到一個就回傳。"""
        names = [n for n in self.eyes.names() if n in MARKS or n.startswith("page_")]
        names.sort(key=lambda n: n != self._daily_mark)
        total = 0.0
        for n in names:
            hit = self.eyes.find(img, n, self.eyes.cfg["score"]) or (self.eyes.normal(img, n) if n == "world" else None)
            if hit is not None:
                total, self._daily_mark = total + hit.score, n
                if first:
                    break
        return total

    def _other_ratio(self, raw, key):
        views = self._daily_views(raw)
        lock = self._daily_lock[1] if self._daily_lock and self._daily_lock[0] == key else None
        size = f"遊戲畫面是 {key[0]}×{key[1]}（不是 16:9）"
        if lock is not None:
            img = self._daily_image(raw, lock)
            bars_ok = lock.mode != "fit" or self._still_bars(raw, lock)
            if bars_ok and self._daily_score(img, first=True):
                self._daily_view, self.ratio_unsure = lock, None
                return img
        best, pick, pic = 0.0, None, None
        for v in views:
            if v != lock:
                now = self._daily_image(raw, v)
                score = self._daily_score(now)
                if score > best + 0.05:               # 分數差不多就用排在前面的
                    best, pick, pic = score, v, now
        if pick is not None:                          # 認得出來：記住；和原本記的不同就換掉
            self._daily_lock, self.ratio_unsure = (key, pick), None
            self._daily_view, self.ratio_note = pick, f"{size}，版面：{MODE_ZH[pick.mode]}"
            return pic
        if lock is not None:                          # 轉場或沒看過的畫面：沿用記住的版面；黑邊不見了就先不准點
            self._daily_view = lock
            self.ratio_unsure = None if bars_ok else f"{size}，黑邊和之前不一樣，看不準按鈕位置"
            return img
        self._daily_view = views[0]
        self.ratio_unsure = f"{size}，黑邊、靠邊、拉伸三種版面都認不出來"
        return self._daily_image(raw, views[0])

    def _place(self):
        """(視窗左, 上, 寬, 高, View)。"""
        left, top, rw, rh = self.rect()
        return left, top, rw, rh, self._daily_view or View("full", 0, 0, rw, rh)

    def _sane(self, img, what="不點"):
        """版面不確定，或圖的大小和換算用的不一致，就不送任何輸入。"""
        if self.ratio_unsure:
            raise ClickRefused(f"{self.ratio_unsure}，{what}")
        v = self._daily_view
        if img.shape[:2] != ((v.vh, v.vw) if v else (H, W)):
            raise ClickRefused(f"畫面不是 1920x1080，座標換算對不上，{what}")

    # ---- 咖啡的輸入方法：停用 ----
    def space(self, wait=True):
        raise Disabled("每日領獎不能按空白鍵")

    def press_f(self):
        raise Disabled("每日領獎不能按 F")

    def _key(self, name, wait):
        raise Disabled("每日領獎只能按 Esc")

    def _guard(self):
        if self.stop.is_set():
            raise Stopped
        if not self.ready():
            raise NotForeground("遊戲不在前景，沒有送出輸入")

    def _step(self, seconds):
        """軌跡中每一小步的等待。stop.wait 在 Windows 最少約 16 毫秒，太粗；先檢查停止再用較準的 time.sleep。"""
        if self.stop.is_set():
            raise Stopped
        time.sleep(seconds)

    def _cursor(self):
        p = wintypes.POINT()
        cgame.user32.GetCursorPos(ctypes.byref(p))
        return p.x, p.y

    # ---- 送出前的確認 ----
    def _check(self, hit, need_lit=True):
        """重新截圖：沒有危險畫面、按鈕仍在原位而且是亮的才回傳新的 Hit，否則丟例外。
        need_lit=False 只用在按下前的最後確認：滑鼠停在按鈕上時遊戲會加上滑過的亮光（2026-12-22 實測一鍵協助、快速收取），
        亮度會偏離亮版範本而被當成灰的；移動前那次確認已經要求亮，這裡只確認按鈕還在原位、沒有危險畫面與禁點區。"""
        img = self._daily_seen = self.grab()
        self._sane(img)
        danger = self.eyes.danger(img)
        if danger:
            raise DangerScreen(f"看到危險畫面（{danger}），沒有送出輸入")
        why = self.eyes.click_blocked(img, hit.name)
        if why:
            raise ClickRefused(f"{why}，沒有點")
        cur = self.eyes.recheck(img, hit, MOVE_TOL)
        if cur is None and not need_lit and hit.name in ENTRY:
            cur = self._hovered(img, hit)
        if cur is None:
            raise ClickRefused(f"{hit.name} 已消失或移位，沒有點")
        if need_lit and not cur.lit and hit.name not in NO_LIT:
            raise ClickRefused(f"{hit.name} 是灰的（不可點），沒有點")
        self.last_forbidden = forb = self.eyes.forbidden(img)
        for f in forb:
            if f.name == "forbid_assist_again" and hit.name == "assist_again" and self.cfg.get("assist_again"):
                continue                                   # 設定開關打開時，這個按鈕才不算禁點區
            if overlaps(cur.rect, f.rect):
                raise ClickRefused(f"{hit.name} 與禁點區 {f.name} 重疊，沒有點")
        return cur

    def _hovered(self, img, hit):
        """入口類標籤滑過後放大、移動：重新找一次，分數要達標、中心只差一點點才算同一個。"""
        now = self.eyes.find(img, hit.name, self.eyes.cfg["score"])
        if now is None:
            return None
        (x, y, w, h), (a, b, c, d) = hit.rect, now.rect
        near = abs(x + w / 2 - a - c / 2) <= HOVER_SHIFT and abs(y + h / 2 - b - d / 2) <= HOVER_SHIFT
        return now if near else None

    def click(self, hit, *legacy):
        if legacy or not isinstance(hit, Hit):
            raise Disabled("每日領獎只能用 click(hit)；咖啡的 click(rect, zone) 已停用")
        if hit.name not in CLICKABLE:
            raise ClickRefused(f"{hit.name} 不在可點擊的白名單內")
        if hit.name == "assist_again" and not self.cfg.get("assist_again"):
            raise ClickRefused("一鍵協助的設定開關是關的，沒有點")
        self._guard()
        cur = self._check(hit)
        radius = self.cfg["click_radius"]
        if hit.name in CENTRAL:                               # 緊鄰付費按鈕的按鈕：落點限制在中央一半範圍
            radius = [min(radius[0], CENTRAL[hit.name]), min(radius[1], CENTRAL[hit.name])]
        aim = aim_rect(cur)
        dark = _bright(self._daily_seen, aim) if hit.name in AIM else 0.0
        px, py = pick_point(aim, radius)
        x, y, w, h = aim
        if not (x <= px <= x + w and y <= py <= y + h):      # 不會發生；萬一算錯也不點
            raise ClickRefused("點擊位置不在按鈕內，已拒絕")
        if hit.name in CENTRAL and not (abs(px - (x + w / 2)) <= w / 2 * CENTRAL[hit.name] + 1e-6
                                        and abs(py - (y + h / 2)) <= h / 2 * CENTRAL[hit.name] + 1e-6):
            raise ClickRefused("點擊位置超出中央範圍，已拒絕")
        for f in self.last_forbidden:                        # 落點本身也不得進禁點區（含一點邊界）
            fx, fy, fw, fh = f.rect
            if fx - 3 <= px <= fx + fw + 3 and fy - 3 <= py <= fy + fh + 3 and not (f.name == "forbid_assist_again" and hit.name == "assist_again"):
                raise ClickRefused(f"落點進入禁點區 {f.name}，已拒絕")
        left, top, rw, rh, view = self._place()
        sx, sy = view.to_screen(px, py)
        dest = (left + sx, top + sy)
        total = random.uniform(*self.cfg["delay"]["mouse_move"])
        for mx, my, dt in human_path(self._cursor(), dest, total, (left, top, left + rw - 1, top + rh - 1)):
            self._move(mx, my)
            self._step(dt)
        self.pause("before_click")
        if hit.name in AIM:
            self._wait_glow(aim, dark)
        self._floor()
        last = self._check(cur, need_lit=False)              # 按下前最後一次畫面確認（移動途中畫面可能變了；滑過亮光不算灰）
        if self._place() != (left, top, rw, rh, view):
            raise ClickRefused("移動途中遊戲視窗或畫面的版面變了，沒有點")
        slack = HOVER_SHIFT if hit.name in ENTRY else 0       # 標籤放大後移開一點，游標仍在它的觸發範圍內
        x, y, w, h = aim_rect(last)
        if not (x - slack <= px <= x + w + slack and y - slack <= py <= y + h + slack):
            raise ClickRefused(f"{hit.name} 在移動途中位置變了，沒有點")
        # 順序：畫面確認 -> 讀游標 -> 停止／前景檢查 -> 立刻送出（確認耗時約 0.2 秒，期間 F12 或切走視窗都要擋得住）
        cx, cy = self._cursor()
        self._guard()
        if abs(cx - dest[0]) > CURSOR_TOL or abs(cy - dest[1]) > CURSOR_TOL:
            raise MouseMoved(f"滑鼠被移動（游標 {cx},{cy}，預定 {dest[0]:.0f},{dest[1]:.0f}），沒有點")
        cgame._send_mouse(0x0002)
        try:
            time.sleep(random.uniform(*self.cfg["delay"]["click_hold"]))
        finally:
            cgame._send_mouse(0x0004)
        rest, start = random.uniform(*self.cfg["delay"]["after_click"]), time.monotonic()
        self.nudged = None
        self._daily_nudge(hit.name, dest)                          # 用的是點完本來就要等的時間，不會變慢
        self.sleep(max(0.0, rest - (time.monotonic() - start)))
        return px, py

    def _wait_glow(self, aim, dark):
        """等面板變亮（遊戲感應到滑鼠）再按。等不到也照按：結果由領取後的畫面判斷，不會因此誤報領到。"""
        end = time.monotonic() + GLOW_WAIT
        while True:
            self.glow = _bright(self.grab(), aim) >= dark * GLOW
            if self.glow or time.monotonic() >= end:
                return
            self.sleep(0.1)

    def _daily_nudge(self, name, at):
        """點完偶爾把滑鼠挪開一小段，只移動、不按任何鍵。使用者碰了滑鼠、遊戲不在前景就不動。
        不做的情況：消耗品的格子與視窗（滑過會改變底色與詳情）、緊鄰付費按鈕的按鈕、終點靠近禁點區。"""
        if name in CENTRAL or name == "green_cell" or name.startswith("consume_") or random.random() >= DRIFT_CHANCE:
            return
        left, top, rw, rh, view = self._place()
        ang, dist = random.uniform(0, math.tau), random.uniform(*DRIFT_DIST)
        px, py = view.to_view(at[0] - left, at[1] - top)
        px, py = px + dist * math.cos(ang), py + dist * math.sin(ang)
        if not (20 <= px <= view.vw - 20 and 20 <= py <= view.vh - 20):
            return
        if any(f.rect[0] - 10 <= px <= f.rect[0] + f.rect[2] + 10 and f.rect[1] - 10 <= py <= f.rect[1] + f.rect[3] + 10
               for f in self.last_forbidden):
            return
        self.sleep(random.uniform(0.04, 0.12))
        sx, sy = view.to_screen(px, py)
        dest, here = (left + sx, top + sy), at
        for mx, my, dt in human_path(at, dest, random.uniform(0.12, 0.25), (left, top, left + rw - 1, top + rh - 1)):
            cx, cy = self._cursor()
            if abs(cx - here[0]) > CURSOR_TOL or abs(cy - here[1]) > CURSOR_TOL or not self.ready():
                return
            self._move(mx, my)
            here = (mx, my)
            self._step(dt)
        self.nudged = round(math.dist(at, here))

    def scroll_list(self, notches):
        """城中漫遊清單往下捲（只有滾輪，不按任何鍵）。要在城中漫遊頁、沒有危險畫面才送。"""
        self._guard()
        img = self.grab()
        self._sane(img, "不捲動")
        danger = self.eyes.danger(img)
        if danger:
            raise DangerScreen(f"看到危險畫面（{danger}），沒有送出輸入")
        if self.eyes.normal(img, "page_roam") is None:
            raise ClickRefused("不在城中漫遊頁，沒有捲動")
        zone = self.eyes.scroll_zone(img, SCROLL_ZONE)
        if zone is None:
            raise ClickRefused(f"{self.eyes.why}，沒有捲動")
        left, top, rw, rh, view = self._place()
        x, y = self._cursor()
        x0, y0, x1, y1 = zone
        px, py = view.to_view(x - left, y - top)
        if not (x0 <= px <= x1 and y0 <= py <= y1):          # 已經在清單上就不用再移動
            px, py = random.uniform(x0, x1), random.uniform(y0, y1)
            sx, sy = view.to_screen(px, py)
            dest = (left + sx, top + sy)
            total = random.uniform(*self.cfg["delay"]["mouse_move"])
            for mx, my, dt in human_path((x, y), dest, total, (left, top, left + rw - 1, top + rh - 1)):
                self._move(mx, my)
                self._step(dt)
        for _ in range(notches):
            self.sleep(random.uniform(0.02, 0.06))      # 一口氣連續捲，中間不停下來截圖
            self._guard()
            cgame._send(cgame._Input(0, cgame._Union(mi=cgame._Mouse(0, 0, (-120) & 0xFFFFFFFF, 0x0800, 0, 0))))

    def press_esc(self):
        """唯一的鍵盤輸入：Esc。先檢查危險畫面。"""
        self._guard()
        self._check_danger()
        self.pause("before_key")
        self._floor()
        self._check_danger()
        self._guard()                                        # 送出前一行才檢查停止／前景
        _send_scan(ESC_SCAN, False)
        try:
            time.sleep(random.uniform(*self.cfg["delay"]["key_hold"]))
        finally:
            _send_scan(ESC_SCAN, True)

    def _check_danger(self):
        img = self.grab()
        if self.ratio_unsure:                        # 版面都認不出來：整個停止
            raise DangerScreen(f"{self.ratio_unsure}，沒有按鍵")
        danger = self.eyes.danger(img)
        if danger:
            raise DangerScreen(f"看到危險畫面（{danger}），沒有送出輸入")
