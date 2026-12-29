"""流程控制：F 進咖啡工坊 -> 繁忙時段營業 -> 開始製作 -> 照訂單做咖啡 -> 打發 -> 結算 -> 領獎
-> 重新挑戰或退出。不含介面，也不直接碰 Windows。"""
import csv
import json
import queue
import random
import threading
import time
from datetime import datetime
from pathlib import Path

import cv2

import meter
import vision
from game import BLANK, NotReady, Stopped, ahead
from vision import NAMES, PAGE

LOGS = Path(__file__).resolve().parent / "logs"
STAMINA_ROI = (1622, 44, 1724, 80)          # 大廳右上角的空閒行程
SETTLE_STAMINA_ROI = (1735, 40, 1840, 85)   # 結算畫面右上角的空閒行程
# 非 16:9、介面靠邊對齊時，虛擬 1920x1080 畫面的分段（見 vision.Layout）。
# 比 16:9 寬：x<560 靠左（訂單、分頁、步驟名稱），560~1400 置中（計時條、量條、結算視窗），>1400 靠右（材料、開始、空閒行程）。
# 比 16:9 高：y<140 靠上（計時條、分頁、空閒行程），140~845 置中（訂單、材料、量條、視窗），>845 靠下（步驟名稱、按鈕）。
SPLITS = {"wide": (560, 1400), "tall": (140, 845)}
STEP_NAME = {"step1": "Step1 咖啡豆＆杯型", "step2": "Step2 配料選擇", "gauge": "Step4 牛奶打發", "ingame": "小遊戲中（未知步驟）",
             "lobby": "大廳", "lobby_other": "大廳（不在繁忙時段分頁）", "settle": "營業完成（動畫）",
             "settle_tap": "營業完成", "reward": "領取獎勵", "reward_done": "重新挑戰或退出",
             "refill": "空閒行程補充視窗", "quit": "結束經營視窗", "unknown": "未知畫面"}
SETTLE = ("settle", "settle_tap", "reward", "reward_done")
REREAD = 0.8        # 圖示認不出時，先重看畫面這麼多秒（常是背景剛好像咖啡豆，格子對歪了），還是認不出才問 DeepSeek
REFILL_MSG = "跳出「空閒行程補充」視窗。程式什麼都沒按，請自己處理"
LOCKED_MSG = "「繁忙時段營業」還沒解鎖。請先在「日常營業」過關解鎖，再按開始"


def plan_clicks(wanted, panel):
    """比較訂單和目前勾選，回傳要點的格子：先取消多選的，再勾缺的。單選組換選項時不用先取消。"""
    group = lambda k: k.split("_")[0] if k.startswith(("bean_", "cup_", "syrup_")) else k
    need = {group(k) for k in wanted}
    off = [k for k, it in panel.items() if it.selected and k not in wanted and group(k) not in need]
    return off + [k for k in wanted if k in panel and not panel[k].selected]


class Tracker:
    """由最近幾張畫面估計箭頭速度，預測按下去真正生效那一刻的位置。"""

    def __init__(self):
        self.h, self.dir = [], 0

    def add(self, t, y):
        d = y - self.h[-1][1] if self.h else 0
        if abs(d) > 1:                         # 轉折點常會停一格，所以和「上次真的有動」的方向比
            way = 1 if d > 0 else -1
            if way == -self.dir:               # 折返了，之前的位置都不能用
                self.h = []
            self.dir = way
        self.h = [p for p in self.h if t - p[0] < 0.15][-5:] + [(t, y)]

    def predict(self, ahead):
        """回傳 ahead 秒後的位置；資料不夠回傳 None。"""
        if len(self.h) < 3:
            return None
        ts, ys = zip(*self.h)
        mt, my = sum(ts) / len(ts), sum(ys) / len(ys)
        var = sum((t - mt) ** 2 for t in ts)
        if var <= 0:
            return None
        v = sum((t - mt) * (y - my) for t, y in self.h) / var
        return ys[-1] + v * ahead


