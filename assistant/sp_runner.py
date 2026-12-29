"""在另一個程序裡執行某個功能，直接呼叫該功能原本的程式。由總介面啟動，不要自己開。

輸入（stdin）：第一行是 JSON 設定；之後收到 stop，或總介面關掉，就停止；收到 skip 就做到能安全離開的地方再結束；
收到 go 就是使用者按了「現在繼續」。設定裡的 hold 是停手幾秒後繼續（0 = 不用），見 sp_touch；
month_card 是要不要自動領月卡，見 sp_card。
輸出（stdout）：一行一個 JSON：{"k": 種類, "d": 內容}。其他文字都走 stderr。
F12 在這裡也會看，就算介面卡住也停得下來。

通知與出錯打包共用的兩種消息（新功能照用就有）：
- need：執行到一半需要使用者做事（例如等一下 Windows 會問「是」），內容是要他做什麼。要在那件事發生之前送。
  提示視窗會蓋住螢幕右下角，所以要先停下來不操作遊戲才能送；使用者處理好、繼續操作之前送 need、內容 None，提示就會收掉。
- end：怎麼結束的，{"how": ok 跑完 / user 使用者自己停 / tell 停住，只要說一聲 / trouble 異常停住，要打包, "why": 原因}。
  功能沒有送的話，main 會依有沒有按停止補上 ok 或 user；丟出例外時由 report 送。
"""
import dataclasses
import json
import os
import re
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import sp_card
import sp_find
import sp_resume
import sp_settings
import sp_touch

VK_F12 = 0x7B
NEED_ADMIN = "沒有系統管理員權限，遊戲收不到輸入。請用 Silver Palace Assistant.exe 開啟"
EXPECTED = ("GameError", "NotReady", "NotForeground", "ValueError", "FileNotFoundError", "FlowStop", "TemplatesMissing",
            "ConfigError", "WindowError", "FindStop", "CardStop", "Touched")
# 這些開頭的原因很清楚、不是程式出錯：只通知，不打包
TELL = ("沒有系統管理員權限", "沒有勾選任何項目", "找不到遊戲視窗", "找到不只一個遊戲視窗", "空閒行程不到", "跳出「空閒行程補充」", "「繁忙時段營業」還沒解鎖", "輔助閃避已經在", "遊戲視窗縮到最小", "遊戲一直不在最前面",
        "還在", "遊戲載入太久", "紅藤秘弈的牌局還沒打完", "咖啡工坊正在", "停在「結束經營」")


def plain(o):
    """把各功能自己的物件轉成 JSON 能寫的東西。"""
    if dataclasses.is_dataclass(o):
        return dataclasses.asdict(o)
    return o.item() if hasattr(o, "item") else str(o)


SKIP = threading.Event()                                # 使用者按了「跳過這項」
GATES = []                                              # 這次執行用的 Gate（使用者動滑鼠時先停手）


def watch_user(req, stop, emit, *classes):
    """使用者動滑鼠就先停手。classes 是操作遊戲的類別。"""
    gate = sp_touch.begin(req.get("hold", 0), emit, stop)
    GATES.append(gate)
    if gate.seconds:
        sp_touch.guard(gate, *classes)
    return gate


def asker(log):
    """找入口認不出畫面時用的 DeepSeek；沒開或沒有金鑰就是 None。"""
    import ask
    import settings
    cfg = settings.load()["deepseek"]
    return ask.Asker(cfg, log)._ask if cfg["enabled"] and settings.read_key() else None


class Lines:
    """一行一行讀 stdin。直接用 os.read，結束時不會卡在 Python 的檔案鎖。"""

    def __init__(self, fd=0):
        self.fd, self.buf = fd, b""

    def next(self):
        while b"\n" not in self.buf:
            try:
                part = os.read(self.fd, 65536)
            except OSError:
                part = b""
            if not part:
                return None
            self.buf += part
        line, self.buf = self.buf.split(b"\n", 1)
        return line.decode("utf-8").strip()


