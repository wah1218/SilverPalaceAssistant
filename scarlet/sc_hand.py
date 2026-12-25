"""手：唯一需要系統管理員的部分。只會在遊戲視窗裡移動、點擊滑鼠，和按 Esc、W、F、E（E 只在選對手頁有用，換下一位）。

「腦」（一般權限）把指令寫成 run 資料夾的 cmd_*.json，這裡執行後把結果寫成 res_*.json。
安全限制都在這裡再檢查一次，腦寫錯也過不了：
- 遊戲不在最前面不動作；按下前畫面和下指令時不一樣就不按；滑鼠被人移動就不按。
- 空閒行程旁邊的「＋」永遠不能點。看到「空閒行程補充」時只准按「取消」。
- 其他確認視窗要指令裡特別註明才准按。
- F12 立刻整個結束。30 分鐘沒有指令也會自己結束。全程每 0.5 秒錄一張圖。
"""
import copy
import json
import math
import os
import random
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE.parent))
import cv2
import numpy as np

import sc_eyes
import daily_settings
import game as cgame
from daily_game import CURSOR_TOL, DailyGame, human_path
from daily_recorder import Recorder
from silver_palace.safety import StopController

RUN = HERE / "run"
SCAN = {"esc": 0x01, "w": 0x11, "f": 0x21, "e": 0x12}
NEVER = ((1700, 30, 1775, 95), (1825, 25, 1895, 100),      # 空閒行程旁邊的「＋」：選對手頁、結算頁
         (30, 25, 118, 95), (0, 1040, 330, 1080))          # 左上角的離開（要離開一律按 Esc）、左下角的 UID
ONLY = {"page_rivals": ("challenge", "rv_roam"), "page_stages": ("stage_start", *(f"row_{n}" for n in range(1, 9)))}      # 這兩頁只准點這幾個按鈕
SECRET = (40, 935, 265, 1005)                # 選對手頁的「祕密交易」：只有人工單步操作明講要進去時才准點，自動打牌不會帶這個參數
FILM = 2 << 30                               # 每次啟動最多錄幾位元組，滿了就不再存新圖，舊的不刪
WALK_MAX = 7.0                               # 一次最多連續走幾秒
IDLE = 1800
VERSION = 5                                  # 改了手就加一，連續打會換掉舊版的手
PACE = {"mouse_move": [0.18, 0.42], "before_click": [0.08, 0.25], "after_click": [0.15, 0.4], "min_gap": 0.25}       # 牌局裡的節奏，比每日領獎快一點
DRIFT = 0.3                                  # 點完有幾成會小幅移開
# 牌局裡認得的按鈕：(文字的範圍, 整顆按鈕裡可以點的範圍, 點完可以移過去停的空白處)。腦給的是文字的範圍，位置和大小都對得上才放大
BUTTONS = (((1190, 678, 40, 27), (1096, 668, 264, 44), (880, 668, 176, 44)),          # 出牌
           ((641, 678, 41, 27), (564, 668, 254, 44), (880, 668, 176, 44)),            # 棄牌
           ((1159, 954, 90, 29), (1076, 946, 256, 42), (1372, 946, 66, 42)),          # 下一回合
           ((725, 954, 46, 29), (660, 946, 186, 42), (890, 946, 140, 42)),            # 更換（左邊是價格，不壓上去）
           ((884, 958, 153, 25), (820, 940, 280, 60), None),                          # 點選空白處繼續
           *(((x, y, 42, 22), (x - 73, y - 3, 126, 26), (g, y, 30, 22)) for x, g in ((873, 948), (1413, 1510)) for y in (466, 688)))      # 購買


HOLD = RUN / "hold"                          # 有這個檔就是使用者正在用滑鼠：不送任何輸入，按著的 W 馬上放開（總介面會建立和刪掉）


class Refused(Exception):
    pass


def send_scan(scan, up):
    cgame._send(cgame._Input(1, cgame._Union(ki=cgame._Key(0, scan, 0x0008 | (0x0002 if up else 0), 0, 0))))