class RunLog:
    """一次執行的紀錄資料夾。存圖在背景做，不拖慢操作。"""

    def __init__(self, emit, root=LOGS):
        self.dir = Path(root) / datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
        self.dir.mkdir(parents=True)
        self.emit, self.n, self.q = emit, 0, queue.Queue(maxsize=40)
        self.text = open(self.dir / "log.txt", "a", encoding="utf-8")
        self.events = open(self.dir / "events.jsonl", "a", encoding="utf-8")
        self.lock = threading.Lock()
        self.worker = threading.Thread(target=self._write, daemon=True)
        self.worker.start()

    def __call__(self, msg):
        with self.lock:
            self.text.write(f"{datetime.now():%H:%M:%S.%f}"[:-3] + f" {msg}\n")
            self.text.flush()
        self.emit("log", msg)

    def event(self, kind, img=None, **data):
        self.n += 1
        if img is not None:
            data["image"] = f"{self.n:04d}_{kind}.jpg"
            try:
                self.q.put_nowait((self.dir / data["image"], img.copy()))
            except queue.Full:
                data["image"] = None
        self.events.write(json.dumps({"t": round(time.time(), 3), "kind": kind, **data}, ensure_ascii=False) + "\n")
        self.events.flush()

    def _write(self):
        while (job := self.q.get()) is not None:
            _, buf = cv2.imencode(".jpg", job[1], [cv2.IMWRITE_JPEG_QUALITY, 92])
            buf.tofile(job[0])

    def close(self):
        self.q.put(None)
        self.worker.join(5)
        self.text.close()
        self.events.close()