def coffee(req, stop, emit):
    import ask
    import bot
    import game
    import vision
    cfg, log = req["cfg"], bot.RunLog(emit)
    try:
        if not cfg["dry_run"] and not game.is_admin():
            raise game.GameError(NEED_ADMIN)
        g = game.Game(cfg, stop)
        g.focus()
        gate = sp_touch.Gate(0, emit, stop)
        if not cfg["dry_run"]:
            import daily_game
            import nav
            gate = watch_user(req, stop, emit, game.Game, daily_game.DailyGame)
            if gate.seconds:
                sp_touch.shift(gate, bot, nav, sp_find, sp_card)
        b = bot.Bot(cfg, g, vision.Vision(cfg["match"]), ask.Asker(cfg["deepseek"], log), log, emit)
        real = b.stop_with

        def stop_with(msg, *a, **k):                    # 咖啡停住時都會走這裡，順便回報原因，不用改它的程式
            halted(emit, msg)
            return real(msg, *a, **k)
        b.stop_with = stop_with
        enter, settle = b.enter, b.settle

        def next_round():                               # 跳過：還在大廳就直接離開，不再開新的一局
            if SKIP.is_set() and b.wait(lambda s: s.kind != "unknown", cfg["timeout"]["unknown_screen"])[1].kind in ("lobby", "lobby_other"):
                b.close_workshop()
                return False
            return enter()
        b.enter, b.settle = next_round, lambda more: settle(more=more and not SKIP.is_set())
        if cfg["dry_run"]:
            return b.run()
        seek = None
        if cfg["auto_travel"]:
            seek = sp_find.finder(stop, "coffee", sp_resume.coffee_inside(b.eyes, g), asker(log), log, lambda t: emit("status", {"step": t, "timer": None})).run
        sp_resume.coffee(gate, b, emit, seek)
    except Exception as e:
        report(e, log, emit)
    finally:
        log.close()


def daily(req, stop, emit):
    import daily_flow
    import daily_session
    import daily_settings
    import game
    daily_settings.NOTES = req.get("notes", [])
    run_item = daily_flow.Runner.run_item

    def item(self, it):                                 # 跳過：剩下的項目都不做，照常退回大世界
        if SKIP.is_set():
            return daily_flow.Result(it.key, it.title, daily_flow.SKIPPED, "你按了跳過")
        return run_item(self, it)
    daily_flow.Runner.run_item = item
    try:
        if not req["cfg"]["dry_run"] and not game.is_admin():
            raise game.GameError(NEED_ADMIN)
        if not req["cfg"]["dry_run"]:
            import daily_game
            gate = watch_user(req, stop, emit, game.Game, daily_game.DailyGame)
            sp_card.install(daily_flow.Runner, daily_flow.FlowStop)
            if gate.seconds:
                sp_touch.shift(gate, daily_flow, sp_card)
                sp_resume.daily(gate, daily_flow.Runner, daily_game.DailyGame)
        result = daily_session.run_session(req["cfg"], stop, emit)
        if result is not None and result.stopped:
            emit("notice", f"停止：{result.stopped}")
            halted(emit, result.stopped)
    except Exception as e:
        report(e, lambda m: emit("log", m), emit)


class Counter:
    """從輔助閃避說的話算出次數，不用改它的程式。"""

    def __init__(self, emit):
        self.emit, self.n = emit, {"seen_parry": 0, "seen_dodge": 0, "pressed": 0, "again": 0, "player": 0, "missed": 0}

    def __call__(self, msg):
        text = msg.strip()
        key = ("seen_parry" if text.startswith("看到「化解」") else "seen_dodge" if text.startswith("看到「閃避」") else
               "player" if text.startswith("你先按了") or text.startswith("你剛好先按了") else
               "pressed" if re.match(r"按了(右鍵| ?Shift)", text) else "again" if text.startswith("【補按】") else
               "missed" if "還沒按就消失" in text else None)
        if key:
            self.n[key] += 1
            self.emit("counts", dict(self.n))
        elif text.startswith("暫停"):
            self.emit("status", text)
        elif text.startswith("遊戲在最前面"):
            self.emit("status", "看著畫面")


