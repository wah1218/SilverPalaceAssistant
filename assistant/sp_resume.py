"""被使用者打斷之後怎麼接著做：把 sp_touch 的 Gate 和 sp_find 的找入口，接到咖啡、每日、紅藤原本的流程上。

全部從外面包，不改各功能的檔案。共同的做法：停手 → 等使用者停下來 → 重新看畫面 → 還在原位就重做那一步，
不在就找回入口再接。被打斷後 30 秒內出的狀況都當成是打斷造成的，超過就照原本的規則停下來說明。
"""
import cv2
import numpy as np

import sp_find
from sp_touch import Touched

AGAIN = "你剛才動過滑鼠或鍵盤，重新看一次畫面再接著做"


class Again(Exception):
    """這次停住是被打斷造成的：重新找入口再接。"""


def same_spot(a, b, rect, pad=10):
    """兩張圖在這個位置是不是同一個東西。"""
    if a is None or a.shape != b.shape:
        return False
    x, y, w, h = (int(v) for v in rect)
    cut = lambda im: im[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad]
    p, q = cut(a), cut(b)
    if p.size == 0:
        return False
    if p.std() < 3 or q.std() < 3:
        return float(np.abs(p.astype(int) - q.astype(int)).mean()) < 20
    return float(cv2.matchTemplate(p, q, cv2.TM_CCOEFF_NORMED)[0, 0]) >= 0.7


# ---- 咖啡工坊 ----
def coffee_inside(eyes, g):
    """咖啡自己看畫面：店裡、咖啡機前都可以接著做。"""
    def look(_):
        img = g.grab()
        return "in" if eyes.f_prompt(img) or eyes.classify(img, False).kind not in ("unknown", "quit", "refill") else None
    return look


def coffee(gate, b, emit, seek):
    """跑完設定的局數。b 是 Bot；seek() 找入口（沒開自動前往時是 None）。"""
    g, cfg = b.game, b.cfg
    total, done, now = int(cfg["rounds"]), 0, {"r": 0, "closing": False, "img": None}
    grab, click, stop_with, close, tell = g.grab, g.click, b.stop_with, b.close_workshop, b.emit

    def see(roi=None):
        img = grab(roi) if roi is not None else grab()
        if roi is None:
            now["img"] = img
        return img

    def press(rect, zone):
        if zone == "panel":                             # 做咖啡時 play() 自己會重看畫面
            return click(rect, zone)
        before = now["img"]
        while True:
            try:
                return click(rect, zone)
            except Touched:
                if not same_spot(before, see(), rect):
                    raise

    def halt(msg, img=None, kind="stopped"):
        if kind != "refill" and gate.fresh():
            raise Again(msg)
        return stop_with(msg, img, kind)

    def shut(sc=None):
        now["closing"] = True
        return close(sc)

    def say(kind, data=None):
        if kind == "round":
            now["r"], data = data[0], (data[0] + done, data[1] if cfg["until_low"] else total)
        tell(kind, data)
    g.grab, g.click, b.stop_with, b.close_workshop, b.emit = see, press, halt, shut, say
    while True:
        now["r"] = 0
        try:
            if seek and seek() == "world" and now["closing"]:
                return
            if now["closing"]:
                if b.look(False)[1].kind in ("lobby", "lobby_other"):
                    b.close_workshop()
                return
            return b.run()
        except (Touched, Again):
            b.log(AGAIN)
            done += max(0, now["r"] - 1)
            cfg["rounds"] = max(1, total - done)
            see()                                       # 等使用者停手


# ---- 每日領獎 ----
def daily(gate, runner, game):
    """runner、game 是類別（Runner、DailyGame）：之後建立的都會套用。"""
    import daily_flow
    from daily_vision import MouseMoved
    click, nudge, home, item = game.click, game._daily_nudge, runner.go_home, runner.run_item

    def press(self, *a, **k):
        try:
            return click(self, *a, **k)
        except MouseMoved as e:                         # 動得很少，Gate 沒當成有人在用；但點之前發現位置不對
            gate.touch()
            if not gate.dirty:
                raise
            raise Touched(str(e)) from e

    def drift(self, *a):
        try:
            nudge(self, *a)
        except Touched:                                 # 已經點完了，只是順手挪開時被打斷：不能當成沒點
            pass

    def go_home(self, *a, **k):
        while True:
            try:
                return home(self, *a, **k)
            except daily_flow.FirstClaimDone:
                raise
            except (Touched, daily_flow.FlowStop):
                if not gate.fresh():
                    raise
                self.game.grab()
                self.game.sleep(1.0)

    def run_item(self, it):
        for left in range(5, -1, -1):
            count = gate.count
            try:
                res = item(self, it)
            except daily_flow.FirstClaimDone:
                raise
            except (Touched, daily_flow.FlowStop):
                if gate.count == count and not gate.fresh() or not left:
                    raise
                res = None
            if res is not None and (gate.count == count or res.status not in (daily_flow.FAIL, daily_flow.UNSURE) or not left):
                return res
            self.say(f"{it.title}：{AGAIN}")
            self.at_menu = False
            self.game.grab()                            # 等使用者停手
            go_home(self)
    game.click, game._daily_nudge, runner.go_home, runner.run_item = press, drift, go_home, run_item


# ---- 一鍵自動化的兩項之間 ----
def home(gate, arrive):
    import daily_flow
    while True:
        try:
            return arrive()
        except (Touched, daily_flow.FlowStop):
            if not gate.fresh():
                raise
            gate.wait()


