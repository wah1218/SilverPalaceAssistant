"""從大世界走到紅藤秘弈的牌局裡：
Esc 選單 -> 城中動向 -> 萬能事務 -> 紅藤秘弈 -> 快速移動 -> 往前走到出現 F 提示 -> F -> 選對手 -> 挑戰 -> 選難度 -> 開始競祕

一開始先認左上角的小地圖，確定在初始畫面才按 Esc。已經在流程中間的頁面就直接接著走；
認不得的頁面先按 Esc 退回認得的地方，最多 5 次，還是不行就停。每一步都先認出頁面和按鈕才按。
"""
import random
import time

import sc_rivals
from sc_ocr import fraction

DONE = ((1610, 972, 1760, 1006), (1560, 970, 1800, 1010))         # 選對手頁「挑戰」下面的「已完成 5/8」
ROMAN = ("", "I", "II", "III", "IV", "V", "VI", "VII", "VIII")
RIVALS = sorted(sc_rivals.DATA, key=lambda n: sc_rivals.DATA[n]["order"])       # 選對手頁按 E 會照這個順序換下一位
CLICKS = {"page_menu": "menu_city", "page_city": "city_affairs", "page_affairs": "go_scarlet", "page_map": "fast_travel"}
NAMES = {"world": "大世界", "page_menu": "Esc 選單", "page_city": "城中動向", "page_affairs": "萬能事務",
         "page_map": "地圖", "page_rivals": "選對手", "page_stages": "選難度"}


class NavStop(Exception):
    """走不下去，停下來給人看。"""


class Locked(NavStop):
    """這一項現在打不了（多半是還沒解鎖）。沒有開始打，可以換下一項。"""


class AllDone(Exception):
    """「還沒打過的先打」找過一輪，沒有可以打的了。"""


def finished(ocr, img):
    """選對手頁：目前這位過了幾關、共幾關；讀不到或數字不合理回 None。"""
    for zoom in (3.0, 2.0, 4.0):
        got = {f for f in map(fraction, ocr.rows(img, list(DONE), zoom)) if f}
        if len(got) == 1 and 0 <= (f := got.pop())[0] <= f[1] <= 12 and f[1]:
            return f
    return None