def check_target(eyes, img, rect, dialog, click=True, secret=False):
    """這個位置現在能不能點；不行就丟 Refused。回傳畫面上有沒有確認視窗。"""
    x, y, w, h = rect
    if not (0 <= x and 0 <= y and w > 0 and h > 0 and x + w <= 1920 and y + h <= 1080):
        raise Refused("點擊範圍超出畫面")
    if any(x < x1 and x0 < x + w and y < y1 and y0 < y + h for x0, y0, x1, y1 in NEVER):
        raise Refused("點擊範圍碰到禁止點的區域")
    page = click and next((p for p in ONLY if eyes.normal(img, p)), None)
    x0, y0, x1, y1 = SECRET
    if secret and page == "page_rivals" and x0 <= x and x + w <= x1 and y0 <= y and y + h <= y1:
        page = None
    if page and not any(x0 <= x + w / 2 <= x1 and y0 <= y + h / 2 <= y1 for x0, y0, x1, y1 in map(eyes._roi, ONLY[page])):
        raise Refused("這一頁只准點認得的按鈕")
    danger = eyes.danger(img)
    if danger and not (dialog and danger == "danger_dialog"):
        c = eyes.find(img, "danger_cancel", 0.75)
        inside = c and c.rect[0] <= x + w / 2 <= c.rect[0] + c.rect[2] and c.rect[1] <= y + h / 2 <= c.rect[1] + c.rect[3]
        if not inside:
            raise Refused(f"有確認或補充視窗（{danger}），只能按取消")
    return danger


def button_area(rect):
    """(可以點的範圍, 點完可以停的空白處)。認得的按鈕和手牌放大到整顆按鈕裡；不認得的就照原本的範圍，也不往外移。"""
    x, y, w, h = rect
    for (bx, by, bw, bh), area, rest in BUTTONS:
        if abs(x - bx) <= 4 and abs(y - by) <= 4 and abs(w - bw) <= 4 and abs(h - bh) <= 4:
            return area, rest
    if (w, h) == (58, 56) and y in (860, 812):               # 手牌：沒選、選起來都還在牌裡，右邊不能再放大（牌多時會被下一張蓋住）
        return (x - 14, y - 44, w + 14, h + 112 - 56), None
    if (x, w, h) == (315, 50, 24):                            # 商店左邊的知情者
        return (290, y - 4, 100, 24), None                   # 下緣不能再低：8、9 位時排得很密，會壓到下一位
    if abs(x - 494) <= 4 and abs(w - 38) <= 2 and abs(h - 22) <= 2:      # 知情者的「出售」
        return (414, y - 1, 116, 24), None
    return rect, None


def spot(area, away=None, rng=random):
    """在範圍裡隨機挑一點：偏中間、四邊都留一點，每次不同。away：不要和這一點太近（按鈕太小就算了）。"""
    x, y, w, h = area
    for _ in range(6):
        px, py = (a + e + (s - 2 * e) * rng.betavariate(2, 2) for a, s in ((x, w), (y, h)) for e in [min(max(2, 0.06 * s), s / 2)])
        if not away or math.hypot(px - away[0], py - away[1]) >= 5:
            break
    return px, py


def move_time(d, rng=random):
    """移動 d 像素要幾秒：近的快、遠的慢，每次不同，偶爾特別慢。"""
    return min(0.5, (0.05 + 0.045 * math.log2(1 + d / 12)) * rng.uniform(0.75, 1.25) * (1.4 if rng.random() < 0.08 else 1))


def beat(low, high, rng=random):
    """停頓幾秒：多半短，偶爾多停一下；平均不比原本的均勻隨機久。"""
    return low + (high - low) * rng.betavariate(1.5, 2.2) + (rng.uniform(0.1, 0.3) if rng.random() < 0.05 else 0)


def alike(a, b):
    """兩塊畫面是不是同一個東西（滑過變亮也算同一個）。"""
    if a.std() < 3 or b.std() < 3:
        return float(np.abs(a.astype(int) - b.astype(int)).mean()) < 25
    return float(cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0]) >= 0.55


def flowing(a):
    """混沌牌的灰色流動花紋：沒有彩色、沒有大片白底。花紋一直在變，不能用「和剛才一樣」來確認。"""
    hsv = cv2.cvtColor(a, cv2.COLOR_BGR2HSV).reshape(-1, 3)
    return float(np.median(hsv[:, 1])) <= 5 and float((hsv[:, 2] > 215).mean()) < 0.3


class Film(Recorder):
    """錄影，但有容量上限。"""
    size = 0

    def _shoot(self, sct):
        return sc_eyes.hide_uid(super()._shoot(sct))

    def tick(self, sct=None):
        if self.size >= FILM:
            self.stamps.append(time.monotonic())
            return False
        ok = super().tick(sct)
        if ok and self.saved % 100 == 0:                       # 每 100 張量一次就好
            self.size = sum(e.stat().st_size for e in os.scandir(self.dir))
            if self.size >= FILM:
                self.note(f"錄影已經 {self.size >> 20} MB，這次啟動不再存新圖")
        return ok


