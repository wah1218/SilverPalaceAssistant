"""一鍵連續打：進場 -> 打牌 -> 領獎 ->（漫遊）-> 下一局 …… -> 停止條件到了退回大世界。
  sc_loop.py [games=3] [floor=20] [stop_low=false] ...      沒寫的照 config.yaml
從任何認得的畫面都能開始；停在牌局中途時會接著打完那一局。F12 隨時停止。"""
import ctypes
import json
import os
import sys
import time
import traceback

sys.dont_write_bytecode = True
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")        # 要在載入 numpy 之前。開滿執行緒會和遊戲搶 CPU，商店決定會慢好幾十倍；只影響這個程序
import cv2
import yaml

import sc_eyes  # 先設好 import 路徑
import game as cgame
import sc_brain
import sc_exit
import sc_learn
import sc_play
import sc_reward
import sc_rivals
import sc_roam
import sc_stage
import sc_tuning
from daily_vision import ClickRefused
from game import GameError, Stopped
from sc_eyes import HERE
from sc_game import ScarletGame
from sc_hand import RUN, VERSION, write
from sc_nav import RIVALS, ROMAN, AllDone, Locked, Nav, finished
from sc_ocr import Ocr, OcrError, fraction
from vision import Vision

DEFAULTS = {"games": 1, "floor": 20, "stop_low": True, "claim": True, "shares": 0, "roam": True, "lose_stop": 3, "difficulty": 0, "rival": "紅薔薇", "mark_seals": False, "net": True, "endless": False,
            "plan": "", "fresh": False}      # plan：照順序打「對手:難度:局數,……」；fresh：還沒打過的先打。都沒設就只看 rival、difficulty
PLAYING = ("table", "shop", "win", "round", "choice", "final", "continue")
IDLE = ((1640, 44, 1722, 80), (1600, 44, 1722, 80))       # 選對手頁右上的空閒行程
STEPS = 400                                               # 一局最多幾步，防止原地打轉


class Finish(Exception):
    """照設定正常停止。"""


class LoopStop(Exception):
    """不確定，停下給人看。"""


def targets(plan):
    """「阿芙:2:3,:0:1」-> [(對手, 難度, 局數)]。對手空白、難度 0 是照遊戲。"""
    out = []
    for part in filter(None, plan.split(",")):
        try:
            who, tier, games = part.split(":")
            tier, games = int(tier), int(games)
        except ValueError:
            raise ValueError(f"清單看不懂：{part}") from None
        if who and who not in RIVALS or not 0 <= tier <= len(sc_rivals.get(who or RIVALS[0])["tiers"]) or not 1 <= games <= 99:
            raise ValueError(f"清單裡有不能打的：{part}")
        out.append((who, tier, games))
    return out


