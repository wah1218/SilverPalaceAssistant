"""月卡每日領取畫面：進遊戲時跳出來的，點完才會回到大世界。一共兩頁（2026-12-26 實機）：
「剩餘天數／點選領取」→ 點一下 →「剩餘天數／獎勵圖示／點按空白區域關閉」→ 再點一下 → 大世界。

接在共用的「先回到大世界」那一步，每日、咖啡、紅藤、一鍵自動化都用這一份。
- 「剩餘天數」和下面那行字都認到才算，不看數字。平常沒有這個畫面，只多比對一小塊，不會多等。
- 只點下面那行字；點下去之前會再看一次，字還在原位才點。不進商店、不購買。
- 點完確認回到大世界才往下做。跳出「已獲得」就按一次 Esc 關掉；其他認不得的畫面不按，停下來說明。
"""
import random
import time
from pathlib import Path

import cv2
import numpy as np

MARKS = Path(__file__).resolve().parent / "marks"
MAYBE = 0.5                     # 「剩餘天數」有這麼像、卻沒領成：停下來時提醒使用者可能是月卡（其他畫面最高 0.39）
SCORE = 0.75                    # 實際截圖量過：月卡畫面縮到 1280×720 還有 0.92，其他 821 張截圖最高 0.39
# 在哪裡找：離畫面正中央多遠（1080 高的像素）。天數的位數會變，左右要留寬一點
AREA = {"card_days": (-330, -290, 330, -170), "card_claim": (-200, 250, 200, 370), "card_close": (-200, 250, 200, 370)}
PAGES = ("card_claim", "card_close")
ON = True                       # 介面設定的「自動領取月卡」；關掉就完全不看
STEADY = 3                      # 連續幾張都在同一個位置才點（畫面淡入完）
CLICKS = 2                      # 點了沒反應時，同一頁最多一共點幾下
REACT = 6                       # 點完幾秒，畫面還在就算沒反應
BACK = 45                       # 點完最多等幾秒回到大世界
TRIES = 8                       # 滑鼠被移開、字不在原位而沒點下去，最多重來幾次
LOOKS = "畫面看起來是月卡的領取畫面，工具這次沒辦法自己領。請自己點掉它，回到大世界後再按一次開始。"
SEEN, DONE = "看到月卡的領取畫面，點一下領取", "已領取月卡獎勵"


class CardStop(Exception):
    """月卡畫面處理不了，停下來說明。"""


def _hat(img):
    """只留下比周圍亮的細筆畫：後面的場景是亮是暗都不影響。"""
    return cv2.morphologyEx(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.MORPH_TOPHAT, np.ones((11, 11), np.uint8))


_marks = {}


def _look(img, name):
    """(像似度, 位置)。"""
    if name not in _marks:
        _marks[name] = _hat(cv2.imdecode(np.fromfile(str(MARKS / f"{name}.png"), np.uint8), cv2.IMREAD_COLOR))
    t, (h, w), (x0, y0, x1, y1) = _marks[name], img.shape[:2], AREA[name]
    x0, y0, x1, y1 = max(0, w // 2 + x0), max(0, h // 2 + y0), min(w, w // 2 + x1), min(h, h // 2 + y1)
    if y1 - y0 < t.shape[0] or x1 - x0 < t.shape[1]:
        return 0.0, None
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(_hat(img[y0:y1, x0:x1]), t, cv2.TM_CCOEFF_NORMED))
    return float(score), (x0 + x, y0 + y, t.shape[1], t.shape[0])


def measure(img):
    """(分數, 哪一頁, 要點的那行字在哪裡)。分數是兩段字裡比較不像的那個。先看天數，不像就不用再看下面。"""
    days, _ = _look(img, "card_days")
    if days < SCORE:
        return days, None, None
    score, name, rect = max((score, n, rect) for n in PAGES for score, rect in [_look(img, n)])
    return min(days, score), name, rect


def scores(img):
    """{哪段字: 像似度}，寫進問題紀錄用。img 是遊戲原本大小的畫面。"""
    s = min(img.shape[1] / 1920, img.shape[0] / 1080)
    if s != 1:
        img = cv2.resize(img, None, fx=1 / s, fy=1 / s, interpolation=cv2.INTER_AREA if s > 1 else cv2.INTER_CUBIC)
    return {words: round(_look(img, name)[0], 3) for words, name in (("剩餘天數", "card_days"), ("點選領取", "card_claim"), ("點按空白區域關閉", "card_close"))}


def looks_like(img):
    """停下來時的畫面像不像月卡。只用來提醒，不會因為這樣就去點。"""
    return img is not None and scores(img)["剩餘天數"] >= MAYBE


def page(img):
    """(哪一頁, 要點的那行字在哪裡)；不是月卡的畫面就 None。"""
    score, name, rect = measure(img)
    return (name, rect) if score >= SCORE else None


def find(img, name=None):
    """要點的那行字在哪裡；name：只要這一頁的。"""
    got = page(img)
    return got[1] if got and name in (None, got[0]) else None