def dodge(req, stop, emit):
    import ctypes
    sys.path.insert(0, str(sp_settings.DODGE))
    import assist
    do_press, k = bool(req["press"]), ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW(None, False, "SilverPalaceDodgeAssist")      # 和 啟動輔助閃避.bat 共用，不會兩邊同時按
    if ctypes.get_last_error() in (183, 5):
        return refuse(emit, "輔助閃避已經在別的視窗開著了，請先關掉那個黑色視窗")
    if do_press and not ctypes.windll.shell32.IsUserAnAdmin():
        return refuse(emit, NEED_ADMIN)
    out = assist.HERE / "logs" / f"{datetime.now():%Y%m%d-%H%M%S}"
    out.mkdir(parents=True)
    count = Counter(emit)
    with open(out / "log.txt", "w", encoding="utf-8") as f:
        def say(msg):
            line = f"{datetime.now():%H:%M:%S.%f}"[:-3] + f" {msg}"
            f.write(line + "\n")
            f.flush()
            emit("log", line)
            count(msg)

        say("會按鍵（右鍵化解、Shift 閃避）" if do_press else "只偵測，不按鍵")
        try:
            screen, detector, keys = assist.Screen(), assist.Detector(), assist.Keys()
            keys.start()

            def watch():
                stop.wait()
                keys._stop_flag.set()               # 和按 F12 走同一條路
            threading.Thread(target=watch, daemon=True).start()
            emit("status", "看著畫面")
            total = assist.run(screen, detector, do_press, say, keys, out)
            say("停止。" + "、".join(f"{name} {n} 次" for name, n in total.items()))
        except Exception as e:
            report(e, say, emit)


class ScarletWords:
    """把紅藤印出來的話轉成介面的消息，不用改它的程式。"""
    GAME = re.compile(r"第 (\d+) 局：(.*?)　(贏|輸)，領 (\d+) 份，([\d.]+) 分鐘$")

    def __init__(self, emit):
        self.emit, self.rest, self.why = emit, "", ""

    def write(self, text):
        *lines, self.rest = (self.rest + text).split("\n")
        for line in filter(None, (x.rstrip() for x in lines)):
            self.emit("log", line)
            if m := self.GAME.search(line):
                self.emit("game", {"title": m[2], "won": m[3] == "贏", "shares": int(m[4]), "minutes": float(m[5])})
            elif line.startswith(("正常停止：", "停下：", "設定有問題：")):
                self.why = line
            elif not line.startswith(" "):
                self.emit("status", re.sub(r"^[\d:. ]+", "", line)[:40])
        return len(text)

    def flush(self):
        pass


FIELDS = {"clues": "線索數", "mine": "我方分數", "target": "對方的目標分數", "round": "回合數", "plays": "剩下的出牌次數", "discards": "剩下的棄牌次數",
          "count": "手牌張數", "deck": "牌堆張數", "owned": "知情者人數"}


def plain_words(why):
    """「讀不到 target「對方:150」」裡的英文代號，換成看得懂的名稱。"""
    return re.sub(r"(?<![A-Za-z])(" + "|".join(FIELDS) + r")(?![A-Za-z])", lambda m: FIELDS[m[1]], why)


def scarlet(req, stop, emit):
    import contextlib
    import ctypes
    if not ctypes.windll.shell32.IsUserAnAdmin():
        return refuse(emit, NEED_ADMIN)
    sys.path.insert(0, str(sp_settings.ROOT / "scarlet"))
    import sc_loop

    def watch():
        stop.wait()
        sc_loop.quit_hand()                             # 請「手」結束，紅藤會自己停下
    threading.Thread(target=watch, daemon=True).start()
    import daily_game
    import game
    import sc_game
    import sc_nav
    import sc_play
    gate = watch_user(req, stop, emit, game.Game, daily_game.DailyGame)
    hold = sc_loop.RUN / "hold"

    def signal(on):                                     # 「手」是另一個程式：用一個檔案叫它馬上放開
        try:
            hold.touch() if on else hold.unlink(missing_ok=True)
        except OSError:
            pass
    signal(False)

    def waited(seconds):                                # 等遊戲回到最前面的時間不算逾時
        gate.paused += seconds
    sc_game.ScarletGame.waited = staticmethod(waited)
    sp_touch.shift(gate, sc_nav, sc_play, sp_find, sp_card)
    if gate.seconds:
        gate.signal = signal
    words = ScarletWords(emit)

    def make_seek(parts):
        leave = sp_resume.coffee_leave(stop, parts.say)
        return sp_find.finder(stop, "scarlet", sp_resume.scarlet_inside(parts.eyes, parts.ocr, leave.ended), asker(parts.say), parts.say, leave=leave).run
    sp_resume.scarlet(gate, sc_loop, SKIP, make_seek)
    with contextlib.redirect_stdout(words):
        sc_loop.main(req["args"])
        print()
    signal(False)
    kind, _, why = words.why.partition("：")
    if kind == "正常停止":
        emit("notice", why)
    elif kind == "設定有問題":
        refuse(emit, words.why)
    else:
        refuse(emit, plain_words(re.sub(r"^[A-Za-z]+：", "", why)) or "紅藤秘弈沒有說明原因就停了")


