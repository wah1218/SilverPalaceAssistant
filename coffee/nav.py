"""從大世界走到咖啡工坊門口：
Esc 選單 -> 城中動向 -> 萬能事務 -> 咖啡工坊 -> 快速移動 -> 按住 W 往前走到出現「F｜咖啡工坊」

已經看得到 F 提示或已經在咖啡工坊裡就什麼都不做。每一步都先認出頁面和按鈕才按；
認不得的畫面不按 Esc 亂退，等一下還認不得就停下來說明。走路有時間上限，沒看到 F 提示就停。
"""
import random
import time

import vision

# 範本 -> 搜尋範圍（1920x1080 座標）
ROIS = {
    "nav_world": (0, 980, 300, 1075),
    "nav_map_h": (300, 25, 370, 85),
    "nav_map_j": (60, 170, 125, 230),
    "nav_menu": (200, 225, 480, 370),
    "nav_menu_city": (250, 500, 540, 650),
    "nav_page_city": (30, 30, 300, 100),
    "nav_city_affairs": (840, 340, 1080, 470),
    "nav_page_affairs": (80, 45, 280, 110),
    "nav_go_coffee": (40, 720, 1500, 850),
    "nav_fast_travel": (1400, 940, 1840, 1040),
}
HOVER = (1.0, 1.025, 1.05, 1.075, 1.1)       # 滑鼠停在按鈕上會放大一點
NAMES = {"world": "大世界", "menu": "Esc 選單", "city": "城中動向", "affairs": "萬能事務", "map": "地圖"}
PAGE_MARK = (("map", "nav_fast_travel"), ("affairs", "nav_page_affairs"), ("city", "nav_page_city"), ("menu", "nav_menu"))
CLICKS = {"menu": "nav_menu_city", "city": "nav_city_affairs", "affairs": "nav_go_coffee"}


class NavStop(Exception):
    """走不下去，停下來給人看。"""


class Nav:
    def __init__(self, game, eyes, say, walk_seconds=15.0, clock=time.monotonic):
        self.game, self.eyes, self.say, self.clock = game, eyes, say, clock
        self.walk_seconds = walk_seconds

    # ---- 看 ----
    def score(self, img, name, scales=(1.0,)):
        return self.eyes.find(img, name, ROIS[name], scales)

    def button(self, img, name):
        s, rect = self.score(img, name, HOVER)
        return rect if s >= 0.8 else None

    def page(self, img):
        """目前在哪一頁；認不得回 None。大世界要看到聊天圖示和小地圖旁的 H、J 才算。"""
        for page, mark in PAGE_MARK:
            if self.score(img, mark, HOVER)[0] >= 0.8:
                return page
        if self.score(img, "nav_world")[0] >= 0.65 and all(self.score(img, n)[0] >= 0.7 for n in ("nav_map_h", "nav_map_j")):
            return "world"
        return "world" if vision.hud_clear(img) and not self.eyes.f_prompt(img) and self.eyes.classify(img, False).kind == "unknown" else None

    def near(self, img):
        """已經不用走：看得到 F 提示，或已經在咖啡工坊的畫面裡。"""
        return bool(self.eyes.f_prompt(img)) or self.eyes.classify(img, False).kind not in ("unknown", "quit")

    def wait(self, test, seconds, what):
        """連續兩次看到一樣的結果才算，逾時就停。"""
        end, last = self.clock() + seconds, None
        while self.clock() < end:
            now = test(self.game.grab())
            if now and now == last:
                return now
            last = now
            self.game.sleep(0.3)
        raise NavStop(f"等不到{what}")

    def think(self, lo=0.5, hi=1.2):
        self.game.sleep(random.uniform(lo, hi))

    # ---- 走 ----
    def leave(self, page, do, seconds=20):
        """在 page 做一個動作，等畫面換到別頁。沒反應時再試一次。"""
        for again in (False, True):
            self.think()
            do()
            try:
                return self.wait(lambda im: (lambda p: p if p != page else None)(self.page(im)), seconds, f"離開{NAMES[page]}後的下一頁")
            except NavStop:
                if again or self.page(self.game.grab()) != page:
                    raise
                self.say(f"{NAMES[page]}沒有反應，再試一次")

    def push(self, name):
        rect = self.wait(lambda im: self.button(im, name), 10, f"按鈕 {name}")
        self.game.click(rect, name)

    def run(self):
        """走到看得到「F｜咖啡工坊」為止。已經在附近回傳 False（沒走），走到了回傳 True。"""
        if self.near(self.game.grab()):
            return False
        page = self.wait(self.page, 10, "認得的頁面（大世界、Esc 選單、城中動向、萬能事務或地圖）")
        start = self.clock()
        for _ in range(10):
            self.say(f"目前在：{NAMES[page]}")
            if page == "world":
                page = self.leave(page, self.game.press_esc)
            elif page == "map":
                self.think()
                self.push("nav_fast_travel")
                self.wait(lambda im: self.page(im) != "map" or None, 15, "過場")
                self.wait(lambda im: self.page(im) == "world" or None, 60, "傳送完成")
                self.think(1.2, 2.2)
                self.walk()
                self.say(f"走到咖啡工坊門口，花了 {self.clock() - start:.0f} 秒")
                return True
            else:
                page = self.leave(page, lambda p=page: self.push(CLICKS[p]))
        raise NavStop("繞了太多步還沒到地圖頁")

    def walk(self):
        """按住 W 往前走，看到 F 提示就放開；走了 walk_seconds 秒還沒看到就停下來。"""
        if self.eyes.f_prompt(self.game.grab()):
            return
        left = self.walk_seconds
        while left > 0:
            t = min(left, random.uniform(4.0, 5.5))
            begin = self.clock()
            self.game.hold_w(t, lambda im: bool(self.eyes.f_prompt(im)))
            left -= max(self.clock() - begin, t)
            self.game.sleep(0.5)
            if self.eyes.f_prompt(self.game.grab()):            # 停下來以後還在才算
                self.say("看到「F｜咖啡工坊」提示")
                return
        raise NavStop(f"往前走了 {self.walk_seconds:g} 秒還沒看到「F｜咖啡工坊」，已停下")
