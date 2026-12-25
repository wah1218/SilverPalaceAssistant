"""從領完獎的畫面按「退出」，一路回到大世界（左上角有小地圖）。每半秒存一張圖。
  sc_exit.py [最多等幾秒=60]
"""
import random
import sys
import time

sys.dont_write_bytecode = True
import cv2

import sc_eyes
import game as cgame
from sc_game import ScarletGame


class ExitStop(Exception):
    pass


BACK = ("page_rivals", "page_stages")       # 這兩頁按 Esc 退回上一頁
NAMES = {"done": "領完獎", "world": "大世界", "page_rivals": "選對手頁", "page_stages": "選難度頁"}


def leave(g, eyes, say, shot, wait=60, to="world"):
    """領完獎 ->「退出」-> 選對手頁 -> Esc -> 大世界。連續兩次認出同一頁才動作，
    同一頁最多做兩次；不認得的畫面只等，不按。看到小地圖才算完成；to="page_rivals" 就停在選對手頁。"""
    did, last, quiet = {}, None, 0
    for i in range(int(wait * 2)):
        img = g.grab()
        shot(f"exit{i:03d}", img)
        if eyes.danger(img):
            raise ExitStop("跳出確認視窗，停下來看")
        now = "world" if eyes.home(img) else eyes.page(img) or eyes.phase(img)
        if now == "world" and not eyes.home(img):            # 還沒看到小地圖
            now = None
        if now != last:
            say(f"畫面：{NAMES.get(now, now or '過場或不認得')}")
            last = now
        elif now in ("world", to):
            return
        elif now == "done" or now in BACK:
            if quiet <= 0:
                if did.get(now, 0) >= 2:
                    raise ExitStop(f"{NAMES[now]}按了兩次都沒有反應")
                did[now] = did.get(now, 0) + 1
                g.sleep(random.uniform(0.4, 1.1))
                if now == "done":
                    rect = eyes.button(g.grab(), "rw_exit")
                    if not rect:
                        raise ExitStop("找不到「退出」")
                    say("按「退出」")
                    g.tap(rect)
                else:
                    say("按 Esc")
                    g.press_esc()
                quiet = 12                                    # 按完最多等 6 秒看有沒有換頁
        elif now is not None:
            raise ExitStop(f"這裡是 {now}，不是可以退出的畫面")
        quiet -= 1
        g.sleep(0.5)
    raise ExitStop("等不到小地圖")


def main(args):
    cgame.enable_dpi_awareness()
    eyes = sc_eyes.ScarletEyes()
    g = ScarletGame(eyes)
    g.locate()
    folder = sc_eyes.HERE / "logs" / f"exit_{time.strftime('%Y%m%d_%H%M%S')}"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        g.order("focus")
        g.sleep(0.8)
        leave(g, eyes, lambda m: print(time.strftime("%H:%M:%S"), m, flush=True),
              lambda n, img: sc_eyes.save_pic(folder / f"{n}.jpg", img), int(args[0]) if args else 60)
        print("結果：回到初始介面")
    except Exception as e:
        print(f"停下：{type(e).__name__}：{e}")
    if g.ready():
        sc_eyes.save_pic(sc_eyes.HERE / "shots" / "now.png", g.grab())


if __name__ == "__main__":
    main(sys.argv[1:])