def home(req, stop, emit):
    import game
    import sp_home
    if not game.is_admin():
        return refuse(emit, NEED_ADMIN)
    try:
        import daily_flow
        import daily_game
        gate = watch_user(req, stop, emit, game.Game, daily_game.DailyGame)
        sp_card.install(daily_flow.Runner, daily_flow.FlowStop)
        if gate.seconds:
            sp_touch.shift(gate, daily_flow, sp_home, sp_card)
        sp_home.run(req, stop, emit, gate)
    except Exception as e:
        report(e, lambda m: emit("log", m), emit)


FEATURES = {"home": (home, sp_settings.DAILY), "scarlet": (scarlet, sp_settings.ROOT / "scarlet"), "coffee": (coffee, sp_settings.COFFEE), "daily": (daily, sp_settings.DAILY), "dodge": (dodge, sp_settings.DODGE)}


def halted(emit, why):
    """停住了：原因很清楚的只通知，其他的還要打包。"""
    emit("end", {"how": "tell" if why.startswith(TELL) else "trouble", "why": why})


def refuse(emit, why):
    emit("notice", why)
    halted(emit, why)


def report(e, say, emit):
    name = type(e).__name__
    if name == "Stopped":
        say("已停止")
        emit("end", {"how": "user", "why": ""})
    elif name in EXPECTED:
        say(f"停止：{e}")
        emit("notice", f"停止：{e}")
        halted(emit, str(e))
    else:
        say("程式發生錯誤：\n" + "".join(traceback.format_exception(e)))
        emit("notice", "程式發生錯誤，內容在下面的紀錄")
        halted(emit, "程式發生錯誤")


def main():
    out = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    os.dup2(2, 1)                                       # 別的程式印的字不能混進 JSON
    sys.stdout = sys.stderr
    lock, stop, lines, ended = threading.Lock(), threading.Event(), Lines(), []

    def emit(kind, data=None):
        if kind == "end":                               # 只算第一次；按了停止之後才停住的，都算使用者自己停的
            if ended:
                return
            ended.append(True)
            if stop.is_set():
                data = {"how": "user", "why": ""}
        text = json.dumps({"k": kind, "d": data}, ensure_ascii=False, default=plain)
        with lock:
            try:
                out.write(text + "\n")
                out.flush()
            except (OSError, ValueError):               # 介面不見了
                stop.set()

    def listen():
        while (line := lines.next()) is not None and line != "stop":
            if line == "skip":
                SKIP.set()
            elif line == "go":
                for gate in GATES:
                    gate.go()
        stop.set()

    def hotkey():
        from game import key_down
        while not stop.is_set():
            if key_down(VK_F12):
                stop.set()
            time.sleep(0.02)

    code = 0
    try:
        name, first = sys.argv[1], lines.next()
        if first is None:
            return 1
        run, folder = FEATURES[name]
        req = json.loads(first)
        sp_card.ON = bool(req.get("month_card", True))
        os.chdir(folder)
        import game
        game.enable_dpi_awareness()
        threading.Thread(target=listen, daemon=True).start()
        threading.Thread(target=hotkey, daemon=True).start()
        run(req, stop, emit)
    except Exception as e:
        report(e, lambda m: emit("log", m), emit)
        code = 1
    emit("end", {"how": "ok", "why": ""})
    emit("done")
    return code


if __name__ == "__main__":
    c = main()
    sys.stderr.flush()
    os._exit(c)                                         # 背景還在等 stdin，不必等它