def settings(args=(), path=HERE / "config.yaml"):
    """設定檔加上命令列的 名稱=值；不認得的名稱、型別或範圍不對就拒絕。"""
    cfg = {**DEFAULTS, **((yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {})}
    for a in args:
        k, _, v = a.partition("=")
        cfg[k] = yaml.safe_load(v) if v else None
    for k, v in cfg.items():
        if k not in DEFAULTS:
            raise ValueError(f"沒有這個設定：{k}")
        if type(v) is not type(DEFAULTS[k]) or type(v) is int and v < 0:
            raise ValueError(f"{k} 的值不對：{v}")
    if not cfg["games"] and not (cfg["claim"] and cfg["stop_low"]):
        raise ValueError("沒有停止條件：不自動領獎，或不看空閒行程下限時，一定要設局數")
    if cfg["rival"] and cfg["rival"] not in RIVALS:
        raise ValueError(f"rival 只能是空白或 {'、'.join(RIVALS)}")
    if cfg["difficulty"] > len(sc_rivals.get(cfg["rival"] or RIVALS[0])["tiers"]):
        raise ValueError("difficulty 超過這位對手的難度數（紅薔薇 1～8，其他 1～3，0 是照遊戲停的那一關）")
    targets(cfg["plan"])
    if cfg["plan"] and cfg["fresh"]:
        raise ValueError("plan 和 fresh 只能選一個")
    if cfg["lose_stop"] < 1:
        raise ValueError("lose_stop 至少 1")
    return cfg


def idle_now(img, ocr):
    """這一張圖的空閒行程，看不清楚回 None。
    先數斜線左邊有幾位數，位數不對的不採用：三位數比較寬，固定範圍會切掉最前面，132 讀成 32。"""
    box = Vision.find_stamina(img)
    count = Vision.stamina_digits(img[box[1]:box[3], box[0]:box[2]]) if box else None
    boxes, same = [*IDLE, *([box] if box else [])], None
    for zoom in (3.0, 4.0, 2.0):
        got = [f[0] if f and f[1] == 300 else None for f in (fraction(t) for t in ocr.rows(img, boxes, zoom))]
        ok = {n for n in got if n is not None and (count is None or len(str(n)) == count)}
        if len(ok) == 1:
            return ok.pop()
        if same is None and got[0] is not None and got[0] == got[1]:
            same = got[0]                                     # 寬窄兩個範圍讀到一樣：沒有被切到
    return same


def read_idle(g, ocr, tries=8):
    """選對手頁的空閒行程，連續兩次一樣才採用。"""
    last = None
    for _ in range(tries):
        now = idle_now(g.grab(), ocr)
        if now is not None and now == last:
            return now
        last = now
        g.sleep(0.4)
    return None


class Loop:
    """parts：game, eyes, ocr, player, reward, nav, say, shot"""

    def __init__(self, cfg, parts):
        self.cfg, self.p = cfg, parts
        self.done, self.streak, self.results = 0, 0, []
        self.poor = False                                     # 贏了但空閒行程不夠領
        parts.nav.on_rivals = self.before_game
        self.list = targets(cfg.get("plan", ""))
        self.at, self.count, self.new = 0, 0, 0               # 打到清單第幾項、這一項打了幾局、這一輪打了幾局
        self.skipped = []                                     # 打不了而跳過的原因
        if cfg.get("fresh"):
            parts.nav.fresh = True

    def aim(self):
        """下一局要打誰。清單打完就結束；沒設局數（打到領不了獎為止）就從頭再來。"""
        if not self.list:
            return
        while self.at < len(self.list) and self.count >= self.list[self.at][2]:
            self.at, self.count = self.at + 1, 0
        if self.at >= len(self.list):
            if self.cfg["games"] or not self.new:             # 一整輪都打不了，再來一輪也一樣
                raise Finish(f"清單打完了，共 {self.done} 局" if self.done else "清單裡的都打不了")
            self.at, self.new = 0, 0
        who, tier, games = self.list[self.at]
        self.p.nav.aim(who, tier)
        self.p.say(f"清單 {self.at + 1}/{len(self.list)}：{who or '照遊戲'}{f' 難度 {ROMAN[tier]}' if tier else ''}，第 {self.count + 1}/{games} 局")

    def tally(self, resumed):
        """打完一局，記到清單上。啟動時就在打的那一局，和清單現在這一項對得上才算。"""
        if not self.list or self.at >= len(self.list):
            return
        who, tier, _ = self.list[self.at]
        stage = self.p.player.stage
        if not resumed or who in ("", stage.get("rival")) and tier in (0, stage.get("tier")):
            self.count, self.new = self.count + 1, self.new + 1

    def pass_over(self, why):
        """這一項打不了：說原因，換下一項。"""
        why = str(why)
        self.p.say(f"跳過：{why}")
        if self.cfg.get("fresh"):                             # 記在 nav.closed，會自己找下一位
            return
        if why not in self.skipped:
            self.skipped.append(why)
        if not self.list:                                     # 只選了一個，沒有下一項可以換
            raise Finish(why)
        self.at, self.count = self.at + 1, 0

    def before_game(self):
        """在選對手頁、按挑戰之前：領漫遊，再看空閒行程夠不夠。"""
        p = self.p
        if self.cfg["roam"]:
            sc_roam.claim(p.game, p.eyes, p.say, p.shot)
        if self.cfg["claim"]:
            idle = read_idle(p.game, p.ocr)
            if idle is None:
                raise LoopStop("選對手頁的空閒行程讀不清楚")
            p.reward.book.check(idle)
            if not self.cfg["stop_low"]:
                return
            p.say(f"空閒行程 {idle}，下限 {self.cfg['floor']}")
            if idle <= self.cfg["floor"]:
                raise Finish(f"空閒行程 {idle}，沒有超過下限 {self.cfg['floor']}")

    def play(self):
        """打完一局，回傳有沒有贏。畫面剛好在變而沒點到時，同一步最多重試兩次。"""
        p, again = self.p, 0
        p.reward.book.close("unsure")                         # 已經在牌局裡，之前沒結案的領獎頁一定離開了
        for _ in range(STEPS * (2 if self.cfg.get("endless") else 1)):      # 盡頭多打好幾輪
            try:
                p.game.front()
                p.player.step()
                again = 0
            except sc_play.GameOver:
                return True
            except sc_play.GameLost:
                return False
            except (ClickRefused, OcrError) as e:
                p.player.save()
                if not p.game.ready():                        # 按之前遊戲被切走：不是這一步的問題，等回來再重看一次
                    continue
                if again == 2 or "被人移動" in str(e):
                    raise
                again += 1
                p.say(f"這一步沒做成（{e}），再試一次")
                p.game.sleep(1.5)
        raise LoopStop(f"這一局超過 {STEPS} 步還沒打完")

    def skip(self):
        """按「跳過」不領獎，等畫面離開領獎頁。"""
        p = self.p
        rect = p.eyes.button(p.game.grab(), "rw_skip")
        if not rect:
            raise LoopStop("找不到「跳過」")
        p.say("按「跳過」，這一局不領獎")
        p.game.tap(rect)
        for _ in range(16):
            p.game.sleep(0.5)
            img = p.game.grab()
            p.shot("skip", img)
            if p.eyes.danger(img):
                raise LoopStop("按「跳過」後跳出確認視窗，沒有再按")
            if p.eyes.phase(img) != "reward":
                return
        raise LoopStop("按「跳過」後畫面沒有變")

    def quit_won(self):
        """重打已過關的難度贏了：在三個按鈕的結算頁按「跳過並退出」（領完後是「退出」），等畫面離開。"""
        p = self.p
        p.reward.lost = False
        for _ in range(3):
            rect = p.eyes.won_buttons(p.game.grab(), p.ocr).get("退出")
            if rect:
                p.say("結算頁按「退出」")
                p.game.tap(rect)
            for _ in range(8):
                p.game.sleep(0.5)
                img = p.game.grab()
                p.shot("quit", img)
                if p.eyes.danger(img):
                    raise LoopStop("按「退出」後跳出確認視窗，沒有再按")
                if p.eyes.phase(img) == "done" or p.eyes.page(img) in ("page_rivals", "page_stages", "world"):
                    return
        raise LoopStop("按「退出」後畫面沒有變")

    def lost_first(self):
        """紅藤盡頭結束後是哪一種結算頁：像輸局的回 True，像贏局的回 False。這裡還沒在實機看過，都不像就停。"""
        p = self.p
        for _ in range(20):
            img = p.game.grab()
            p.shot("endless_end", img)
            if p.eyes.phase(img) in ("reward", "done") or p.eyes.won_buttons(img, p.ocr) or p.eyes.find(img, "tb_final", 0.8):
                return False
            if p.eyes.lost_page(img, p.ocr):
                return True
            p.game.sleep(0.8)
        raise LoopStop("紅藤盡頭結束後的畫面沒看過，已存圖，停下由你操作")

    def settle(self, won):
        """贏了領獎或跳過；回傳領了幾份。結束時在領完獎或之後的畫面。"""
        p = self.p
        if won and getattr(getattr(p, "player", None), "tail", 0) and self.lost_first():
            won = False                                       # 盡頭是輸掉才結束的：結算照輸局的版面走，這一局仍算贏
        if won:
            p.reward.open()
            if self.cfg["claim"]:
                n = p.reward.claim(self.cfg["shares"], self.cfg["floor"])
                if n and not getattr(p.reward, "lost", False):
                    return n
                if n:
                    self.quit_won()
                    return n
                self.poor = True
                p.say("空閒行程不夠領，跳過這一局的獎勵")
            self.quit_won() if getattr(p.reward, "lost", False) else self.skip()
            return 0
        got = None
        for _ in range(12):                                   # 輸局有兩頁：「競祕失敗」點空白處繼續；結算頁照贏局的規則領獎，再按「退出」
            img = p.game.grab()
            now = p.eyes.phase(img)
            p.shot("lost", img)
            if now in ("final", "choice", "win"):
                raise LoopStop("以為輸了，畫面卻像是贏了，停下給人看")
            if now == "reward":
                self.skip()
                return 0
            if now == "done" or p.eyes.page(img) in ("page_rivals", "page_stages", "world"):
                return got or 0
            if rect := p.eyes.lost_exit(img, p.ocr):
                if got is None:
                    got = p.reward.claim_lost(self.cfg["shares"], self.cfg["floor"]) if self.cfg["claim"] else 0
                    if got:
                        p.game.sleep(1.0)
                        continue
                p.say("輸局結算頁，按「退出」")
                p.game.tap(rect)
                p.game.sleep(1.5)
                continue
            hit = p.eyes.find(img, "tb_continue", 0.75) or p.eyes.find(img, "tb_goon", 0.75)
            if hit and not p.eyes.danger(img):
                p.game.tap(hit.rect)
            p.game.sleep(1.5)
        raise LoopStop("輸了之後的畫面沒看過，已存圖")

    def one(self, resume):
        """一局。resume：畫面已經在牌局裡或結束頁，不用進場。"""
        p, start = self.p, time.time()
        if resume == "done":                                  # 上一局已經領完，只要退出，不算一局
            p.reward.book.close("claimed")
            return
        if resume == "reward":
            won = p.player.won
            if not won:
                raise LoopStop("停在領獎頁，但紀錄裡沒有贏的證據")
        elif resume == "lost":                                # 上一次停在輸局的畫面，只要離開
            won = bool(getattr(p.player, "tail", 0))         # 進過盡頭就是正規已經贏了
        else:
            if resume is None:
                p.nav.enter()
                p.player.new_game()
            won = self.play()
        title = p.player.stage.get("title", "")
        shares = self.settle(won)
        p.player.won, p.player.tail = False, 0                # 這次的證據用過了，不留給下一局
        p.player.save()
        self.done += 1
        self.tally(resume is not None)
        if won and self.cfg.get("fresh"):                     # 贏了可能解鎖別人，之前打不開的再看一次
            p.nav.closed = {n: w for n, w in p.nav.closed.items() if not w}
        self.streak = 0 if won else self.streak + 1
        self.results.append({"title": title, "won": won, "shares": shares, "minutes": round((time.time() - start) / 60, 1)})
        try:
            if sc_tuning.check(sc_learn.games(), p.say):
                sc_brain.reload()
        except Exception as e:                                # 只影響打法微調，不影響連續打
            p.say(f"核對打法設定失敗（{type(e).__name__}），略過")
        p.say(f"第 {self.done} 局：{title or '難度不明'}　{'贏' if won else '輸'}，領 {shares} 份，{self.results[-1]['minutes']} 分鐘")

    def where(self, seconds=20):
        """一開始在哪個畫面，連續兩次一樣才算。計分和換頁的動畫要等它過去；一直認不得就停，不亂按。"""
        p, last = self.p, None
        for _ in range(int(seconds / 0.4)):
            img = p.game.grab()
            now = p.eyes.phase(img) or p.eyes.page(img) or ("lost" if p.eyes.lost_page(img, p.ocr) else None)
            if now and now == last:
                return now
            last = now
            p.game.sleep(0.4)
        raise LoopStop("認不得目前的畫面，請先回到大世界、選對手頁或牌局再啟動")

    def run(self):
        """回傳停止的原因。"""
        p = self.p
        now = self.where()
        resume = now if now in (*PLAYING, "reward", "done", "lost") else None
        try:
            while True:
                try:
                    if resume is None:
                        self.aim()
                    self.one(resume)
                except Locked as e:
                    self.pass_over(e)
                    continue
                except AllDone:
                    self.skipped = [w for w in p.nav.closed.values() if w]
                    if len(self.skipped) == len(RIVALS) and not self.done:
                        raise LoopStop("每一位對手的進度都讀不到，沒有打") from None
                    raise Finish(("能打的都打過了" if self.skipped else "每一關都打過了") + (f"，這次打了 {self.done} 局" if self.done else "")) from None
                resume = None
                sc_exit.leave(p.game, p.eyes, p.say, lambda n, i: p.shot(n, i), to="page_rivals")
                if self.poor and self.cfg["stop_low"]:
                    raise Finish("空閒行程不夠領獎了")
                if self.streak >= self.cfg["lose_stop"]:
                    raise Finish(f"連續輸 {self.streak} 局")
                if self.list:
                    continue                                  # 照清單上的局數，由 aim 決定打完了沒
                if self.cfg["games"] and self.done >= self.cfg["games"]:
                    if self.cfg["roam"] and p.eyes.page(p.game.grab()) == "page_rivals":
                        sc_roam.claim(p.game, p.eyes, p.say, p.shot)
                    raise Finish(f"打完 {self.done} 局")
        except Finish as e:
            if self.list and self.done and self.cfg["roam"] and p.eyes.page(p.game.grab()) == "page_rivals":
                sc_roam.claim(p.game, p.eyes, p.say, p.shot)
            sc_exit.leave(p.game, p.eyes, p.say, lambda n, i: p.shot(n, i))
            rest = [w for w in self.skipped if w != str(e)]
            return str(e) + (f"。跳過：{'；'.join(rest)}" if rest else "")


def start_hand(say):
    """需要時啟動「手」。回傳是不是這次啟動的。"""
    def state():
        """new 是新版的手還在，old 是舊版的還在，空的是沒有。"""
        try:
            d = json.loads((RUN / "hand.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        return "" if time.time() - d["alive"] > 15 else "new" if d.get("version") == VERSION else "old"
    if state() == "new":
        return False
    if state() == "old":                                      # 兩隻手會互搶指令，先請舊的結束
        say("請舊版的手先結束")
        quit_hand()
        end = time.monotonic() + 25
        while state():
            if time.monotonic() > end:
                raise LoopStop("舊版的手沒有結束，請按 F12 再啟動一次")
            time.sleep(0.3)
    say("要啟動操作滑鼠鍵盤的部分（sc_hand.py）。Windows 會跳出權限視窗，請按「是」；遊戲用系統管理員執行，沒有權限就點不到。")
    code = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, "sc_hand.py", str(HERE), 0)
    if code <= 32:
        raise LoopStop("沒有拿到權限，沒有啟動")
    end = time.monotonic() + 40
    while time.monotonic() < end:
        if state() == "new":
            return True
        time.sleep(0.5)
    quit_hand()
    raise LoopStop("「手」沒有啟動成功")


def quit_hand():
    """請手結束，不等回覆。"""
    write(RUN / f"cmd_{time.time_ns()}_quit.json", {"do": "quit"})


class Parts:
    def __init__(self, cfg, folder):
        self.folder, self.eyes = folder, sc_eyes.ScarletEyes()
        self.game = ScarletGame(self.eyes)
        self.game.locate()
        self.ocr = Ocr()
        self.player = sc_play.Player(self.game, self.eyes, self.ocr, folder)
        self.player.mark_seals, self.player.net, self.player.endless = cfg["mark_seals"], cfg["net"], cfg["endless"]
        self.say = self.player.say
        self.reward = sc_reward.Reward(self.game, self.eyes, self.ocr, self.say, self.shot)
        self.nav = Nav(self.game, self.eyes, self.say, rival=cfg["rival"], difficulty=cfg["difficulty"] or None,
                       on_stage=lambda im: sc_stage.save(self.ocr, im, folder, self.nav.rival, self.eyes.level(im)))

        self.nav.progress = lambda im: finished(self.ocr, im)

    def shot(self, name, img):
        sc_eyes.save_pic(self.folder / f"{time.strftime('%H%M%S')}_{time.time_ns() // 10**6 % 1000:03d}_{name}.jpg", img)


def main(args):
    try:
        cfg = settings(args)
    except ValueError as e:
        return print(f"設定有問題：{e}")
    cgame.enable_dpi_awareness()
    folder = HERE / "logs" / time.strftime("loop_%Y%m%d_%H%M%S")
    parts = loop = None
    mine, why = False, ""
    try:
        mine = start_hand(print)
        folder.mkdir(parents=True, exist_ok=True)
        parts = Parts(cfg, folder)
        parts.game.order("focus")
        parts.game.sleep(0.8)
        loop = Loop(cfg, parts)
        why = "正常停止：" + loop.run()
    except Exception as e:                                    # 任何意外都停下、存圖，不再動滑鼠
        if not isinstance(e, (LoopStop, GameError, Stopped, ClickRefused, OcrError, sc_play.NeedHelp)):
            traceback.print_exc()
        why = f"停下：{type(e).__name__}：{e}"
        if parts:
            parts.game.patient = False
            try:
                parts.player.save()
                parts.player.shot("stop")
            except Exception as e2:
                print("截圖失敗", e2)
    finally:
        if mine:
            quit_hand()
        if parts:
            try:
                parts.ocr.close()
            except Exception as e:
                print("文字辨識沒有正常關閉", e)
    print(why)
    if loop:
        for i, r in enumerate(loop.results, 1):
            print(f"  第 {i} 局 {r['title'] or '難度不明'}　{'贏' if r['won'] else '輸'}　領 {r['shares']} 份　{r['minutes']} 分鐘")
        (folder / "result.json").write_text(json.dumps({"why": why, "settings": cfg, "games": loop.results}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1:])