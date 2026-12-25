"""從任何畫面找回可以開始的地方。咖啡工坊和紅藤秘弈共用。

先看現在在哪裡：
- 已經在要去的地方（店裡、牌局裡、門口）→ 直接接著做。
- 大世界 → 交給各功能原本的自動前往。
- 選單、背包、地圖這種右上角有金色 X 的整頁畫面 → 按 Esc 一層一層退，每次都確認畫面真的變了。
- 確認視窗 → 只按「取消」或「返回」，永遠不按確定。
- 戰鬥、劇情對話、載入中 → 只等，不按任何鍵，不跳過劇情。等太久就停下來說明。
- 認不出來 → 先問 DeepSeek（個人資訊先塗黑），還是不確定就停。

永遠不會用到 Esc 主選單裡的任何按鈕（包含「脫離卡死」）：在主選單只會再按一次 Esc 退出。
"""
import random
import time
from pathlib import Path

import cv2
import numpy as np

MARKS = Path(__file__).resolve().parent / "marks"
X_SCORE, FIGHT_SCORE, BACK_SCORE = 0.78, 0.75, 0.80      # 實際截圖量過：是的都在 0.82 以上，不是的最高 0.63、0.34、0.51
PATIENCE = 90                   # 戰鬥、對話、載入最多等幾秒
ASK_AFTER = 12                  # 認不出來幾秒後才問 DeepSeek（多半是載入畫面，等一下就好）
ESC_MAX = 10                    # 最多退幾層
WAITS = {"fight": "正在戰鬥，等打完再繼續", "talk": "正在劇情對話，等它結束（不會幫你跳過）", "loading": "遊戲載入中，等它跑完"}
STUCK = {"fight": "還在戰鬥，沒有接手。打完後再按一次開始", "talk": "還在劇情對話，沒有接手。看完後再按一次開始",
         "loading": "遊戲載入太久，沒有接手。進到遊戲後再按一次開始"}
LOST = "認不出現在的畫面，沒有按任何鍵。請先回到大世界，再按一次開始"
ASK = ("這是一個遊戲的畫面。它是哪一種？menu：整頁的選單、背包、商店、地圖或活動頁，可以按 Esc 關掉；fight：角色正在戰鬥；"
       "talk：劇情對話或過場動畫；loading：載入畫面；dialog：畫面中間有要按確定或取消的小視窗；world：角色站在街上，沒有打開任何頁面；other：都不像或不確定。"
       '只回 JSON：{"kind": "上面其中一個英文字", "sure": true 或 false}')


class FindStop(Exception):
    """找不到入口，停下來說明。"""


def _mark(name):
    return cv2.imdecode(np.fromfile(str(MARKS / f"{name}.png"), np.uint8), cv2.IMREAD_COLOR)