def spot(game, img):
    """是不是月卡的畫面。不是 16:9 時，版面本來要靠頁面標記來認，這個畫面沒有標記，改用這兩段字認。"""
    if not ON:
        return False
    if not getattr(game, "ratio_unsure", None):
        return bool(find(img))
    left, top, w, h = game.rect()
    raw = game._raw(left, top, w, h)
    best, view = max(((measure(game._daily_image(raw, v))[0], v) for v in game._daily_views(raw)), key=lambda s: s[0])
    if best < SCORE:
        return False
    game._daily_lock, game._daily_view, game.ratio_unsure = ((w, h), view), view, None
    return True


def tap(g, where):
    """像人一樣移過去點一下。where(img) 找出要點的東西；按下去之前再找一次，還在原位才按。回傳有沒有按。"""
    from daily_game import CURSOR_TOL, human_path, pick_point
    import game as cgame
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


def _popup(eyes):
    """認「已獲得」要用每日的圖；紅藤的辨識沒有，另外開一份。"""
    if "popup_reward" in eyes.names():
        return eyes
    from daily_vision import Eyes
    return Eyes(eyes.cfg)


def _home(eyes, img):
    return eyes.normal(img, "world") is not None


def take(game, look, eyes, say, status=lambda t: None):
    """已經看到月卡的畫面：一頁一頁等它穩定、點一下，直到確認回到大世界。look()：等遊戲在最前面再截圖。"""
    from game import NotReady
    say(SEEN)
    status(SEEN)
    clicks, tries = dict.fromkeys(PAGES, 0), 0
    while True:
        name = _settle(game, look, eyes)
        if name is None:
            return say(DONE if any(clicks.values()) else "月卡的領取畫面已經關掉，接著做")
        if clicks[name] >= CLICKS:
            raise CardStop(f"月卡的領取畫面點了 {clicks[name]} 下都沒反應，沒有再按。請自己點一下，再按一次開始")
        try:
            hit = tap(game, lambda img: find(img, name))
        except NotReady:                                # 使用者動了滑鼠或切走視窗：這一下沒有送出去，等他停手再看一次
            hit = False
        if not hit:
            tries += 1
            if tries >= TRIES:
                raise CardStop("月卡的領取畫面一直點不到，沒有再試。請自己點一下，再按一次開始")
            continue
        clicks[name] += 1
        if _arrive(game, look, eyes, name, say):
            say(DONE)
            return status(DONE)


def _settle(game, look, eyes):
    """等月卡畫面穩定，回傳是哪一頁；已經在大世界就回 None。"""
    last, same, until = None, 0, time.monotonic() + BACK
    while True:
        img = look()
        now = page(img) if spot(game, img) else None
        if now is None and _home(eyes, img) and _home(eyes, look()):
            return None
        still = now and last and now[0] == last[0] and abs(now[1][0] - last[1][0]) <= 2 and abs(now[1][1] - last[1][1]) <= 2
        last, same = now, same + 1 if still else int(bool(now))
        if same >= STEADY:
            return now[0]
        if time.monotonic() > until:
            raise CardStop("月卡的領取畫面變成認不得的畫面，沒有再按。請自己回到大世界，再按一次開始")
        game.sleep(0.35)


def _arrive(game, look, eyes, name, say):
    """點完 name 那一頁之後：回到大世界回傳 True；換到下一頁，或等一陣子還在同一頁，回傳 False。"""
    from game import NotReady
    begin, seen, pop, closed, extra = time.monotonic(), 0, 0, False, None
    while True:
        game.sleep(0.4)
        img = look()
        waited = time.monotonic() - begin
        if spot(game, img):
            seen = pop = 0
            now = page(img)
            if now and now[0] != name or waited > REACT:
                return False
            continue
        if _home(eyes, img):
            seen, pop = seen + 1, 0
            if seen >= STEADY:
                return True
            continue
        seen = 0
        extra = extra or _popup(eyes)
        pop = pop + 1 if extra.normal(img, "popup_reward") else 0
        if pop >= 2 and not closed:
            say("跳出「已獲得」，按一次 Esc 關閉")
            try:
                game.press_esc()
                closed = True
            except NotReady:                            # 沒有送出去，等一下再看
                pass
            pop = 0
        if waited > BACK:
            raise CardStop("領月卡之後沒有回到大世界，停在" + ("「已獲得」畫面" if closed and extra.normal(img, "popup_reward") else "認不得的畫面")
                           + "，沒有再按。請自己回到大世界，再按一次開始")


def install(runner, stop):
    """接到每日的「回大世界」上（一鍵自動化兩項之間也用它）。runner 是 Runner 類別，stop 是它停下來用的例外。只在回大世界時看，做項目時不看。"""
    home, real = runner.go_home, runner.look

    def go_home(self, *a, **k):
        self.card_watch = True
        try:
            return home(self, *a, **k)
        finally:
            self.card_watch = False

    def look(self):
        img = real(self)
        if getattr(self, "card_watch", False) and spot(self.game, img):
            self.card_watch = False
            try:
                take(self.game, self.look, self.eyes, self.say, self.status)
            except CardStop as e:
                raise stop(str(e)) from None
            self.card_watch = True
            img = real(self)
        return img
    runner.go_home, runner.look = go_home, look