class Bot:
    def __init__(self, cfg, game, eyes, asker, log, emit=lambda *_: None):
        self.cfg, self.game, self.eyes, self.asker, self.log, self.emit = cfg, game, eyes, asker, log, emit
        self.target, self.served, self.asked, self.cup_t0 = None, 0, {}, None
        self.page_t0 = None              # 停在同一頁（Step1／Step2）從什麼時候開始
        self.unsure_t0 = None            # 這張訂單從什麼時候開始有認不出的圖示
        self.meter = meter.Meter(log, lambda: time.monotonic())      # 每一步花多久，只寫紀錄

    # ---- 共用 ----
    def look(self, with_panel=True):
        waiting = False
        while not self.game.ready():
            if not waiting:
                self.log("遊戲不在前景，暫停中，切回遊戲就會繼續")
                waiting = True
                self.meter.paused()
            self.game.sleep(0.3)
        t0 = time.monotonic()
        img = self.game.grab()
        t1 = time.monotonic()
        sc = self.eyes.classify(img, with_panel)
        self.meter.look(t0, t1, time.monotonic(), sc)
        self.emit("status", {"step": STEP_NAME[sc.kind], "timer": sc.timer})
        return img, sc

    def wait(self, test, timeout, interval=0.08):
        """一直看到 test(畫面) 成立或逾時。回傳 (最後一張圖, 畫面, 是否成立)。"""
        end = time.monotonic() + timeout
        while True:
            img, sc = self.look()
            if test(sc) or time.monotonic() > end:
                return img, sc, test(sc)
            self.rest(sc, interval)

    def rest(self, sc, seconds):
        """等畫面。選材料和打發時滑鼠不動，免得滑過別的材料；其他時候偶爾小幅移開。"""
        (self.game.sleep if sc.kind in ("step1", "step2", "gauge") else self.game.idle)(seconds)

    def read_order(self, img, ask=True):
        """讀最上面的訂單；認不出的圖示問 DeepSeek（同一格同一內容不重複問）。ask=False 就留空不問。"""
        found = self.eyes.orders(img, 1)
        if not found:
            return None
        o = found[0]
        for i, s in enumerate(o.slots if ask else ()):
            if s.item:
                continue
            x, y, w, h = s.rect
            crop = img[y:y + h, x:x + w]
            sig = (i, cv2.resize(crop, (6, 6), interpolation=cv2.INTER_AREA) // 24).__repr__()
            if sig not in self.asked:
                self.log(f"第 {i + 1} 個圖示不確定（分數 {s.score}），請 DeepSeek 判斷")
                self.asked[sig] = self.asker.icon(crop)
                self.log.event("ask_icon", crop, slot=i, score=s.score, margin=s.margin, answer=self.asked[sig])
            s.item = self.asked[sig]
        return o

    # ---- 模擬模式 ----
    def watch(self):
        """只看不按：畫面有變化就說明「如果是真的會做什麼」。"""
        self.log("模擬模式：只看不按")
        last = None
        while True:
            img, sc = self.look()
            note = STEP_NAME[sc.kind]
            if sc.kind in ("step1", "step2"):
                o = self.read_order(img)
                if o:
                    self.emit("order", [s.item for s in o.slots])
                    todo = plan_clicks([k for k in o.items if k in PAGE[sc.kind]], sc.panel)
                    note += f"｜訂單：{o.text()}｜會點：{'、'.join(NAMES[k] for k in todo) or '不用點'}，然後按空白鍵"
                else:
                    note += "｜看不到訂單"
            elif sc.kind == "gauge":
                g = sc.gauge
                inside = g.arrow is not None and g.inner[0] <= g.arrow <= g.inner[1]
                note += f"｜黃色區 {g.inner}｜箭頭{'在區內' if inside else '不在區內'}"
            elif sc.kind == "lobby":
                note += "｜會按「開始製作」"
            elif sc.kind == "lobby_other":
                note += "｜會切到「繁忙時段營業」"
            elif sc.kind == "settle_tap":
                note += "｜會點空白處"
            elif sc.kind == "reward":
                go, why = self.can_claim(img, ask=False)
                note += f"｜{why}｜" + ("會按「領取獎勵」" if go else "不領獎，局數還沒做完就按「重新挑戰」，做完了按「跳過並退出」")
            elif sc.kind == "reward_done":
                note += "｜局數還沒做完就按「重新挑戰」，做完了按「退出」"
            elif sc.kind == "refill":
                note += "｜會停止，什麼都不按"
            elif sc.kind == "quit":
                note += "｜會按「退出」"
            elif sc.kind == "unknown" and self.eyes.f_prompt(img):
                note = "看到「F｜咖啡工坊」提示｜會按 F"
            if note != last:
                self.log(note)
                self.log.event("watch_" + sc.kind, img, note=note)
                last = note
            self.game.sleep(0.2)

    # ---- 正式執行 ----
    def run(self):
        if self.cfg["dry_run"]:
            return self.watch()
        with ahead(self.cfg.get("busy_first"), self.log) as self.meter.first:
            return self._run()

    def _run(self):
        if not self.open():
            return
        until = self.cfg["until_low"]                # 不限局數，做到空閒行程不夠領獎
        total, r = (float("inf") if until else int(self.cfg["rounds"])), 0
        shown = "不限" if until else total
        while True:
            r += 1
            self.emit("round", (r, shown))
            self.log(f"第 {r}/{shown} 局")
            if not self.enter():
                return
            end = self.play()
            if not end:
                return
            self.log(f"第 {r} 局結束")
            if r >= total:
                self.log("設定的局數都做完了")
            if end == "lobby":                       # 沒經過結算就回到大廳
                if r >= total:
                    return self.close_workshop()
                self.game.pause("between_rounds")
                continue
            if self.settle(more=r < total) != "retry":
                return

    def open(self):
        """等「F｜咖啡工坊」提示，看到才按 F。已經在咖啡工坊裡就直接接著做。
        auto_travel 開著、又不在咖啡機前時，先從大世界走過來（nav.py）。"""
        if self.cfg.get("auto_travel"):
            import nav
            try:
                nav.Nav(self.game, self.eyes, self.log, self.cfg["timeout"]["walk"]).run()
            except nav.NavStop as e:
                return self.stop_with(f"走到咖啡工坊時停下：{e}", self.game.grab())
        self.log(f"等待「F｜咖啡工坊」提示（最多 {self.cfg['timeout']['f_prompt']:g} 秒）")
        end = time.monotonic() + self.cfg["timeout"]["f_prompt"]
        while True:
            img, sc = self.look(False)
            if sc.kind == "refill":
                return self.stop_with(REFILL_MSG, img, "refill")
            if sc.kind not in ("unknown", "quit"):
                self.log("已經在咖啡工坊裡，接著做")
                self.emit("notice", "已在咖啡工坊裡，隨時可以按 F12 停止")
                return True
            if self.eyes.f_prompt(img):
                self.log("看到「F｜咖啡工坊」提示，按 F")
                self.log.event("f_prompt", img)
                self.game.press_f()
                img, sc, ok = self.wait(lambda s: s.kind in ("lobby", "lobby_other"), 8)
                if ok:
                    self.emit("notice", "已進入咖啡工坊，隨時可以按 F12 停止")
                return True if ok else self.stop_with("按了 F 但沒有看到咖啡工坊的選單", img)
            if time.monotonic() > end:
                return self.stop_with("沒有看到「F｜咖啡工坊」提示，沒有開始。請讓角色站在咖啡機前再按開始", img)
            self.game.sleep(0.3)

    def can_claim(self, img, ask=True, roi=SETTLE_STAMINA_ROI):
        """空閒行程夠不夠領獎（不低於下限，而且至少領得起一份）。只管領獎，不管打不打。
        回傳 (能不能領, 說明)。只看位數就能判斷時不問 DeepSeek；ask=False 又判斷不了時，第一個是 None。"""
        x0, y0, x1, y1 = self.eyes.find_stamina(img) or roi        # 從畫面找數字的位置；找不到才用預設範圍
        crop, need = img[y0:y1, x0:x1], max(self.cfg["rechallenge_min"], self.cfg["stamina_cost"])
        d = self.eyes.stamina_digits(crop)
        if d:
            lo, hi = (10 ** (d - 1) if d > 1 else 0), 10 ** d - 1
            if lo >= need:
                return True, f"空閒行程是 {d} 位數，至少 {lo}，不少於領獎下限 {need:g}"
            if hi < need:
                return False, f"空閒行程是 {d} 位數，最多 {hi}，少於領獎下限 {need:g}"
        if not ask:
            return None, "只看位數判斷不了，領獎前會請 DeepSeek 讀數字"
        have = self.asker.stamina(crop)
        if have is None:
            return False, "看不清楚空閒行程，為了安全不領獎"
        return have[0] >= need, f"空閒行程 {have[0]}，領獎下限 {need:g}"

    def settle(self, more):
        """結算：點空白處 -> 領獎（不夠領就跳過）-> 重新挑戰或退出。回傳 "retry" / "exit" / False。
        設了局數就一定做完；只有「做到領不了獎為止」（until_low）才會因為不能領獎而退出。"""
        t, until, no_claim = self.cfg["timeout"]["settle"], self.cfg["until_low"], ""
        img, sc, ok = self.wait(lambda s: s.kind in ("settle_tap", "reward", "reward_done", "refill"), t)
        if not ok:
            return self.stop_with("結算畫面一直沒有出現「點選空白處繼續」", img)
        if sc.kind == "settle_tap":
            self.log.event("settle", img)
            blank = sc.buttons.get("blank", BLANK)             # 由「點選空白處繼續」的位置算出的空白區
            for tries in range(4):
                if tries:
                    # 結算畫面剛淡入時點擊會被遊戲吃掉（2026-12-21 第五次實機），畫面沒變就再點一次
                    self.log(f"點了空白處畫面沒變，再點一次（第 {tries + 1} 次）")
                else:
                    self.game.sleep(0.6)               # 等結算畫面淡入完成再點
                    self.log("點空白處繼續")
                self.game.click(blank, "blank")
                img, sc, ok = self.wait(lambda s: s.kind in ("reward", "reward_done", "refill"), 3)
                if ok:
                    break
            if not ok:
                return self.stop_with("點了空白處但沒有看到領獎畫面", img)
        if sc.kind == "reward":
            can, why = self.can_claim(img)
            self.log.event("reward", img, claim=can, reason=why)
            self.log(why)
            if can:
                if "claim" not in sc.buttons:
                    return self.stop_with("空閒行程夠，但找不到「領取獎勵」", img)
                self.log("按「領取獎勵」")
                self.game.click(sc.buttons["claim"], "claim")
                img, sc, ok = self.wait(lambda s: s.kind in ("reward_done", "refill"), 8)
                if not ok:
                    return self.stop_with("按了領取獎勵但畫面沒有變成「退出／重新挑戰」", img)
            else:
                no_claim = why
                self.emit("notice", f"{why}，這一局不領獎")
        if sc.kind == "refill":
            return self.stop_with(REFILL_MSG, img, "refill")
        if not more:
            go, why = False, f"已完成設定的 {self.cfg['rounds']} 局"
        elif not until:
            go, why = True, "還沒做完設定的局數"
        else:
            go, why = (False, no_claim) if no_claim else self.can_claim(img)       # 剩下的不夠領下一局，就不用再打
        again, leave = ("skip_retry", "skip_exit") if no_claim else ("retry", "exit")
        if (again if go else leave) not in sc.buttons:
            return self.stop_with(f"不領獎，但找不到「{'重新挑戰' if go else '跳過並退出'}」", img)
        self.log.event("skipped" if no_claim else "reward_done", img, retry=go, reason=why)
        self.log(why)
        if go:
            self.log("不領獎，按「重新挑戰」" if no_claim else "按「重新挑戰」")
            self.game.click(sc.buttons[again], again)
            img, sc, ok = self.wait(lambda s: s.timer is not None or s.kind in ("step1", "step2", "gauge", "lobby",
                                                                            "lobby_other", "refill"),
                                    self.cfg["timeout"]["start_game"])
            if sc.kind == "refill":
                return self.stop_with(REFILL_MSG, img, "refill")
            return "retry" if ok else self.stop_with("按了重新挑戰但沒有開始", img)
        self.emit("notice", why + "，退出")
        self.log("按「跳過並退出」" if no_claim else "按「退出」")
        self.game.click(sc.buttons[leave], leave)
        img, sc, ok = self.wait(lambda s: s.kind in ("lobby", "lobby_other", "refill"), 10)
        if sc.kind == "refill":
            return self.stop_with(REFILL_MSG, img, "refill")
        if not ok:
            return self.stop_with("按了退出但沒有回到咖啡工坊選單", img)
        return "exit" if self.close_workshop(sc) else False

    def close_workshop(self, sc=None):
        """在咖啡工坊選單按右上角叉叉，再在「結束經營」視窗按退出。"""
        if sc is None or "close" not in sc.buttons:
            img, sc, ok = self.wait(lambda s: "close" in s.buttons, 5)
            if not ok:
                return self.stop_with("找不到右上角的叉叉", img)
        self.log("按右上角叉叉")
        self.game.click(sc.buttons["close"], "close")
        # 有時會跳「結束經營」視窗（結算後），有時直接離開（剛進來就退出）
        end, since = time.monotonic() + 8, None
        while True:                            # 轉場時也會短暫認不出畫面，所以要穩定 1.5 秒才算真的離開
            img, sc = self.look(False)
            now = time.monotonic()
            if sc.kind == "quit" and "quit" in sc.buttons:
                break
            since = (since or now) if sc.kind == "unknown" else None
            if since and now - since >= 1.5:
                break
            if now > end:
                return self.stop_with("按了叉叉但畫面沒有變化", img)
            self.game.sleep(0.1)
        if sc.kind == "quit":
            self.log("「結束經營」視窗按「退出」")
            self.game.click(sc.buttons["quit"], "quit")
            img, sc, ok = self.wait(lambda s: s.kind == "unknown", 6)
            if not ok:
                return self.stop_with("按了退出但「結束經營」視窗還在", img)
        self.log.event("closed", img)
        self.log("已離開咖啡工坊，程式結束")
        self.emit("closed", None)
        return True

    def stop_with(self, msg, img=None, kind="stopped"):
        unsure = getattr(self.game, "ratio_unsure", None)
        if unsure:                                            # 非 16:9 又沒認出版面：說明原因
            msg += f"（{unsure}；可以改成 16:9 解析度再試）"
        self.emit("notice", msg)
        self.log("停止：" + msg)
        self.log.event(kind, img, message=msg)
        return False

    def enter(self):
        """從大廳開始一局。已經在小遊戲裡就直接接著做。"""
        img, sc, ok = self.wait(lambda s: s.kind != "unknown", self.cfg["timeout"]["unknown_screen"])
        if not ok:
            return self.stop_with("認不出目前畫面，請先開到咖啡工坊", img)
        if sc.kind not in ("lobby", "lobby_other"):
            self.log("已經在小遊戲裡，接著做")
            return True
        until, need = self.cfg["until_low"], max(self.cfg["rechallenge_min"], self.cfg["stamina_cost"])
        go, why = self.can_claim(img, ask=until, roi=STAMINA_ROI)        # 設了局數就照打，這裡只是先讓人知道領不領得到
        self.log(why)
        self.emit("stamina", {True: "夠領獎", False: "不夠領獎", None: "領獎前再看"}[go])
        self.log.event("lobby", img, claim=go, reason=why)
        if until and not go:
            msg = f"空閒行程不到 {need:g} 點，領不了獎，未開始"
            self.emit("notice", msg)
            self.log(msg + "，退出咖啡工坊")
            self.log.event("low_stamina", img, reason=why)
            self.close_workshop(sc)
            return False
        if sc.kind == "lobby_other":
            if not sc.tab:
                return self.stop_with("找不到「繁忙時段營業」分頁，沒有開始", img)
            if self.eyes.busy_locked(img):
                return self.stop_with(LOCKED_MSG, img, "locked")
            self.log("切到「繁忙時段營業」")
            self.game.click(sc.tab, "tab")
            img, sc, ok = self.wait(lambda s: s.kind == "lobby", 4)
            if not ok:
                if self.eyes.busy_locked(img):
                    return self.stop_with(LOCKED_MSG, img, "locked")
                return self.stop_with("切換分頁後沒看到「繁忙時段營業」的開始按鈕", img)
        self.log("按「開始製作」")
        self.game.click(sc.start, "start")
        img, sc, ok = self.wait(lambda s: s.timer is not None or s.kind in ("step1", "step2", "gauge", "refill"),
                                self.cfg["timeout"]["start_game"])
        if sc.kind == "refill":
            return self.stop_with(REFILL_MSG, img, "refill")
        return True if ok else self.stop_with("按了開始製作但沒有進到小遊戲", img)

    def play(self):
        """做到時間結束。回傳結算畫面的種類、"lobby"（直接回大廳），或 False（停止）。"""
        self.meter.begin(self.game)
        try:
            return self._play()
        finally:
            self.meter.finish()

    def _play(self):
        self.target, lost, seen = None, None, set()
        self.sent, self.cup_t0 = False, None
        while True:
            img, sc = self.look()
            if sc.kind == "step1" and self.sent:
                self.count_cup()
            if sc.kind in ("step1", "step2", "gauge"):
                lost = None
                try:
                    if sc.kind == "gauge":
                        t0 = time.monotonic()
                        self.do_gauge(img, sc)
                        self.meter.gauge(t0, time.monotonic())
                    else:
                        self.do_page(img, sc)
                except NotReady as e:
                    self.log(str(e))
                continue
            if sc.kind in ("lobby", "lobby_other"):
                return "lobby"
            if sc.kind in SETTLE:
                return sc.kind
            if sc.kind == "refill":
                return self.stop_with(REFILL_MSG, img, "refill")
            # 「時間到」動畫、轉場或 Step3：先等，太久才停下來，不亂按
            now = time.monotonic()
            lost = lost or now
            key = (sc.kind, sc.label, int((now - lost) // 2))
            if now - lost > 0.6 and key not in seen:
                seen.add(key)
                self.log.event("unknown_" + (sc.label or sc.kind), img, timer=sc.timer)
            if now - lost > self.cfg["timeout"]["unknown_screen"]:
                return self.stop_with("停在還不認得的畫面（可能是 Step3），已存截圖", img)
            self.rest(sc, 0.1)

    def count_cup(self):
        """Step2 送出後又看到 Step1（換下一位客人）才算做完一杯；做到一半時間到的那杯，遊戲也不算。"""
        self.sent = False
        self.served += 1
        self.emit("served", self.served)
        if self.cup_t0:                                       # 之後調整速度時的依據
            self.log(f"第 {self.served} 杯，用了 {time.monotonic() - self.cup_t0:.1f} 秒")
        self.cup_t0 = None

    # ---- 排隊的下一位 ----
    def start_prefetch(self, img):
        """做這一杯的 Step2 時，在背景讀排第二位的訂單並記住（只記完全認得的，不問 DeepSeek）。"""
        if getattr(self, "_ahead_job", None) is not None:
            return
        box = {}

        def job():
            try:
                found = self.eyes.orders(img, 2)
                if len(found) >= 2 and found[1].certain and found[1].items:
                    o = found[1]
                    x0 = o.slots[0].rect[0]                    # 卡片範圍由找到的格子決定
                    x1 = o.slots[-1].rect[0] + o.slots[-1].rect[2]
                    box["order"], box["patch"], box["x0"] = o, img[o.y - 45:o.y + 46, x0:x1].copy(), x0
            except Exception:
                pass
        th = threading.Thread(target=job, daemon=True)
        th.start()
        self._ahead_job = (th, box)

    def take_prefetch(self, img):
        """回到 Step1 時：記住的那張卡如果已經在最上面（畫面比對一致），直接用它；不一致就丟掉、照常讀。"""
        job, self._ahead_job = getattr(self, "_ahead_job", None), None
        if job is None or job[0].is_alive() or "order" not in job[1]:
            return None
        o, patch, x0 = job[1]["order"], job[1]["patch"], job[1]["x0"]
        h, w = patch.shape[:2]
        y0 = 190                                   # 最上面那張卡的範圍（第二張卡的圖示從 y≈375 開始）
        area = img[y0:360, max(0, x0 - 20):x0 + w + 20]
        if area.shape[0] < h or area.shape[1] < w:
            return None
        score = float(cv2.minMaxLoc(cv2.matchTemplate(area, patch, cv2.TM_CCOEFF_NORMED))[1])
        if score < 0.9:
            return None
        self.log("排隊的下一位已經預讀好，直接接著做")
        return vision.Order(y0 + cv2.minMaxLoc(cv2.matchTemplate(area, patch, cv2.TM_CCOEFF_NORMED))[3][1] + h // 2, o.slots)

    def do_page(self, img, sc):
        """Step1／Step2：照訂單勾選，確認勾對了才按空白鍵。"""
        step = sc.kind
        if getattr(self, "page_step", None) != step:
            self.page_step, self.page_t0 = step, None
        self.cup_t0 = self.cup_t0 or time.monotonic()
        if step == "step2" and self.target is not None:
            self.start_prefetch(img)
        if step == "step1" or self.target is None:
            ahead = self.take_prefetch(img) if step == "step1" else None
            if ahead:                                  # 排隊的下一位已經讀好，而且現在就在最上面
                o = again = ahead
            else:
                late = self.unsure_t0 is not None and time.monotonic() - self.unsure_t0 > REREAD
                t0 = time.monotonic()
                o = self.read_order(img, ask=late)
                self.meter.read(t0, time.monotonic(), "沒看到訂單" if not o else "圖示不確定" if not o.certain and not late else None)
            if not o:
                self.unsure_t0 = None
                return
            if not o.certain and not late:             # 多半是背景干擾讓格子對歪：背景會變，先重看，不急著問
                self.unsure_t0 = self.unsure_t0 or time.monotonic()
                self.game.sleep(0.08)
                return
        if (step == "step1" or self.target is None) and not ahead:
            self.game.sleep(0.08)                      # 卡片會滑動進場：隔一下再看，訂單那一列沒動才採用
            img2, sc = self.look()
            if sc.kind != step:
                return
            x0 = min(s.rect[0] for s in o.slots)
            y0, y1 = min(s.rect[1] for s in o.slots), max(s.rect[1] + s.rect[3] for s in o.slots)
            x1 = max(s.rect[0] + s.rect[2] for s in o.slots)
            moved = cv2.absdiff(img[y0:y1, x0:x1], img2[y0:y1, x0:x1]).mean() > 6
            img = img2
            again = self.read_order(img, ask=late) if moved else o     # 沒動就不用再比對一次（省約 0.16 秒）
            if not again or o.items != again.items:
                self.meter.read(t0, time.monotonic(), "訂單還在移動")
                return
        if step == "step1" or self.target is None:
            if not again.certain:
                self.log(f"訂單有認不出的圖示，先做認得的：{again.text()}")
            if not again.items:
                return
            self.unsure_t0 = None
            if step == "step1":
                self.meter.ready()
            if self.target != again.items:
                self.target = again.items
                self.emit("order", [s.item for s in again.slots])
                self.log(f"訂單：{again.text()}")
                self.log.event("order", img, items=again.items,
                               slots=[(s.item, s.score, s.margin) for s in again.slots])
        wanted = [k for k in self.target if k in PAGE[step]]
        if not wanted and step == "step1":
            self.target = None                     # Step1 一定要先選：訂單可能沒讀好，重讀
            return
        if not wanted:
            # Step2 沒有顧客要的東西：什麼都不點，直接按空白鍵
            self.log(f"{STEP_NAME[step]} 沒有要選的，直接按空白鍵")
            self.log.event(step, img, wanted=[], selected=[k for k, i in sc.panel.items() if i.selected], missing=[])
            self.page_t0 = None
            self.game.space()
            self.meter.press()
            self.sent = True
            ok = self.wait(lambda s: s.kind != step, self.cfg["timeout"]["step_change"], 0.05)[2]
            self.meter.sent(step, ok)
            if not ok:
                self.log("按了空白鍵但沒有換頁，重新檢查")
            return
        self.page_t0 = self.page_t0 or time.monotonic()
        # 卡太久就按空白鍵往下走；只用在 Step2，Step1 是第一頁，一定要選好才走
        stuck = step != "step1" and time.monotonic() - self.page_t0 > self.cfg["timeout"]["page_stuck"]
        for attempt in range(3):
            todo = plan_clicks(wanted, sc.panel)
            if not todo:
                break
            for k in todo:
                self.log(f"{'取消' if sc.panel[k].selected else '選'} {NAMES[k]}")
                self.game.click(sc.panel[k].rect, "panel")
            img, sc, ok = self.wait(lambda s: s.kind != step or not plan_clicks(wanted, s.panel), 0.6, 0.05)
            if sc.kind != step:
                return
        missing = [NAMES[k] for k in wanted if k not in sc.panel or not sc.panel[k].selected]
        self.log.event(step, img, wanted=wanted, selected=[k for k, i in sc.panel.items() if i.selected], missing=missing)
        if missing and sc.next_lit:
            # 不用重做（↻）：會跳確認視窗，太慢。直接做完這杯比較快
            self.log(f"試了 3 次還是沒勾到：{'、'.join(missing)}，照樣做下去")
        elif missing and not stuck:
            self.log(f"沒有勾選成功：{'、'.join(missing)}，重新看畫面")
            return
        if not sc.next_lit and not stuck:
            self.log("「下一步」還沒亮，重新看畫面")
            self.game.sleep(0.2)
            return
        if stuck:
            self.log(f"這一頁卡超過 {self.cfg['timeout']['page_stuck']:g} 秒，直接按空白鍵往下走")
        self.page_t0 = None
        self.game.space()
        self.meter.press()
        self.sent = step == "step2"
        _, now, ok = self.wait(lambda s: s.kind != step, self.cfg["timeout"]["step_change"], 0.05)
        self.meter.sent(step, ok)
        if not ok:
            self.log("按了空白鍵但沒有換頁，重新檢查")

    def do_gauge(self, img, sc):
        """打發：每秒看很多次箭頭，預測它會落在黃色區內才按。量條消失就結束。"""
        self.log("開始打發")
        self.log.event("gauge", img, label=sc.label, zone=sc.gauge.inner, arrow=sc.gauge.arrow)
        cfg, g = self.cfg["gauge"], sc.gauge
        hint, roi = (g.x0, g.x1), (g.x0 - 60, 230, g.x1 + 12, 840)
        track, next_ok, presses, gone, rows = Tracker(), 0.0, 0, None, []
        t0 = time.perf_counter()
        while True:
            if self.game.stop.is_set():
                raise Stopped
            if not self.game.ready():
                break
            t = time.perf_counter()
            g = self.eyes.gauge_in(self.game.grab(roi), roi[0], roi[1], hint)
            if g is None:
                gone = gone or t
                if t - gone > 0.35:
                    break
                self.game.sleep(0.01)
                continue
            gone = None
            y = None
            if g.arrow is not None:
                track.add(t, g.arrow)
                y = track.predict(time.perf_counter() - t + cfg["latency_ms"] / 1000)
            lo, hi = g.inner if cfg["aim"] == "inner" else g.outer
            m = min(cfg["margin_px"], (hi - lo) / 4)
            press = y is not None and t >= next_ok and lo + m <= y <= hi - m
            if press:
                self.game.space(wait=False)
                presses += 1
                next_ok = time.perf_counter() + random.uniform(*cfg["cooldown"])
            rows.append((round(t - t0, 4), g.arrow, y and round(y, 1), *g.inner, *g.outer, int(press)))
            self.game.sleep(0.003)
        with open(self.log.dir / f"gauge_{self.log.n:04d}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["t", "arrow", "predicted", "inner_top", "inner_bottom", "outer_top", "outer_bottom", "press"])
            w.writerows(rows)
        secs = max(0.001, time.perf_counter() - t0)
        self.log(f"打發結束：按了 {presses} 次，{secs:.1f} 秒，每秒看 {len(rows) / secs:.0f} 張")