class Marks:
    """每日和紅藤的範本沒有的三個標誌。圖都是 1080 高；寬度不同時照它靠哪一邊去找。"""

    def __init__(self):
        self.t = {n: _mark(n) for n in ("page_x", "back", "fight_esc")}

    def _best(self, img, name, x0, y0, x1, y1):
        t, x0, y0 = self.t[name], max(0, x0), max(0, y0)
        area = img[y0:y1, x0:x1]
        if area.shape[0] < t.shape[0] or area.shape[1] < t.shape[1]:
            return 0.0, None
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(area, t, cv2.TM_CCOEFF_NORMED))
        return float(score), (x0 + x, y0 + y, t.shape[1], t.shape[0])

    def full_page(self, img):
        """右上角的金色四角星 X：選單、背包、郵件、地圖都有。"""
        w = img.shape[1]
        return self._best(img, "page_x", w - 140, 20, w - 10, 110)[0] >= X_SCORE

    def fight(self, img):
        """副本戰鬥：左上角的門圖示下面有「Esc」，平常的小地圖沒有。"""
        return self._best(img, "fight_esc", 10, 50, 140, 140)[0] >= FIGHT_SCORE

    def back(self, img):
        """「結束經營」視窗的「返回」在哪裡；沒有就 None。"""
        h, w = img.shape[:2]
        score, rect = self._best(img, "back", w // 2 - 400, h // 2 + 20, w // 2, h // 2 + 360)
        return rect if score >= BACK_SCORE else None


def small(img):
    return cv2.resize(img, (96, 54), interpolation=cv2.INTER_AREA).astype(np.int16)


def differs(a, b):
    return a.shape != b.shape or float(np.abs(a - b).mean()) > 6


class Finder:
    """game：DailyGame（只會按 Esc，和按「取消」「返回」）；eyes：紅藤的 ScarletEyes。
    inside(img) 回傳 "in"（可以接著做）、別的字（不能開始的原因）或 None（不在那裡）。
    leave(img)：現在在另一個功能裡，能安全離開就離開並回傳 True；其他情形回傳 False，不能離開就丟 FindStop。"""

    def __init__(self, game, eyes, inside, leave=None, ask=None, say=print, status=lambda t: None, keep_open=False):
        self.game, self.eyes, self.inside, self.leave = game, eyes, inside, leave
        self.ask, self.say, self.status, self.keep_open = ask, say, status, keep_open
        self.marks, self.told = Marks(), None

    # ---- 看 ----
    def kind(self, img):
        """現在是哪一種畫面；認不出來回 None。順序有意義：視窗蓋在別的頁上面，先看視窗。"""
        if self.eyes.danger(img):
            return "dialog"
        if self.marks.back(img):
            return "quit"
        if got := self.inside(img):
            return "in" if got == "in" else "no:" + got
        if self.marks.fight(img):
            return "fight"
        if self.eyes.home(img):
            return "world"
        if self.marks.full_page(img) or self.eyes.page(img) == "page_stages":
            return "page"
        return None

    def look(self):
        """連續兩張一樣才算，避免抓到換頁的瞬間。"""
        while not self.game.ready():
            self.tell("等遊戲回到最前面")
            self.game.sleep(0.3)
        a, img = self.kind(self.game.grab()), None
        self.game.sleep(0.4)
        img = self.game.grab()
        b = self.kind(img)
        return (b if a == b else None), img

    def tell(self, text):
        if text != self.told:
            self.told = text
            self.say(text)
            self.status(text)

    def guess(self, img):
        """請 DeepSeek 看一眼。回傳類別，或 None（沒有開、沒回答、不確定）。"""
        import sc_eyes
        safe = sc_eyes.private(img) if self.ask else None
        if safe is None:
            return None
        self.say("本機認不出這個畫面，請 DeepSeek 看一下")
        got = self.ask(cv2.resize(safe, (960, 540), interpolation=cv2.INTER_AREA), ASK) or {}
        return got.get("kind") if got.get("sure") is True else None

    # ---- 做 ----
    def esc(self, img):
        """按一次 Esc，等畫面真的變了。回傳有沒有變。"""
        before = small(img)
        self.game.sleep(random.uniform(0.3, 0.8))
        self.game.press_esc()
        for _ in range(12):
            self.game.sleep(0.5)
            if differs(before, small(self.game.grab())):
                self.game.sleep(0.6)
                return True
        return False

    def tap(self, where):
        """按「取消」或「返回」。where(img) 找出它在哪裡；按下去之前再找一次，還在原位才按。"""
        from daily_game import CURSOR_TOL, human_path, pick_point
        import game as cgame
        g = self.game
        img = g.grab()
        rect = where(img)
        if rect is None or g.ratio_unsure:
            return False
        px, py = pick_point(rect, (0.0, 0.6))
        left, top, rw, rh, view = g._place()
        sx, sy = view.to_screen(px, py)
        dest = left + sx, top + sy
        g._guard()
        for x, y, dt in human_path(g._cursor(), dest, random.uniform(*g.cfg["delay"]["mouse_move"]), (left, top, left + rw - 1, top + rh - 1)):
            g._move(x, y)
            g._step(dt)
        g.pause("before_click")
        g._floor()
        now = where(g.grab())
        if now is None or abs(now[0] - rect[0]) > 6 or abs(now[1] - rect[1]) > 6:
            return False
        cx, cy = g._cursor()
        g._guard()
        if abs(cx - dest[0]) > CURSOR_TOL or abs(cy - dest[1]) > CURSOR_TOL:
            return False
        cgame._send_mouse(0x0002)
        try:
            time.sleep(random.uniform(*g.cfg["delay"]["click_hold"]))
        finally:
            cgame._send_mouse(0x0004)
        g.pause("after_click")
        return True

    def cancel(self, img):
        hit = self.eyes.find(img, "danger_cancel", 0.75)
        return hit.rect if hit else None

    def run(self):
        """回傳 "in"（已經在裡面）或 "world"（在大世界，接著走過去）。"""
        since, asked, hint, presses, same, taps = time.monotonic(), 0, None, 0, 0, 0
        while True:
            now, img = self.look()
            if now in ("in", "world"):
                self.say("已經在裡面，接著做" if now == "in" else "現在在大世界")
                return now
            if now and now.startswith("no:"):
                raise FindStop(now[3:])
            if now in ("dialog", "quit"):
                if taps >= 4:
                    raise FindStop("視窗一直關不掉，沒有再按。請自己關掉後再按一次開始")
                taps += 1
                if now == "quit" and not self.keep_open:
                    if not (self.leave and self.leave(img)):
                        raise FindStop("停在「結束經營」視窗，沒有按任何鍵。請自己選好後再按一次開始")
                else:
                    where = self.cancel if now == "dialog" else self.marks.back
                    if where(img) is None:
                        raise FindStop("跳出確認視窗，但找不到「取消」，沒有按任何鍵")
                    self.tell("畫面上有確認視窗，按「取消」" if now == "dialog" else "畫面上有「結束經營」視窗，按「返回」")
                    self.tap(where)
                self.game.sleep(1.0)
                since, hint = time.monotonic(), None
                continue
            if self.leave and self.leave(img):
                since, hint = time.monotonic(), None
                continue
            if now == "page" or hint == "menu":
                if presses >= ESC_MAX or same >= 2:
                    raise FindStop("按 Esc 退不出這個畫面，沒有再按。請先回到大世界，再按一次開始")
                presses += 1
                self.tell("現在在選單或其他頁面，先退回大世界")
                same = 0 if self.esc(img) else same + 1
                since, hint = time.monotonic(), None
                continue
            waited = time.monotonic() - since
            if now is None and asked < 2 and waited > (ASK_AFTER if not asked else PATIENCE * 0.8):
                asked += 1
                hint = self.guess(img)
            state = "fight" if now == "fight" else hint if hint in WAITS else None
            self.tell(WAITS.get(state, "還認不出現在的畫面，先等一下"))
            if waited > PATIENCE:
                raise FindStop(STUCK.get(state, LOST))
            self.game.sleep(0.6)


def finder(stop, target, own=None, ask=None, say=print, status=lambda t: None, leave=None):
    """target："coffee" 或 "scarlet"。own(img)：那個功能自己看畫面的方法，回傳 "in"、原因或 None。"""
    import sys

    import daily_settings
    import sp_settings
    folder = str(sp_settings.ROOT / "scarlet")
    if folder not in sys.path:
        sys.path.append(folder)
    import daily_game
    import sc_eyes
    eyes = sc_eyes.ScarletEyes()
    game = daily_game.DailyGame(daily_settings.load(), stop, eyes)
    game.locate()

    def inside(img):
        if got := own(img):
            return got
        if target == "coffee" and eyes.phase(img):
            return "紅藤秘弈的牌局還沒打完，沒有離開。打完或自己退出後再按一次開始"
        return None
    return Finder(game, eyes, inside, leave, ask, say, status, keep_open=target == "coffee")