class Hand(DailyGame):
    fit_bars = True

    def __init__(self, stop, eyes):
        cfg = copy.deepcopy(daily_settings.DEFAULTS)
        cfg["delay"].update(PACE)
        super().__init__(cfg, stop, eyes)
        self.placed = None                   # 上一次把滑鼠放在哪、什麼時候；5 秒內位置變了就是有人在動

    def _guard(self):
        super()._guard()
        if HOLD.exists():
            raise Refused("使用者正在用滑鼠，沒有點")

    def inside(self, rect):
        """滑鼠已經停在這塊裡面（離邊一點）就回傳現在的位置，不用再移動一次。"""
        cx, cy = self._cursor()
        left, top, w, h = self.view()
        x, y = (cx - left) * 1920 / w, (cy - top) * 1080 / h
        return (cx, cy) if rect[0] + 2 <= x <= rect[0] + rect[2] - 2 and rect[1] + 2 <= y <= rect[1] + rect[3] - 2 else None

    def travel(self, area, again=False):
        """移到範圍裡新挑的一點。again：滑鼠本來就在附近時，也要換一個位置。"""
        left, top, w, h = view = self.view()
        here = self._cursor()
        px, py = spot(area, ((here[0] - left) * 1920 / w, (here[1] - top) * 1080 / h) if again else None)
        dest = left + px * w / 1920, top + py * h / 1080
        for x, y, dt in human_path(here, dest, move_time(math.dist(here, dest)), (left, top, left + w - 1, top + h - 1)):
            if HOLD.exists():
                raise Refused("使用者正在用滑鼠，沒有點")
            self._move(x, y)
            self._step(dt)
        return dest, view

    def drift(self, dest, view, area, rest):
        """點完小幅移開：有空白處而且夠近就移過去，不然只在同一顆按鈕裡換個位置，不會停到別的東西上。
        途中發現滑鼠不在剛才放的地方，就是有人在動：馬上停手，記著自己最後放的位置，下一個指令會因此拒絕。"""
        left, top, w, h = view
        to = lambda p: (left + p[0] * w / 1920, top + p[1] * h / 1080)
        x, y = here = (dest[0] - left) * 1920 / w, (dest[1] - top) * 1080 / h
        goal = None
        if rest and random.random() < 0.6:
            x0, wide = (rest[0], min(60, rest[2])) if x < rest[0] else (rest[0] + rest[2] - min(60, rest[2]), min(60, rest[2]))      # 只用靠近按鈕的那一頭
            goal = spot((x0, rest[1], wide, rest[3]))
        if not goal or math.dist(goal, here) > 220:
            goal = spot(area, here)
        goal = to(goal)
        at = dest
        for x, y, dt in human_path(dest, goal, min(0.2, move_time(math.dist(dest, goal))), (left, top, left + w - 1, top + h - 1)):
            cx, cy = self._cursor()
            if abs(cx - at[0]) > CURSOR_TOL or abs(cy - at[1]) > CURSOR_TOL or not self.ready():
                break
            self._move(x, y)
            at = x, y
            self._step(dt)
        return at

    def walk(self, seconds):
        """按住 W 一直往前走，一看到「F｜紅藤祕弈」就放開。切走視窗、跳出確認視窗、F12、時間到也會放開。"""
        if self.eyes.danger(self.grab()):
            raise Refused("有確認或補充視窗，不走路")
        self._guard()
        end = time.monotonic() + seconds
        send_scan(SCAN["w"], False)
        try:
            while time.monotonic() < end:
                self._guard()
                img = self.grab()
                if self.eyes.prompt(img):
                    return
                if self.eyes.danger(img):
                    raise Refused("走到一半跳出確認視窗，已停下")
        finally:
            send_scan(SCAN["w"], True)

    def do(self, cmd):
        self._guard()
        what = cmd["do"]
        last, self.placed = self.placed, None
        if what in ("click", "move") and last and time.monotonic() - last[1] < 5:
            cx, cy = self._cursor()
            if abs(cx - last[0][0]) > CURSOR_TOL or abs(cy - last[0][1]) > CURSOR_TOL:
                raise Refused("滑鼠被人移動了，沒有點")
        if what == "key":
            scan, hold = SCAN[cmd["key"]], cmd.get("hold") or self.cfg["delay"]["key_hold"]
            self.pause("before_key")
            self._floor()
            if self.eyes.danger(self.grab()):
                raise Refused("有確認或補充視窗，不按鍵")
            self._guard()
            send_scan(scan, False)
            try:
                time.sleep(min(0.35, random.uniform(*hold)))
            finally:
                send_scan(scan, True)
        elif what == "walk":
            self.walk(min(WALK_MAX, float(cmd.get("seconds", 5))))
        elif what in ("click", "move"):
            rect = tuple(int(v) for v in cmd["rect"])
            x, y, w, h = rect
            img = self.grab()
            danger = check_target(self.eyes, img, rect, cmd.get("dialog", False), what == "click", cmd.get("secret", False))
            area, rest = (rect, None) if danger or cmd.get("dialog") or cmd.get("secret") else button_area(rect)
            before = img[y:y + h, x:x + w]
            if what == "move":
                self.placed = self.inside(rect) or self.travel(area)[0], time.monotonic()
                return
            dest, view = self.travel(area, again=True)        # 滑鼠已經在按鈕上也重新挑一點，不點同一個地方
            self.sleep(beat(*self.cfg["delay"]["before_click"]))
            self._floor()
            img = self.grab()
            if check_target(self.eyes, img, rect, cmd.get("dialog", False), secret=cmd.get("secret", False)) and not danger:
                raise Refused("移動途中跳出確認視窗，沒有點")
            now = img[y:y + h, x:x + w]
            if not (flowing(before) and flowing(now) if cmd.get("flow") else alike(before, now)):
                raise Refused("要點的地方在移動途中變了，沒有點")
            cx, cy = self._cursor()
            self._guard()
            if abs(cx - dest[0]) > CURSOR_TOL or abs(cy - dest[1]) > CURSOR_TOL:
                raise Refused("滑鼠被人移動了，沒有點")
            cgame._send_mouse(0x0002)
            try:
                time.sleep(random.uniform(*self.cfg["delay"]["click_hold"]))
            finally:
                cgame._send_mouse(0x0004)
            self.placed = dest, time.monotonic()
            wait, end = beat(*self.cfg["delay"]["after_click"]), time.monotonic()
            if not danger and random.random() < DRIFT:        # 移開算在點完的停頓裡，不會更慢
                self.sleep(wait * random.uniform(0.2, 0.5))
                self.placed = self.drift(dest, view, area, rest), time.monotonic()
            self.sleep(max(0.0, end + wait - time.monotonic()))
        else:
            raise Refused(f"不認得的指令 {what}")


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    for _ in range(20):                      # 對方剛好在讀時 Windows 會暫時拒絕
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.01)


