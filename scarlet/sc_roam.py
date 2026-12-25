"""紅藤漫遊：選對手頁左下有紅點時進去，領掉已經可以領的等級獎勵（免費，點一個就會全部一起領），再回選對手頁。
  sc_roam.py            從選對手頁開始
"""
import sys
import time

sys.dont_write_bytecode = True
import cv2
import numpy as np

import sc_eyes
import game as cgame
from sc_game import ScarletGame

DOT = (250, 842, 271, 863)                                         # 紅點
CELLS = [(1410, y, 96, 70) for y in (254, 382, 510, 638, 768)] + [(x, y, 92, 70) for y in (254, 382, 510, 638, 768) for x in (1356, 1468)]
BRIGHT = 205                                                       # 可以領的格子是亮的；已領、上鎖的都不到 185（實測）


class RoamStop(Exception):
    pass


def dot(img):
    c = img[DOT[1]:DOT[3], DOT[0]:DOT[2]].astype(int)
    return float(((c[..., 2] > 200) & (c[..., 1] < 110)).mean()) > 0.12


def ready_cell(img):
    """最亮而且可以領的那一格，沒有就 None。"""
    v = img.max(axis=2)
    best = max(CELLS, key=lambda c: np.percentile(v[c[1]:c[1] + c[3], c[0]:c[0] + c[2]], 95))
    x, y, w, h = best
    return best if np.percentile(v[y:y + h, x:x + w], 95) >= BRIGHT else None


def wait(g, test, seconds, what):
    """連續兩次成立才算。"""
    end, n = time.monotonic() + seconds, 0
    while time.monotonic() < end:
        n = n + 1 if test(g.grab()) else 0
        if n == 2:
            return
        g.sleep(0.4)
    raise RoamStop(f"等不到{what}")


def claim(g, eyes, say, shot):
    """回傳有沒有領。任何一步和預期不同就停下。"""
    img = g.grab()
    if eyes.page(img) != "page_rivals":
        raise RoamStop("不在選對手頁")
    if not dot(img):
        return False
    rect = eyes.button(img, "rv_roam")
    if not rect:
        raise RoamStop("找不到「紅藤漫遊」")
    say("紅藤漫遊有獎勵可以領")
    g.tap(rect)
    wait(g, lambda im: eyes.find(im, "page_roam", 0.85), 10, "漫遊頁")
    g.sleep(1.0)
    img, got = g.grab(), False
    shot("roam", img)
    if cell := ready_cell(img):
        x, y, w, h = cell
        g.tap((x + 20, y + 15, w - 40, h - 30))
        wait(g, lambda im: eyes.danger(im) or eyes.find(im, "rm_got", 0.8), 8, "「已獲得」")
        img = g.grab()
        shot("roam_got", img)
        if eyes.danger(img):
            raise RoamStop("跳出確認視窗，沒有按")
        hit = eyes.find(img, "rm_close", 0.6)
        g.tap(hit.rect if hit else (900, 982, 120, 20))
        wait(g, lambda im: eyes.find(im, "page_roam", 0.85) and not eyes.find(im, "rm_got", 0.8), 8, "關掉「已獲得」")
        got = True
        say("紅藤漫遊的獎勵領完了" if not ready_cell(g.grab()) else "領過一次，還有亮著的，留給下次")
    else:
        say("有紅點，但畫面上沒有亮著的獎勵，不領")
    g.sleep(0.6)
    g.press_esc()
    wait(g, lambda im: eyes.page(im) == "page_rivals", 10, "選對手頁")
    return got


def main():
    cgame.enable_dpi_awareness()
    eyes = sc_eyes.ScarletEyes()
    g = ScarletGame(eyes)
    g.locate()
    folder = sc_eyes.HERE / "logs" / f"roam_{time.strftime('%Y%m%d')}"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        print("有領" if claim(g, eyes, print, lambda n, im: sc_eyes.save_pic(folder / f"{time.strftime('%H%M%S')}_{n}.png", im)) else "沒有可以領的")
    except Exception as e:
        print(f"停下：{type(e).__name__}：{e}")


if __name__ == "__main__":
    main()