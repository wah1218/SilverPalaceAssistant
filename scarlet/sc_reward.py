"""領獎頁：讀空閒行程、份數、消耗，把份數減到要領的數量，核對後才按一次「領取獎勵」。
  sc_reward.py ready|claim [每局最多幾份=0 不限] [領之前空閒行程要超過=20]      ready 只調份數不領
"""
import sys
import time

sys.dont_write_bytecode = True
import cv2

import sc_eyes
import game as cgame
from daily_vision import ClickRefused
from sc_game import ScarletGame
from sc_ledger import Ledger
from sc_ocr import Ocr, fraction, number

IDLE, COUNT, COST = (1734, 44, 1838, 80), (915, 587, 1005, 617), (1150, 920, 1300, 955)          # 消耗要連「消耗：」一起讀，單獨一個數字會漏
WIN_PRIZE = 5000                            # 贏局每份給多少；輸局每份一樣多才領
PRIZE = (910, 718, 1010, 754)               # 結算頁獎勵圖示下面的數字
MOST = 40                                   # 份數最多認到幾份：打完紅藤盡頭是 26 份，普通局 20 份以下；再大就當成讀錯
EACH = 5                                    # 每份消耗；畫面不是這個數就停下來問
FLOOR = 20                                  # 空閒行程要超過這個數才領（之後放進介面）


class RewardStop(Exception):
    pass