# ---- 紅藤秘弈 ----
def coffee_leave(stop, log):
    """要去紅藤、人卻在咖啡工坊：在選單就用咖啡自己的方式離開；正在製作或結算就不動。"""
    import bot
    import game
    import settings
    import vision
    made = {}

    def leave(img):
        if img.shape[:2] != (vision.H, vision.W):
            return False
        if not made:
            cfg = settings.load()
            made["eyes"] = vision.Vision(cfg["match"])
            g = made["game"] = game.Game(cfg, stop)
            g.locate()
            say = made["log"] = lambda m: log(m)
            say.event = lambda *a, **k: None
            made["bot"] = bot.Bot(cfg, g, made["eyes"], None, say)
        sc = made["eyes"].classify(img, False)
        if sc.kind in ("unknown", "refill"):
            return False
        if sc.kind == "quit" and "quit" in sc.buttons:
            log("在「結束經營」視窗按「退出」")
            made["game"].click(sc.buttons["quit"], "quit")
        elif sc.kind in ("lobby", "lobby_other"):
            log("人在咖啡工坊，先離開")
            if not made["bot"].close_workshop():
                raise sp_find.FindStop("離開咖啡工坊時停住了，請自己退出後再按一次開始")
        else:
            raise sp_find.FindStop("咖啡工坊正在製作或結算，沒有離開。做完後再按一次開始")
        made["game"].sleep(1.5)
        return True

    def ended(img):
        cfg = settings.load()
        made_eyes = made.get("eyes") or vision.Vision(cfg["match"])
        return img.shape[:2] == (vision.H, vision.W) and made_eyes.classify(img, False).kind in ("reward", "reward_done")
    leave.ended = ended
    return leave


def scarlet_inside(eyes, ocr, coffee_end=lambda img: False):
    """紅藤自己看畫面：牌局、結算頁、選對手、選難度、牌桌前都可以接著做。
    coffee_end(img)：是不是咖啡工坊的結算頁。兩邊的「退出／重新挑戰」按鈕一樣，要先分開。"""
    def look(img):
        phase = eyes.phase(img)
        if phase in ("reward", "done") and coffee_end(img):
            return None
        if phase or eyes.page(img) in ("page_rivals", "page_stages") or eyes.home(img) and eyes.prompt(img) or eyes.lost_page(img, ocr):
            return "in"
        return None
    return look


def scarlet(gate, sc_loop, skip, make_seek):
    """換掉 sc_loop.Loop。make_seek(parts) 回傳找入口的函式。"""
    import sc_exit
    from daily_vision import ClickRefused
    leave = sc_exit.leave
    rest = lambda p: (p.game.grab(), p.game.sleep(1.0))
    past = ("page_rivals", "page_stages", "world")

    def go(*a, **k):
        while True:
            try:
                return leave(*a, **k)
            except (sc_exit.ExitStop, ClickRefused):
                if not gate.fresh():
                    raise
                a[0].grab()
                a[0].sleep(1.0)
    sc_exit.leave = go

    class Loop(sc_loop.Loop):
        def __init__(self, cfg, parts):
            super().__init__(cfg, parts)
            g, player, nav = parts.game, parts.player, parts.nav
            seek = make_seek(parts)

            def find():
                try:
                    return seek()
                except sp_find.FindStop as e:
                    raise sc_loop.LoopStop(str(e)) from None
            self.find = find
            order, ready, step, enter = g.order, g.ready, player.step, nav.enter

            def send(do, **kw):
                if do not in ("focus", "quit"):
                    if gate.dirty:
                        raise ClickRefused("你動了滑鼠，沒有點")
                gate.busy = True                        # 「手」是另一個程式，它送的輸入不能當成人動的
                try:
                    return order(do, **kw)
                except ClickRefused as e:
                    if "被人移動" in str(e):
                        gate.touch()
                    raise
                finally:
                    gate.sent, gate.busy = gate.clock(), False

            def front():
                if gate.dirty:
                    gate.wait()
                return ready()

            def one_step():
                while True:
                    try:
                        return step()
                    except (sc_loop.sc_play.GameOver, sc_loop.sc_play.GameLost, sc_loop.Stopped):
                        raise
                    except (ClickRefused, sc_loop.OcrError, sc_loop.sc_play.NeedHelp) as e:
                        if not gate.fresh():
                            raise
                        player.save()
                        parts.say(f"{AGAIN}（{e}）")
                        rest(parts)

            def go_in(*a, **k):
                while True:
                    try:
                        return enter(*a, **k)
                    except (sc_loop.Finish, sc_loop.Stopped, sc_loop.Locked, sc_loop.AllDone):
                        raise
                    except Exception:
                        if not gate.fresh():
                            raise
                        parts.say(AGAIN)
                        rest(parts)
                        if parts.eyes.phase(g.grab()) in sc_loop.PLAYING:      # 其實已經進到牌局了
                            return None
                        find()
            g.order, g.ready, player.step, nav.enter = send, front, one_step, go_in

        def one(self, resume):                          # 跳過：這一局打完就回大世界，不再開新的一局
            if skip.is_set() and resume is None:
                raise sc_loop.Finish("你按了跳過")
            return super().one(resume)

        def settle(self, won):
            p = self.p
            while True:
                try:
                    return super().settle(won)
                except (sc_loop.Finish, sc_loop.Stopped):
                    raise
                except Exception:
                    if not gate.fresh():
                        raise
                    p.say(AGAIN)
                    rest(p)
                    img = p.game.grab()
                    if p.eyes.page(img) in past or p.eyes.phase(img) == "done":
                        p.say("結算頁已經離開，這一局領了幾份不確定，先記 0 份")
                        return 0

        def run(self):
            self.find()
            return super().run()
    sc_loop.Loop = Loop