def main():
    RUN.mkdir(exist_ok=True)
    out = HERE / "logs" / time.strftime("hand_%Y%m%d_%H%M%S")
    out.mkdir(parents=True)
    log = open(out / "log.txt", "a", encoding="utf-8", buffering=1)

    def say(msg):
        log.write(f"{time.strftime('%H:%M:%S')} {msg}\n")

    cgame.enable_dpi_awareness()
    stop, rec, why = StopController(), None, "正常結束"
    for old in [*RUN.glob("cmd_*"), *RUN.glob("res_*"), *RUN.glob("hold")]:
        old.unlink()
    try:
        if not cgame.is_admin():
            raise RuntimeError("不是系統管理員，遊戲收不到輸入")
        hand = Hand(stop, sc_eyes.ScarletEyes())
        stop.start()
        stop.register_release(lambda: send_scan(SCAN["w"], True))
        hand.locate()
        rec = Film(hand, out / "frames", 0.5, say)
        rec.start()
        say("手已就緒")
        last, beat = time.monotonic(), 0.0
        while not stop.is_set() and time.monotonic() - last < IDLE:
            if time.monotonic() - beat > 0.5:
                beat = time.monotonic()
                write(RUN / "hand.json", {"alive": time.time(), "log": str(out), "flow": True, "version": VERSION})
            for p in sorted(RUN.glob("cmd_*.json")):
                last = time.monotonic()
                cmd = json.loads(p.read_text(encoding="utf-8"))
                p.unlink()
                if cmd["do"] == "quit":
                    return
                try:
                    if cmd["do"] == "focus":
                        hand.focus()
                    else:
                        hand.do(cmd)
                    res = {"ok": True}
                except (Refused, cgame.GameError, sc_eyes.daily_vision.DailyError, KeyError) as e:
                    res = {"ok": False, "why": f"{type(e).__name__}：{e}"}
                say(f"{cmd} -> {res}" + (f" 滑鼠 {hand.placed[0][0]:.0f},{hand.placed[0][1]:.0f}" if hand.placed else ""))
                write(RUN / p.name.replace("cmd_", "res_"), res)
                beat = 0.0
            stop.wait(0.02)
        why = "F12" if stop.is_set() else "太久沒有指令"
    except BaseException as e:
        why = f"{type(e).__name__}：{e}"
    finally:
        say(f"結束：{why}")
        write(RUN / "hand.json", {"alive": 0, "log": str(out), "why": why})
        if rec:
            rec.stop()


if __name__ == "__main__":
    main()