def shares(idle, want, most, floor=FLOOR, each=EACH):
    """要領幾份：領之前空閒行程要超過 floor 才領；可以領就領付得起的最多份，領完低於 floor 也沒關係。
    want 是每局上限，0 是不限。回傳 0 是不領。"""
    return min(want or most, most, idle // each) if idle > floor else 0


def read_lost(eyes, ocr, img, buttons=None):
    """三個按鈕的結算頁（輸局，或重打已過關的難度贏了；buttons 是認那一頁按鈕的函式）：(空閒行程, 份數, 最多幾份, 消耗)。輸局的獎勵每份少於贏局的 5000，或讀不到，就回 None。"""
    if "領取獎勵" not in (buttons or eyes.lost_buttons)(img, ocr):
        return None
    y0 = COST[1] - 10
    cost = next((number(l[4]) for l in ocr.lines(img[y0:COST[3] + 10, COST[0]:COST[2] + 120], 3.0) if "耗" in l[4]), None)
    if cost is None:
        cost = number("".join(l[4] for l in sorted(ocr.lines(img[y0:COST[3] + 10, COST[0]:COST[2] + 120], 3.0))))
    if cost is None:
        cost = red_cost(ocr, img)
    for zoom in (2.0, 3.0, 4.0):
        idle, count = (fraction(t) for t in ocr.rows(img, [IDLE, COUNT], zoom))
        if idle and count and cost and idle[1] == 300 and 1 <= count[0] <= count[1] <= MOST and cost % count[0] == 0:
            if not buttons and not paid(ocr, img, count[0]):
                return None
            return idle[0], *count, cost
    return None


def red_cost(ocr, img):
    """空閒行程不夠時「消耗」的數字是紅色，轉成灰階太暗會漏讀（2026-12-25 實機）：每一點取最亮的顏色再讀，三種倍率至少兩種一樣才算。"""
    bright = cv2.cvtColor(img[COST[1] - 10:COST[3] + 10, COST[0]:COST[2] + 120].max(axis=2), cv2.COLOR_GRAY2BGR)
    seen = [number(t) for z in (2.0, 3.0, 4.0) if "耗" in (t := "".join(l[4] for l in sorted(ocr.lines(bright, z))))]
    return next((n for n in seen if n and seen.count(n) >= 2), None)


def paid(ocr, img, count):
    """輸局：畫面上的獎勵是這幾份的總數，每份要和贏局一樣多。只留白字再讀（背景會干擾），四種倍率至少三種對得上才算。"""
    x0, y0, x1, y1 = PRIZE
    white = cv2.cvtColor(cv2.threshold(img[y0:y1, x0:x1].min(axis=2), 170, 255, cv2.THRESH_TOZERO)[1], cv2.COLOR_GRAY2BGR)
    seen = [number("".join(l[4] for l in ocr.lines(white, z))) for z in (2.0, 3.0, 4.0, 5.0)]
    return seen.count(count * WIN_PRIZE) >= 3


def read(ocr, img):
    """(空閒行程, 份數, 最多幾份, 消耗)；有一個讀不到或對不起來就回 None。"""
    for zoom in (2.0, 3.0, 4.0):
        a, b, c = ocr.rows(img, [IDLE, COUNT, COST], zoom)
        idle, count, cost = fraction(a), fraction(b), number(c) if "耗" in c else None
        if idle and count and cost is None:
            cost = red_cost(ocr, img)
        if idle and count and cost and idle[1] == 300 and 1 <= count[0] <= count[1] <= MOST and cost % count[0] == 0:
            return idle[0], *count, cost
    return None


class Reward:
    def __init__(self, game, eyes, ocr, say, shot, book=None):
        self.book, self.lost = book or Ledger(say), False     # lost：現在是三個按鈕的結算頁："lost" 輸局、"won" 重打贏了；False 是一般領獎頁
        self.g, self.eyes, self.ocr, self.say, self.shot = game, eyes, ocr, say, shot

    def buttons(self, img, ocr=None):
        return (self.eyes.won_buttons if self.lost == "won" else self.eyes.lost_buttons)(img, self.ocr)

    def look(self):
        """同樣的讀數連續兩次才採用。"""
        last = None
        for _ in range(10):
            img = self.g.grab()
            if self.eyes.danger(img):
                raise RewardStop("跳出確認或補充視窗")
            got = read_lost(self.eyes, self.ocr, img, self.eyes.won_buttons if self.lost == "won" else None) if self.lost else read(self.ocr, img) if self.eyes.phase(img) == "reward" else None
            if got and got == last:
                return got, img
            last = got
            self.g.sleep(0.4)
        raise RewardStop("領獎頁的數字讀不清楚")

    def ready(self, want=0, floor=FLOOR):
        """把份數調好，回傳要領幾份；0 是空閒行程不夠。"""
        (idle, count, most, cost), img = self.look()
        self.say(f"空閒行程 {idle}，目前 {count}/{most} 份，消耗 {cost}")
        if cost != EACH * count:
            raise RewardStop(f"每份消耗不是 {EACH}")
        n = min(shares(idle, want, most, floor), count)          # 頁面一開始就是付得起的最多份，只會往下減
        if n == 0:
            self.say(f"空閒行程 {idle} 不能領（領之前要超過 {floor}），不領")
            return 0
        while count > n:
            rect = self.eyes.button(img, "rw_minus")
            if not rect:
                raise RewardStop("找不到「－」")
            self.g.tap(rect)
            self.g.sleep(0.4)
            (_, now, _, _), img = self.look()
            if now != count - 1:
                raise RewardStop(f"按「－」後份數是 {now}，不是 {count - 1}")
            count = now
        if count != n:
            raise RewardStop(f"份數是 {count}，不是 {n}")
        self.say(f"份數已調成 {n}")
        return n

    def open(self):
        """整局結束的畫面先按「點選空白處繼續」進到領獎頁；重打已過關的難度時是另一種版面，記在 self.lost。"""
        self.lost = False
        for _ in range(6):
            img = self.g.grab()
            now = self.eyes.phase(img)
            if now == "reward":
                return
            hit = self.eyes.find(img, "tb_goon", 0.75) if now == "final" else None
            if hit:
                self.say("按「點選空白處繼續」")
                self.g.tap(hit.rect)
                self.g.sleep(2.5)
            elif now == "final" and self.eyes.won_buttons(img, self.ocr):
                self.lost = "won"
                return
            else:
                self.g.sleep(0.6)
        raise RewardStop("進不到領獎頁")

    def claim_lost(self, want=0, floor=FLOOR):
        """輸局結算頁的領獎，規則和贏局一樣；每份比贏局少或讀不清楚就不領，回傳 0。"""
        self.lost = "lost"
        try:
            try:
                self.look()
            except RewardStop as e:
                self.say(f"輸局獎勵不領：{e}，或每份不是 {WIN_PRIZE}")
                return 0
            return self.claim(want, floor)
        finally:
            self.lost = False

    def claim(self, want=0, floor=FLOOR):
        """只按一次「領取獎勵」。"""
        if not self.lost:
            self.open()
        try:
            old = self.book.read()
        except ValueError as e:
            raise RewardStop(f"{e}。分不清楚有沒有扣過，不領；請自己在遊戲裡按「領取獎勵」或「跳過」，再重新啟動")
        if old:
            raise RewardStop(f"上次按到一半就停了（{old['at']}，準備扣 {old['cost']}，當時空閒行程 {old['idle']}），分不清楚有沒有扣過，不再按；"
                             "請自己在遊戲裡按「領取獎勵」或「跳過」，再重新啟動")
        n = self.ready(want, floor)
        if not n:
            return 0
        (idle, count, _, cost), img = self.look()
        rect = self.buttons(img).get("領取獎勵") if self.lost else self.eyes.button(img, "rw_claim")
        if count != n or cost != EACH * n or not rect:
            raise RewardStop(f"最後核對不符：{count} 份，消耗 {cost}")
        self.shot("reward_before", img)
        self.say(f"領 {n} 份，消耗 {cost}，領之前空閒行程 {idle}")
        self.book.begin(idle, n, cost)                        # 先記帳再按
        try:
            self.g.tap(rect)
        except ClickRefused as e:
            if "沒有點" in str(e):                             # 確定沒有按下去
                self.book.close("unclaimed")
            raise
        for i in range(16):
            self.g.sleep(0.5)
            img = self.g.grab()
            self.shot(f"reward_after{i}", img)
            if self.eyes.danger(img):
                raise RewardStop("按下後跳出確認或補充視窗，沒有再按")
            if self.eyes.phase(img) == "done" or self.lost and (b := self.buttons(img)) and "領取獎勵" not in b:
                self.book.close("claimed")
                return n
        raise RewardStop("按了「領取獎勵」，但沒看到領完的畫面，沒有再按")


def main(args):
    cgame.enable_dpi_awareness()
    eyes = sc_eyes.ScarletEyes()
    g = ScarletGame(eyes)
    g.locate()
    folder = sc_eyes.HERE / "logs" / f"reward_{time.strftime('%Y%m%d')}"
    folder.mkdir(parents=True, exist_ok=True)

    def shot(name, img):
        sc_eyes.save_pic(folder / f"{time.strftime('%H%M%S')}_{name}.png", img)
    ocr = Ocr()
    try:
        r = Reward(g, eyes, ocr, lambda m: print(time.strftime("%H:%M:%S"), m, flush=True), shot)
        nums = [int(a) for a in args[1:]]
        print("結果：", {"ready": r.ready, "claim": r.claim}[args[0]](*nums))
    except Exception as e:
        print(f"停下：{type(e).__name__}：{e}")
    finally:
        ocr.close()
    if g.ready():
        sc_eyes.save_pic(sc_eyes.HERE / "shots" / "now.png", g.grab())


if __name__ == "__main__":
    main(sys.argv[1:])