class Nav:
    fresh = False                         # True：自己找還沒打過的對手和難度，不看 want 和 difficulty
    progress = staticmethod(lambda img: None)       # 讀「已完成 n/m」，由 sc_loop 接上文字辨識

    def __init__(self, game, eyes, say, rival="紅薔薇", difficulty=None, clock=time.monotonic, on_stage=None, on_rivals=None):
        if rival and rival not in RIVALS or difficulty and not 1 <= difficulty <= len(sc_rivals.get(rival or RIVALS[0])["tiers"]):
            raise NavStop(f"沒有 {rival} 難度 {difficulty}")
        self.game, self.eyes, self.say, self.clock = game, eyes, say, clock
        self.want, self.rival = rival, rival or None         # want 空白：照畫面上的那一位；rival：實際選到的
        self.difficulty = difficulty      # 難度 None：照遊戲自己停的那一關，通常是下一個難度
        self.closed = {}                  # fresh 找過、這次不用再看的對手 {名字: 原因，打完的是空字串}
        self.on_stage, self.on_rivals = on_stage, on_rivals          # on_rivals：在選對手頁、按挑戰之前先做的事

    def aim(self, rival, difficulty):
        """換成打這一位、這一關。空白和 0 是照遊戲。"""
        self.want, self.rival, self.difficulty = rival, rival or None, difficulty or None

    def wait(self, test, seconds, what):
        """連續兩次看到才算，逾時就停。"""
        end, last = self.clock() + seconds, None
        while self.clock() < end:
            now = test(self.game.grab())
            if now and now == last:
                return now
            last = now
            self.game.sleep(0.3)
        raise NavStop(f"等不到{what}")

    def leave(self, page, seconds):
        """等畫面離開 page，回傳新的頁面。"""
        return self.wait(lambda im: (lambda p: p if p != page else None)(self.eyes.page(im)), seconds, f"離開{NAMES[page]}後的下一頁")

    def think(self, lo=0.5, hi=1.4):
        self.game.sleep(random.uniform(lo, hi))

    def go(self, page, do):
        """在 page 做一個動作並等下一頁。沒反應時再試一次，還是沒反應就停。"""
        for again in (False, True):
            self.think()
            do()
            try:
                return self.leave(page, 25)
            except NavStop:
                if again or self.eyes.page(self.game.grab()) != page:
                    raise
                self.say(f"{NAMES[page]}沒有反應，再試一次")

    def push(self, button):
        """等按鈕真的出現（頁面標題常比按鈕早出來）再點。"""
        self.wait(lambda im: self.eyes.button(im, button) is not None, 10, f"按鈕 {button}")
        self.game.click(button)

    def known(self):
        """回到認得的頁面。大世界要看到小地圖才算。"""
        for n in range(6):
            try:
                return self.wait(lambda im: (lambda p: None if p == "world" and not self.eyes.home(im) else p)(self.eyes.page(im)),
                                 10 if n == 0 else 6, "認得的頁面")
            except NavStop:
                if n == 5:
                    raise NavStop("按了 5 次 Esc 還是回不到認得的頁面") from None
                self.say("不認得目前的畫面，按 Esc 退回")
                self.game.press_esc()

    def enter(self, full=False):
        """走到按下「開始競祕」並離開選難度頁為止。full：就算已經站在牌桌旁，也從 Esc 選單開始走一次。"""
        page = self.known()
        near = not full and page == "world" and self.eyes.prompt(self.game.grab())
        asked = False
        for _ in range(12):
            self.say(f"目前在：{NAMES[page]}")
            if page == "page_stages" and self.on_rivals and not asked:      # 要先回選對手頁看空閒行程
                page = self.go(page, self.game.press_esc)
                continue
            if page == "page_stages":
                return self.start()
            if page == "page_rivals":
                if self.on_rivals:
                    self.on_rivals()
                    asked = True
                self.pick_fresh() if self.fresh else self.pick()
                page = self.challenge()
            elif page == "world" and near:
                page = self.walk()
            elif page == "world":
                page = self.go(page, self.game.press_esc)
            elif page == "page_map":
                self.think()
                self.push("fast_travel")
                self.wait(lambda im: self.eyes.page(im) != "page_map", 15, "過場")
                page, near = self.wait(lambda im: "world" if self.eyes.page(im) == "world" else None, 60, "傳送完成"), True
                self.think(1.2, 2.2)
            else:
                page = self.go(page, lambda p=page: self.push(CLICKS[p]))
        raise NavStop("繞了太多步還沒進到選難度頁")

    def challenge(self):
        """按「挑戰」。按不下去、而且畫面一直停在選對手頁，就當成這位還沒解鎖。"""
        try:
            return self.go("page_rivals", lambda: self.push("challenge"))
        except NavStop:
            if not (self.want or self.fresh) or self.eyes.page(self.game.grab()) != "page_rivals":      # 照遊戲：不是沒解鎖的問題
                raise
            raise self.lock(f"{self.rival} 打不開，可能還沒解鎖") from None

    def lock(self, why):
        self.closed[self.rival] = why
        return Locked(why)

    def pick_fresh(self):
        """從現在這一位開始，按 E 往下找還有沒過關的對手。"""
        for again in range(len(RIVALS) + 1):
            now = RIVALS[self.wait(self.eyes.rival, 8, "認得的對手") - 1]
            if now not in self.closed:
                try:
                    done, total = self.wait(self.progress, 6, f"{now} 的完成進度")
                except NavStop:
                    self.closed[now] = f"{now} 的進度讀不到，可能還沒解鎖"
                else:
                    if done < total:
                        self.say(f"{now} 完成 {done}/{total}，打還沒過的")
                        self.rival = now
                        return
                    self.closed[now] = ""
            if len(self.closed) == len(RIVALS):
                break
            self.say(f"{now} 沒有要打的，按 E 看下一位")
            self.think(0.4, 0.9)
            self.game.press("e")
            self.game.sleep(1.4)
        raise AllDone

    def choose(self):
        """選難度頁：這次要打第幾個難度；None 是照遊戲。沒解鎖就丟 Locked。"""
        if not self.fresh and not self.difficulty:
            return None
        count = len(sc_rivals.get(self.rival or RIVALS[0])["tiers"])
        try:
            rows = self.wait(lambda im: self.eyes.tiers(im, count), 6, "難度清單")
        except NavStop:
            if self.fresh:
                raise
            return self.difficulty               # 清單認不清楚：照以前的做法，直接點過去再看
        if self.fresh:
            if "open" not in rows:
                raise self.lock(f"{self.rival} 剩下的難度還沒解鎖")
            return rows.index("open") + 1
        if rows[self.difficulty - 1] == "lock":
            raise Locked(f"{self.rival or '這位對手'} 難度 {ROMAN[self.difficulty]} 還沒解鎖，要先打贏前一個難度")
        return self.difficulty

    def pick(self):
        """在選對手頁換到要打的那一位：認得名字才按 E，按完再認一次。"""
        for again in range(len(RIVALS) + 2):
            now = RIVALS[self.wait(self.eyes.rival, 8, "認得的對手") - 1]
            if not self.want or now == self.want:
                self.rival = now
                return
            self.say(f"現在是 {now}，要找 {self.want}，按 E 換下一位")
            self.think(0.4, 0.9)
            self.game.press("e")
            self.game.sleep(1.4)
        raise NavStop(f"換了一輪還找不到 {self.want}")

    def walk(self):
        """按住 W 連續往前走，看到 F 提示就停（由「手」邊走邊看）。"""
        for again in range(3):
            if not self.eyes.prompt(self.game.grab()):
                self.game.walk(random.uniform(4.0, 5.5))
            self.game.sleep(0.5)
            if self.eyes.prompt(self.game.grab()):               # 停下來後還在才按
                self.say("看到 F 提示")
                return self.go("world", lambda: self.game.press("f"))
        raise NavStop("往前走了三段還沒看到「F｜紅藤祕弈」")

    def start(self):
        """難度不對就點左邊清單換過去；確認右邊寫的難度對了才按「開始競祕」。"""
        want = self.choose()
        for again in range(3 if want else 0):
            now = self.wait(lambda im: self.eyes.normal(im, "stage_start") is not None and self.eyes.level(im), 8, "認得的難度和「開始競祕」")
            if now == want:
                break
            if again == 2:
                raise NavStop(f"難度換不過去，畫面是 {now}")
            self.say(f"畫面是難度 {now}，換成 {want}")
            self.think()
            self.push(f"row_{want}")
            self.game.sleep(1.2)
        self.wait(lambda im: self.eyes.normal(im, "stage_start") is not None, 8, "「開始競祕」（這個難度可能還沒解鎖）")
        self.think(1.0, 2.0)
        if self.on_stage:
            self.on_stage(self.game.grab())
        self.game.click("stage_start")
        self.wait(lambda im: self.eyes.page(im) != "page_stages", 20, "進入牌局")
        self.say("已按下開始競祕")