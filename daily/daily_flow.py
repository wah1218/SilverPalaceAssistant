"""每日領獎的流程。流程用資料描述（ITEMS），執行器只認「畫面標記」與「按鈕」，與 Windows 無關。

原則：
- 每一步點完要等「預期畫面標記」連續兩張都成立才往下，逾時算失敗，不盲點。
- 領取後以彈窗（連續兩張）或按鈕連續兩張消失／變暗判斷成功；都不是就退出去、重新進來再看一次（只看不按），還是看不出來就請使用者自己看。同一個按鈕絕不重複點。
- 「沒東西可領」「還沒到時間」一定要進到頁面、看到對應標記或按鈕變暗；什麼都沒看到就說看不出來，沒進到頁面是「失敗」。
- 看到危險畫面立刻整個停止，什麼都不按。認不得的畫面不按 Esc，停止並請使用者接手。
"""
import json
import random
import re
import time
from dataclasses import dataclass, field

import cv2

import daily_settings  # noqa: F401
import daily_odd
import daily_read
import daily_vision
from game import Stopped
from daily_vision import CLICKABLE, ENTRY, DailyError, DangerScreen, MouseMoved, crop_hit, DOTS, hud, with_confirm

# 狀態只是分類，給人看的是 note 那一句白話。UNSURE＝進了頁面、回頭再看一次還是看不出來：不算失敗，也不算領到，請使用者自己看。
# FAIL＝真的出錯、沒進到頁面。MISSING（缺圖片範本，沒辦法做）也是失敗；SKIPPED 只有輔助工具的「跳過」、一輪內重複執行、PRESS_USE 關閉時才會用到。
OK, DONE, COOL, UNSURE, FAIL, SKIPPED = "成功", "沒東西可領", "還沒到時間", "請看一下", "失敗", "略過"
MISSING = FAIL
CENTER_MAX = 0.10      # 地產領取前後中央區「變化超過 40 灰階的像素比例」上限（正常 0.002，蓋住 0.89）


def center_change(a, b, box=None, thr=40):
    """box 沒給時取圖片正中央 960x480（1920x1080 時就是 (480, 300, 1440, 780)）。"""
    if box is None:
        cx, cy = a.shape[1] // 2, a.shape[0] // 2
        box = (max(0, cx - 480), max(0, cy - 240), cx + 480, cy + 240)
    x0, y0, x1, y1 = box
    ga, gb = (cv2.cvtColor(im[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY).astype(int) for im in (a, b))
    return float((abs(ga - gb) > thr).mean())


ROAM_TRIES = 3         # 城中漫遊的「領取」、禮物格各最多點幾次
ROW_DY = 75            # 城中漫遊清單：任務文字和同一列「前往」的中心高度差（像素）上限；列距約 168
ODD_TRIES = 2          # 一個消耗品最多連續處理幾個沒看過的視窗
ESC_AGAIN = (1.5, 3.0)   # 選單沒打開時，隔幾秒才補按一次 Esc（隨機）
SCROLL_TRIES = 10      # 城中漫遊清單最多往下捲幾次（剛刷新時有 10 列，使用消耗品在第 9 列，2026-12-23 實機）
SCROLL_NOTCHES = (15, 19)   # 每次連續捲幾格滾輪（隨機；實測 3 格約 56 像素，19 格約 2.1 列；畫面看得到約 3.4 列，前後一定重疊）
LIST_TEXT = (545, 295, 900, 855)       # 清單任務文字的範圍 (x0, y0, x1, y1)：比對捲動後有沒有動，沒動就是到底了
TAB = {"day": "det_tab_day", "week": "det_tab_week", "season": "det_tab_season"}     # 紀事左側三個分頁（未選取時的樣子）
COMMON = ("world", "page_menu", "popup_reward", "popup_close")
SOFT_COMMON = ("popup_reward", "popup_close")      # 缺這兩個時進「第一次領取模式」，而不是整個拒絕


@dataclass(frozen=True)
class Step:
    click: str                  # 要點的按鈕範本名
    expect: str                 # 點完預期出現的畫面標記
    slow: bool = False          # 載入可能很久（城市地產超過 8 秒），等待上限用 timeout.page_slow
    skip_if: str | None = None  # 這個標記已經在畫面上就不點（例如已經停在要的分頁）


@dataclass(frozen=True)
class Claim:
    label: str
    button: str
    tab: Step | None = None      # 領之前要先切的分頁
    many: bool = False           # 同一種按鈕有好幾個（簽到卡、階段計畫）：逐張領
    limit: int = 1               # many 的次數上限
    done: str | None = None      # 「沒東西可領」標記（選用；缺範本只是下不了這個結論）
    cooldown: str | None = None  # 「還沒到時間」標記（選用；proof="cooldown" 時是必要的）
    proof: str = "popup"         # 領取成功的依據：popup＝領獎彈窗；cooldown＝冷卻標記出現且按鈕消失（地產沒有彈窗）


@dataclass(frozen=True)
class Item:
    key: str
    title: str
    steps: tuple          # 從 Esc 選單進到該頁的步驟
    claims: tuple
    phase: str | None = None   # 特殊流程（"assist"）；沒有 claims 時用
    stay: str | None = None    # 前一項做完還停在這個頁面標記上時，直接接著做，不回主畫面也不再進選單
    extra: tuple = ()          # 特殊流程另外需要的範本
    optional: tuple = ()       # 缺了也照跑的範本（介面與範本工具會提示）


# 依 2026-12-21 的實機截圖：選單 -> 各頁。按鈕流程只靠截圖與攻略，領取鈕與彈窗尚未實機點過。
ITEMS = (
    Item("estate", "城市地產", (Step("menu_city", "page_city"), Step("city_estate", "page_estate", slow=True)), (
        Claim("目前可領取", "estate_income", cooldown="estate_cooldown", proof="cooldown"),)),
    # 協助完成接在地產後面：地產領完還停在地產頁，就直接接著做（省一次進出）。入口文字「協助完成，可領取獎勵」沒看到＝沒東西可領。
    Item("assist", "協助完成", (Step("menu_city", "page_city"), Step("city_estate", "page_estate", slow=True)), (),
         phase="assist", stay="page_estate", extra=("assist_text", "assist_entry", "assist_report", "page_assist_overview")),
    # 「領取全部」亮起是金底黑字、灰的是黑底灰字，各有一張範本，由 Eyes.find 一起判斷（見 daily_vision 的 SHAPE）。
    Item("mail", "郵件", (Step("menu_mail", "page_mail"),), (
        Claim("領取全部", "mail_claim_all"),)),
    Item("signin", "十四日推演簽到", (Step("menu_events", "page_events"),
                                     Step("events_signin", "page_signin", skip_if="page_signin")), (
        Claim("簽到卡", "signin_ready", many=True, limit=12, done="signin_done"),)),
    # 偵探行令排在一般日常後面：要先完成其他日常，它才有獎勵可領。
    # 流程看紅點（見 do_detective）：切到有紅點的紀事分頁（當日／本週／本期）點「快速收取」，每頁每次最多一次；
    # 領了紀事會升級，所以「行錄」放最後才看。快速收取點下去的結果（彈窗）還沒看過，缺彈窗範本時走第一次領取模式。
    Item("detective", "偵探行令", (Step("menu_detective", "page_detective"),), (), phase="detective",
         extra=("det_track", "page_det_track", "det_tasks", "page_det_tasks", "det_quick",
                "det_tab_day", "det_tab_week", "det_tab_season", "det_levelup")),
    # 使用消耗品：城中漫遊清單有「使用任意1個消耗品」且未完成才做（見 do_consume）。
    # consume_pick_*、consume_hpfull_* 是按「使用」後的兩種視窗。
    Item("consume", "使用消耗品（城中漫遊任務）", (Step("menu_todo", "page_todo"), Step("roam_tab", "page_roam", skip_if="page_roam")), (), phase="consume",
         extra=("roam_row_consume", "forbid_roam_goto", "menu_bag", "page_bag", "bag_tab_consume", "page_consume", "consume_use",
                "consume_pick_cancel", "consume_pick_ok", "consume_pick_hint", "consume_buff_hint", "consume_hpfull_text", "consume_hpfull_ok"),
         # food_oatbar、consume_name_oatbar 目前不用（改成挑任一個綠底格子），範本留著
         optional=("food_oatbar", "consume_name_oatbar")),
    # 城中漫遊固定排最後（見 do_roam）。日後新增的項目都要排在它前面。
    Item("roam", "城中漫遊", (Step("menu_todo", "page_todo"), Step("roam_tab", "page_roam", skip_if="page_roam")), (), phase="roam",
         extra=("roam_claim", "roam_gift_ready"), optional=("roam_gift_done",)),
)
ORDER = tuple(i.key for i in ITEMS)          # 執行順序一律照這裡，不管設定檔或介面勾選的順序
BY_KEY = {i.key: i for i in ITEMS}
# 只是換頁或挑格子的點擊：回頭再看時只准點這些
NAV = frozenset({s.click for i in ITEMS for s in i.steps} | set(TAB.values())
                | {"det_track", "det_tasks", "menu_bag", "bag_tab_consume", "green_cell"})
TITLES = {i.key: i.title for i in ITEMS}


def needed(item):
    """這個項目一定要有的範本（不含共同範本），照出現順序、不重複。done／cooldown 標記是選用的。"""
    out = []
    for s in item.steps:
        out += [s.click, s.expect]
    out += list(item.extra)
    for c in item.claims:
        if c.tab:
            out += [c.tab.click, c.tab.expect]
        out.append(c.button)
        if c.proof == "cooldown":
            out.append(c.cooldown)
    return list(dict.fromkeys(out))


def optional_names():
    return list(dict.fromkeys([n for i in ITEMS for c in i.claims for n in (c.done, c.cooldown) if n]
                              + [n for i in ITEMS for n in i.optional]))

def all_names():
    return list(dict.fromkeys(list(COMMON) + [n for i in ITEMS for n in needed(i)]))


def watch_names(keys):
    return list(dict.fromkeys(list(COMMON) + [n for k in keys for n in needed(BY_KEY[k])] + optional_names()))


def ordered(keys):
    """照 ORDER 排序（roam 永遠最後），不管傳進來的順序。"""
    return sorted(set(keys), key=ORDER.index)


def check_templates(have, keys):
    """回傳 (缺的共同範本, {項目: 缺的範本})。"""
    return [n for n in COMMON if n not in have], {k: [n for n in needed(BY_KEY[k]) if n not in have] for k in keys}


class FlowStop(Exception):
    """整個停止（危險畫面、回不了主畫面、認不得的畫面……）。"""


class TemplatesMissing(FlowStop):
    pass


class FirstClaimDone(FlowStop):
    """第一次領取模式：領了一次就停在原畫面，不再按任何鍵。"""

    def __init__(self, claim, button):
        super().__init__(f"已點了一次{zh(button)}（{claim.label}），停在原畫面不再按任何鍵。"
                         "popup_reward、popup_close 範本還缺，請讓 Claude 看截圖（logs 資料夾的 frames）裁範本")
        self.claim, self.button = claim, button


class ItemFailed(Exception):
    """單一項目失敗：記錄、回主畫面、做下一項。"""


class MenuClosed(ItemFailed):
    """按了 Esc（含補按一次）選單還是沒打開。"""


@dataclass
class Result:
    key: str
    title: str
    status: str
    note: str = ""


@dataclass
class Report:
    results: list = field(default_factory=list)
    stopped: str | None = None

    def text(self):
        lines = [f"{r.title}：" + (f"{r.status}，{r.note}" if r.note and r.status in (FAIL, SKIPPED) else r.note or r.status)
                 for r in self.results]
        if self.stopped:
            lines.append(f"整個停止：{self.stopped}")
        return "\n".join(lines) or "沒有執行任何項目"


# 給 DeepSeek 看的中文按鈕名（不傳英文範本名）
ZH = {"menu_city": "城市", "city_estate": "城市地產", "estate_income": "目前可領取收益", "menu_mail": "郵件",
      "mail_claim_all": "領取全部", "menu_events": "城中大事", "events_signin": "十四日推演", "signin_ready": "簽到卡",
      "menu_detective": "偵探行令", "det_track": "紀事", "det_tasks": "行錄", "det_quick": "快速收取",
      "det_tab_day": "當日紀事", "det_tab_week": "本週紀事", "det_tab_season": "本期紀事",
      "assist_entry": "協助完成", "assist_again": "一鍵協助",
      "menu_todo": "待辦事項", "roam_tab": "待辦事項上排的城中漫遊分頁", "roam_claim": "領取", "menu_bag": "背包", "bag_tab_consume": "背包的消耗品分頁圖示",
      "consume_use": "使用", "consume_pick_ok": "選角色視窗的確定", "consume_hpfull_ok": "血量已滿提示的確定"}


PAGE = {"page_menu": "主選單", "page_city": "城市頁", "page_estate": "城市地產頁", "page_mail": "郵件頁", "page_events": "城中大事頁",
        "page_signin": "十四日推演頁", "page_detective": "偵探行令頁", "page_det_track": "紀事頁", "page_det_tasks": "行錄頁",
        "page_todo": "待辦事項頁", "page_roam": "城中漫遊頁", "page_bag": "背包", "page_consume": "背包的消耗品頁",
        "bag_tab_consume": "背包"}
# 每種領取按鈕的白話結果。沒有依據的狀態不列，也就不會寫出來
WORDS = {"estate_income": {OK: "已領到收益", COOL: "還沒到時間"},
         "mail_claim_all": {OK: "已領到郵件獎勵", DONE: "沒有可以領的郵件獎勵"},                  # 「領取全部」是灰的
         "signin_ready": {OK: "已領到簽到獎勵", DONE: "今天的已經領過了，明天才能再領"}}          # 看到「明日可領」
LOOK = "請自己看一下"


def zh(name):
    if name == "roam_tab":                                       # ZH 那句是給 DeepSeek 看的，太長
        return "城中漫遊分頁"
    return f"「{ZH[name]}」" if name in ZH else PAGE.get(name, name)


def plain(text):
    """把程式裡的範本名稱換成畫面上的說法（給人看的結果用；紀錄檔照舊）。"""
    names = {"roam_gift_ready": "禮物格", "green_cell": "綠底的格子", **{k: zh(k) for k in (*ZH, *PAGE)}, **{k: f"「{v}」" for k, v in daily_vision.DANGER_TEXT.items()}}
    return re.sub(r"[a-z]+(?:_[a-z]+)+", lambda m: names.get(m.group(), "按鈕"), text)


class ButtonAsker:
    """本機分數不夠確定時問 DeepSeek。只送裁下來的小圖；回答不明確一律當不能點。
    領取類問「能不能領取」；選單入口、分頁這類只問「是不是這個按鈕」（它們沒有可領／不可領之分）。"""

    def __init__(self, asker):
        self.asker = asker          # 咖啡的 ask.Asker（或有同樣 _ask 的假物件）

    def button(self, crop, title, kind="claim"):
        if kind == "entry":
            obj = self.asker._ask(crop, f"圖中是遊戲裡的「{title}」選單入口或分頁圖示（滑鼠停留時可能變亮、略為放大）。"
                                  "判斷圖中是不是這個按鈕。"
                                  '只回 JSON：{"answer": "是"} 或 {"answer": "不是"}')
            a = str((obj or {}).get("answer", "")).strip()
            return {"是": "yes", "不是": "other"}.get(a)
        obj = self.asker._ask(crop, f"圖中是遊戲裡的「{title}」按鈕（或類似的小區塊）。判斷它現在能不能領取。"
                              '只回 JSON：{"answer": "可領取"} 或 {"answer": "不可領取"} 或 {"answer": "不是這個按鈕"}')
        a = str((obj or {}).get("answer", "")).strip()
        return {"可領取": "yes", "不可領取": "no", "不是這個按鈕": "other"}.get(a)


class Runner:
    def __init__(self, cfg, game, eyes, asker=None, log=print, emit=lambda *_: None):
        self.cfg, self.game, self.eyes, self.asker, self.log, self.emit = cfg, game, eyes, asker, log, emit
        self.asked = {}                                   # (名稱, 位置格) -> 回答；同一位置只問一次
        self.last_img = None
        self.first_claim = False                          # 缺領獎彈窗範本時：只准領一次
        self.keys = set()                                 # 這一輪勾選的項目
        self.at_menu = False                              # 上一項做完直接停在主選單，沒有退回大世界
        self.odd = daily_odd.Odd(getattr(asker, "asker", None), self.say, eyes)     # 沒看過的消耗品視窗
        self.consume_handled = False                      # 使用消耗品：這一輪最多處理一次
        self.ratio_said = None

    # ---- 基本 ----
    @property
    def T(self):
        return self.cfg["timeout"]

    def say(self, msg):
        self.log(msg)

    def status(self, text):
        self.emit("status", text)

    def nap(self):
        self.game.sleep(self.cfg["frame_interval"])

    def look(self):
        """等遊戲在前景，截圖；看到危險畫面就整個停止。"""
        waiting = False
        while not self.game.ready():
            if not waiting:
                self.say("遊戲不在前景，暫停中，切回遊戲就會繼續")
                waiting = True
            self.game.sleep(0.3)
        img = self.game.grab()
        self.last_img = img
        note = getattr(self.game, "ratio_note", None)
        if note != self.ratio_said:                       # 非 16:9：選到哪一種版面記一行
            self.ratio_said = note
            if note:
                self.say(note)
        danger = self.eyes.danger(img)
        if danger:
            raise FlowStop(f"看到危險畫面（{danger}），已停止，沒有按任何東西")
        return img

    def present(self, img, name):
        return self.eyes.find(img, name, self.cfg["match"]["score"]) is not None

    def normal(self, img, name):
        """標記在而且亮度正常（沒被未知視窗蓋住或壓暗）。"""
        return self.eyes.normal(img, name) is not None

    def pages(self):
        return [n for n in all_names() if n.startswith("page_")] + ["page_menu", "assist_report"]

    def page_normal(self, img):
        """畫面上有任何一個「亮度正常」的頁面標記。成功判定、按 Esc 之前都要先過這關。"""
        return any(self.normal(img, p) for p in self.pages())

    def snap(self, kind, img, **data):
        ev = getattr(self.log, "event", None)
        if ev and img is not None:
            try:
                ev(kind, img, **data)
            except Exception:
                pass

    def wait_marker(self, name, timeout):
        """畫面標記連續兩張成立才算到。"""
        end, run = time.monotonic() + timeout, 0
        while True:
            run = run + 1 if self.present(self.look(), name) else 0
            if run >= 2:
                return True
            if time.monotonic() > end:
                return False
            self.nap()

    def wait_gone(self, name, timeout):
        end, run = time.monotonic() + timeout, 0
        while True:
            run = run + 1 if not self.present(self.look(), name) else 0
            if run >= 2:
                return True
            if time.monotonic() > end:
                return False
            self.nap()

    # ---- 找按鈕（含 DeepSeek 備援） ----
    def locate(self, img, name):
        """回傳可用的 Hit（含 lit 狀態）或 None。分數介於 ask_score 與 score 之間且亮著才問 DeepSeek。"""
        hit = self.eyes.find(img, name)
        return self._settle_hit(img, hit)

    def _settle_hit(self, img, hit):
        if hit is None or hit.score >= self.cfg["match"]["score"]:
            return hit
        if not hit.lit:
            return hit                                    # 又不夠像又是灰的：不問，也不可點
        return with_confirm(hit) if self.ask_hit(img, hit) else None

    def ask_hit(self, img, hit):
        key = (hit.name, hit.rect[0] // 24, hit.rect[1] // 24)
        if key not in self.asked:
            answer = None
            if self.asker is not None:
                self.say(f"{ZH.get(hit.name, hit.name)} 分數 {hit.score:.2f} 不夠確定，請 DeepSeek 看小圖")
                title = ZH.get(hit.name, hit.name)
                answer = self.asker.button(crop_hit(img, hit), title, "entry" if hit.name in ENTRY else "claim")
                stop = getattr(self.game, "stop", None)
                if stop is not None and stop.is_set():          # 等 DeepSeek 的時候按了停止：不再送任何輸入
                    raise Stopped
            self.asked[key] = answer
            self.say(f"DeepSeek 回答：{answer or '沒有明確回答，當作不能點'}")
        return self.asked[key] == "yes"

    def lit_many(self, img, name):
        out = []
        for h in self.eyes.find_all(img, name):
            h = self._settle_hit(img, h)
            if h is not None and h.lit:
                out.append(h)
        return out

    # ---- 輸入（只經過 game.click / game.press_esc） ----
    looking, pressed = False, ""    # looking：回頭再看，只准換頁；pressed：這一項按過換頁以外的哪個按鈕
    weak = False                    # 這一項有領取只看到一個依據（按鈕變暗，但沒看到「已獲得」）
    extra = ()                      # 回頭再看之後也要保留的說明
    pending = None                  # 回頭再看之前的結果（途中整個停止時拿來寫）

    def click(self, hit):
        if self.looking and hit.name not in NAV:
            raise ItemFailed("回頭看的時候不按領取")
        try:
            at = self.game.click(hit)
            if hit.name not in NAV:
                self.pressed = zh(hit.name)
            if hit.name == "estate_income":
                glow = getattr(self.game, "glow", None)
                self.say("按之前面板有變亮" if glow else "按之前沒看到面板變亮，可能點了沒反應" if glow is False else "點在收益面板上")
            if getattr(self.game, "nudged", None):
                self.say(f"點完 {hit.name}，滑鼠挪開 {self.game.nudged} 像素")
            return at
        except (DangerScreen, MouseMoved) as e:
            raise FlowStop(str(e)) from e
        except DailyError as e:
            raise ItemFailed(str(e)) from e

    def esc(self):
        try:
            self.game.press_esc()
        except DangerScreen as e:
            raise FlowStop(str(e)) from e
        except DailyError as e:
            raise ItemFailed(str(e)) from e

    # ---- 回主畫面 ----
    def changed(self, before, timeout):
        """等畫面和 before 不一樣（縮小成灰階小圖比較）。"""
        small = lambda im: cv2.resize(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), (64, 36), interpolation=cv2.INTER_AREA).astype(int)
        base, end = small(before), time.monotonic() + timeout
        while True:
            if abs(small(self.look()) - base).mean() > 1.5:
                return True
            if time.monotonic() > end:
                return False
            self.nap()

    def go_home(self, menu_ok=False):
        """menu_ok=True（後面還有項目）時，主選單連續兩張都認得、而且沒有別的頁面標記，就停在主選單，回傳 True；其他情況回傳 False。
        看到亮度正常的 world 就停；在亮度正常的認得頁面按 Esc（有次數上限）；
        認不得、被蓋住或變暗的畫面不按（升級動畫會短暫變暗：等到設定上限，仍暗就停止）。"""
        self.asked.clear()
        pages = self.pages()
        presses, unknown, pop, last, menu = 0, None, 0, None, 0
        while True:
            img = self.look()
            if self.normal(img, "world"):
                return False
            if menu_ok and self.page_set(img) == {"page_menu"} and not self.present(img, "popup_reward"):
                unknown, pop, menu = None, 0, menu + 1
                if menu >= 2:
                    return True
                self.nap()
                continue
            menu = 0
            if self.present(img, "popup_reward"):
                unknown = None
                pop += 1
                if pop >= 2:                                 # 連續兩張才按，而且一次關閉只按一次
                    self.close_reward_once("回主畫面時")
                    pop = 0
                else:
                    self.nap()
                continue
            pop = 0
            if any(self.normal(img, p) for p in pages):
                unknown = None
                now = self.page_set(img)
                if now == last:                              # 上次已在同一頁按過 Esc（中間閃過別的畫面也一樣）：不按第二次
                    self.snap("esc_same_page", img)
                    raise FlowStop("按過一次 Esc 又回到同一個頁面（可能有未知視窗蓋住），整個停止，沒有再按")
                last = now
                presses = self._home_step(presses, img)
            else:
                unknown = unknown or time.monotonic()
                if time.monotonic() - unknown > self.T["unknown_screen"]:
                    self.snap("unknown_screen", img)
                    mark = self.eyes.find(img, "world", 0.0)
                    self.say(f"大世界標記：像似度 {mark.score:.2f}、亮度 {self.eyes.ratio(img, mark):.2f}" if mark else "大世界標記：完全沒看到")
                    if hasattr(img, "shape"):
                        self.say("小地圖與 Enter 鍵：" + "、".join(f"{n} {s:.2f}／亮度 {b:.2f}" for n, (s, b, _) in zip(("H", "J", "Enter"), hud(img))))
                    ratio = getattr(self.game, "ratio_unsure", None)
                    raise FlowStop((f"{ratio}。" if ratio else "") + "看到認不得的畫面（或頁面被蓋住、變暗），沒有按任何鍵。請自己回到主畫面或接手")
                self.nap()

    def close_reward_once(self, where):
        """「已獲得」視窗：按一次 Esc，關不掉就整個停止（不再按第二次）。"""
        self.say(f"{where}看到「已獲得」，按一次 Esc 關閉")
        try:
            self.esc()
        except ItemFailed as e:
            raise FlowStop(f"關「已獲得」時輸入被拒絕：{e}") from e
        if not self.wait_gone("popup_reward", self.T["popup_close"]):
            self.snap("popup_stuck", self.last_img)
            raise FlowStop("按了一次 Esc 後「已獲得」還在，整個停止，沒有再按任何鍵")

    def page_set(self, img):
        """畫面上亮度正常的已知頁面標記集合（含 world）。按 Esc 之後只看這個集合有沒有變，不看像素（畫面有動畫）。"""
        return frozenset(n for n in self.pages() + ["world"] if self.normal(img, n))

    def _home_step(self, presses, img):
        """按一次 Esc；之後等畫面變成另一個「認得的頁面」。沒變（可能有未知視窗蓋住）就整個停止，不再按第二次。
        等待時間用 page_slow（地產、城中動向載入可能到 8～9 秒）。"""
        if presses >= self.cfg["limit"]["esc"]:
            self.snap("cannot_home", img)
            raise FlowStop(f"按了 {presses} 次仍回不了主畫面，請自己接手")
        before = self.page_set(img)
        try:
            self.esc()                                      # 關彈窗一律用 Esc（不點空白處）
        except ItemFailed as e:
            raise FlowStop(f"回主畫面時輸入被拒絕：{e}") from e
        end = time.monotonic() + self.T["page_slow"]
        while True:
            self.nap()
            now = self.look()
            if self.page_set(now) != before:
                return presses + 1
            if time.monotonic() > end:
                self.snap("esc_no_change", now)
                raise FlowStop("按了一次 Esc 後畫面沒有變成另一個認得的頁面（可能有未知視窗蓋住），整個停止，沒有再按")

    # ---- 流程步驟 ----
    def open_menu(self):
        img = self.look()
        if self.normal(img, "page_menu"):
            return
        if not self.normal(img, "world"):
            raise ItemFailed("開始時不在主畫面也不在 Esc 選單（或畫面被蓋住、變暗）")
        self.esc()
        if self.menu_opened():
            return
        # 2026-12-25 02:09 實機：遊戲約 25 秒對 Esc 沒反應，一直停在大世界。確定還在大世界才補按，最多補一次
        if not self.still_world():
            raise MenuClosed("選單沒打開（按 Esc 後看到不認得的畫面，沒有再按）")
        self.say("按了 Esc 但還停在大世界，隔一下再按一次")
        self.game.sleep(random.uniform(*ESC_AGAIN))
        if self.menu_late():                                       # 只是開得慢：不補按，免得又關掉
            return
        if not self.still_world():
            if self.menu_late():
                return
            raise MenuClosed("選單沒打開（準備補按 Esc 時已經不在大世界，沒有再按）")
        self.esc()
        if not self.menu_opened():
            raise MenuClosed("選單沒打開（按了兩次 Esc 都沒有看到選單）")

    def menu_opened(self):
        return self.wait_marker("page_menu", self.T["page"]) or self.menu_late()

    def menu_late(self):
        """選單剛好在等待快結束時才打開：看得到就再等它穩定。"""
        return self.present(self.look(), "page_menu") and self.wait_marker("page_menu", self.T["page"])

    def still_world(self):
        """連續兩張都是亮度正常的大世界，而且沒有選單。"""
        for i in range(2):
            img = self.look()
            if not self.normal(img, "world") or self.present(img, "page_menu"):
                return False
            if not i:
                self.nap()
        return True

    def steady(self, name):
        """等按鈕亮著而且連續兩張停在同一個位置才回傳（城中動向的標籤會飛進來，2026-12-23 實機）。等不到回 None。"""
        end, last = time.monotonic() + self.T["page"], None
        while True:
            hit = self.locate(self.look(), name)
            if hit is not None and not hit.lit:
                hit = None
            if hit and last and abs(hit.rect[0] - last.rect[0]) <= 1 and abs(hit.rect[1] - last.rect[1]) <= 1:
                return hit
            if time.monotonic() > end:
                return hit                                   # 還在動也交給點擊前的確認把關
            last = hit
            self.nap()

    def do_step(self, step):
        img = self.look()
        if step.skip_if and self.present(img, step.skip_if):
            return
        hit = self.steady(step.click)
        if hit is None:
            raise ItemFailed(f"找不到可以點的{zh(step.click)}")
        self.click(hit)
        self.asked.clear()                                   # 換頁：DeepSeek 回答快取作廢
        if not self.wait_marker(step.expect, self.T["page_slow" if step.slow else "page"]):
            raise ItemFailed(f"點了{zh(step.click)}，但沒有進到{zh(step.expect)}")

    def idle_state(self, claim):
        """沒有可領時的判斷。連續兩張相同才算。回傳 (狀態, 依據)；看不出來回 (None, ')。
        狀態：COOL / DONE / 'lit'（按鈕其實亮了，附 Hit）。"""
        score, last, run, end = self.cfg["match"]["score"], None, 0, time.monotonic() + self.T["observe"]
        while True:
            img = self.look()
            hit = self.eyes.find(img, claim.button, score)
            if not self.page_normal(img):
                cur = (None, "")                              # 頁面被蓋住或變暗：什麼結論都不下
            elif claim.cooldown and self.present(img, claim.cooldown):
                cur = (COOL, f"看到 {claim.cooldown}")
            elif hit is not None and hit.unsure:
                cur = (None, "")                              # 亮度介於亮與灰之間：不確定，不下結論
            elif hit is not None and hit.lit:
                cur = ("lit", hit)
            elif claim.done and any(h.lit and self.asked.get((h.name, h.rect[0] // 24, h.rect[1] // 24)) not in ("no", "other")
                                    for h in self.eyes.find_all(img, claim.button)):
                cur = (None, "")                              # 有亮著、很像可以領的（「明日可領」會和還能領的卡片同時出現）
            elif claim.done and self.present(img, claim.done):
                cur = (DONE, f"看到 {claim.done}")
            elif hit is not None:
                cur = (DONE, f"{claim.button} 變暗")
            else:
                cur = (None, "")
            run = run + 1 if cur[0] is not None and cur[0] == last else (1 if cur[0] is not None else 0)
            last = cur[0]
            if run >= 2:
                return cur
            if time.monotonic() > end:
                return None, ""
            self.nap()

    def press_claim(self, claim, hit):
        """點一個領取按鈕並判斷結果。回傳 (OK 或 UNSURE, 說明)。這個按鈕只會點這一次。"""
        self.say(f"點 {hit.name}（{claim.label}）")
        before = self.last_img
        self.click(hit)
        if claim.proof == "cooldown":
            return self.confirm_cooldown(claim, hit, before)
        if self.first_claim:
            self.nap()
            img = self.look()
            self.snap("first_claim_after", img, button=hit.name)
            raise FirstClaimDone(claim, hit.name)
        popup, gone, start = 0, 0, time.monotonic()
        while True:
            img = self.look()
            popup = popup + 1 if self.present(img, "popup_reward") else 0
            cur = self.eyes.recheck(img, hit, 6)
            gone = gone + 1 if (cur is None or not cur.lit) and self.page_normal(img) else 0
            elapsed = time.monotonic() - start
            if popup >= 2:
                self.close_popup(claim)
                return OK, "依據：領獎彈窗連續兩張"
            if gone >= 2 and popup == 0 and elapsed >= self.T["popup_grace"]:       # gone 只在頁面亮度正常時累計（上面）
                self.weak = True
                return OK, "依據：沒有彈窗，但按鈕連續兩張消失或變暗"
            if elapsed > self.T["claim"]:
                self.snap("claim_unsure", img, button=hit.name)
                return UNSURE, f"按了{zh(hit.name)}，但沒看到領到的畫面"
            self.nap()

    def confirm_cooldown(self, claim, hit, before=None):
        """沒有彈窗的領取（地產）：冷卻標記連續兩張成立、而且領取按鈕不再成立才算成功。
        地產領取前後畫面中央幾乎不變（實測 0.001～0.002），中央大面積變化（>0.10）就是被未知視窗蓋住：整個停止。"""
        score, run, start = self.cfg["match"]["score"], 0, time.monotonic()
        while True:
            img = self.look()
            ok = (self.present(img, claim.cooldown) and self.eyes.find(img, claim.button, score) is None
                  and self.page_normal(img))
            run = run + 1 if ok else 0
            if run >= 2:
                if before is not None and center_change(before, img) > CENTER_MAX:
                    self.snap("claim_covered", img)
                    raise FlowStop(f"{claim.label}：領取前後畫面中央大面積變化，可能被未知視窗蓋住，不記成功，也不繼續點別的東西")
                return OK, f"依據：{claim.cooldown} 連續兩張成立，{claim.button} 不再出現"
            if time.monotonic() - start > self.T["claim"]:
                self.snap("claim_unsure", img, button=hit.name)
                return UNSURE, f"按了{zh(hit.name)}，但沒看到領到的畫面"
            self.nap()

    def close_popup(self, claim):
        """「已獲得」視窗：只在看到時按一次 Esc，再確認視窗消失；關不掉就整個停止。不點空白處。"""
        self.gain(claim.label)
        if not self.present(self.look(), "popup_reward"):
            raise ItemFailed("「已獲得」視窗自己不見了")
        self.close_reward_once(f"{claim.label}：")

    def do_claim(self, claim):
        """回傳 (狀態, 說明)。"""
        if claim.tab:
            self.do_step(claim.tab)
            self.game.sleep(self.T["settle"])
        if claim.proof == "cooldown":                          # 地產：剛進頁面就點沒有反應（2026-12-22 實測），先等頁面穩定
            self.game.sleep(max(3.0, self.T["settle"]))
        count = 0
        if claim.many:
            while count < claim.limit:
                img = self.look()
                hits = self.lit_many(img, claim.button)
                if not hits:
                    if not self.page_normal(img):
                        raise FlowStop("頁面被蓋住或變暗，沒有按任何鍵")
                    break
                status, note = self.press_claim(claim, hits[0])
                if status != OK:
                    return status, (f"已領到 {count} 張，下一張" if count else "") + note
                count += 1
            else:
                if self.lit_many(self.look(), claim.button):
                    return UNSURE, f"已領到 {count} 張，已到上限，但還有可以領的"
            if count:
                return self.proved(claim, f"已領到 {count} 張{claim.label}")
        else:
            hit = self.locate(self.look(), claim.button)
            if hit is not None and hit.lit:
                return self.pressed_words(claim, *self.press_claim(claim, hit))
        state, why = self.idle_state(claim)
        if state == "lit":                                     # 動畫剛結束，按鈕才亮
            return self.pressed_words(claim, *self.press_claim(claim, why))
        if state in (DONE, COOL):
            self.say(f"{claim.label}：{why}")
            return state, self.idle_words(claim, state)
        return UNSURE, "沒看到可以領的按鈕，也看不出是不是領過了，沒有按"

    def pressed_words(self, claim, status, note):
        if status != OK:
            return status, note
        self.say(f"{claim.label}：{note}")
        text = WORDS.get(claim.button, {}).get(OK, f"已領到{claim.label}")
        return (OK, text) if claim.proof == "cooldown" else self.proved(claim, text)     # 地產已經看過倒數和按鈕兩個依據

    def proved(self, claim, text):
        """兩個依據都有才算領到：看到「已獲得」，而且頁面上現在確定沒有可以領的。少一個就回頭再看。"""
        state, why = self.idle_state(claim)
        self.say(f"{claim.label}：領完再看：{why if state == DONE else state or '看不出來'}")
        if not self.weak and state != DONE:                    # 每次都看到「已獲得」：領到的照實寫，只是不知道還有沒有
            return UNSURE, f"{text}，但" + ("還有可以領的" if state == "lit" else "看不出還有沒有可以領的")
        if state == "lit":
            return UNSURE, f"按了{zh(claim.button)}，但按鈕還亮著"
        if state != DONE:
            return UNSURE, f"按了{zh(claim.button)}，但看不出是不是都領完了"
        if self.weak:
            return UNSURE, f"按了{zh(claim.button)}，按鈕變暗了，但沒看到「已獲得」"
        return OK, text

    def idle_words(self, claim, state):
        text = WORDS.get(claim.button, {}).get(state, state)
        if state == COOL:
            img = self.last_img
            hit = self.eyes.find(img, claim.cooldown, self.cfg["match"]["score"])
            left = hit and daily_read.time_left(img, hit)
            text += f"，{left}" if left else ""
        return text

    def assist_state(self):
        """回傳 (看到可領取的文字, 入口, 確定沒有)。剛進地產頁時文字可能晚一點出現，沒看到就看滿 3 秒。"""
        end, empty = time.monotonic() + min(3.0, self.T["observe"]), 0
        while True:
            img = self.look()
            text, entry = self.present(img, "assist_text"), self.locate(img, "assist_entry")
            empty = empty + 1 if not text and self.normal(img, "page_estate") else 0
            if text and entry is not None and entry.lit or time.monotonic() > end:
                return text, entry, empty >= 2                      # 最後連續兩張：地產頁正常、確實沒有這行字
            self.nap()

    def assist_words(self):
        """沒有協助獎勵時的說明。圖示下面的「2/3」是派出幾個：2026-12-22、23 實機，自己派完是 2/2、按完一鍵協助是 2/3、領完還沒派是 0/2。"""
        first = self.last_img
        self.nap()
        n = daily_read.dispatched([first, self.look()])
        if n is None:
            return "沒有可以領的協助獎勵"
        if n[0]:
            return f"已經派出去了（{n[0]}/{n[1]}），還沒完成，所以不用領"
        return f"沒有可以領的，現在一個都沒派出去（0/{n[1]}）"

    def do_assist(self):
        """地產頁右上「協助完成，可領取獎勵」。文字與入口圖示要同時看到才點；成功依據是連續兩張看到協助報告。"""
        text, entry, empty = self.assist_state()
        if not text:
            if empty:
                return DONE, self.assist_words()
            return UNSURE, "地產頁被蓋住、變暗或還在變化，看不出有沒有協助獎勵，沒有按"
        if entry is None or not entry.lit:
            return UNSURE, "看到「協助完成，可領取獎勵」，但找不到可以按的圖示，沒有按"
        self.say("點協助入口（assist_entry）")
        self.click(entry)                                           # 只點這一次
        if not self.wait_marker("assist_report", self.T["page"]):
            self.snap("assist_unsure", self.last_img)
            where = "；看到的是協助總覽（不操作，回主畫面時會按 Esc）" if self.present(self.last_img, "page_assist_overview") else ""
            return UNSURE, "點了協助獎勵，但沒看到領到的畫面" + where
        self.say("依據：協助報告連續兩張（獎勵點開就入帳）")
        note = "有領到"
        self.gain("協助報告獎勵")
        if not self.cfg["assist_again"]:
            self.say("一鍵協助：等實機確認（assist_again 預設關閉，維持禁點）")
            return OK, note + "，沒有按一鍵協助（設定是關的）"
        if "assist_again" not in self.eyes.names():
            self.say("assist_again 範本缺，不按一鍵協助")
            return OK, note + "，沒有按一鍵協助（缺圖片範本）"
        img = self.look()
        again = self.eyes.find(img, "assist_again", self.cfg["match"]["score"])
        if not self.present(img, "assist_report") or again is None or not again.lit:
            return OK, note + "，一鍵協助不能按，沒有按"
        self.say("點一鍵協助（只點一次）")
        self.click(again)
        known = ("assist_report", "page_estate", "page_city", "page_menu", "world")
        run, end, after = 0, time.monotonic() + self.T["page"], None
        while run < 2 and time.monotonic() < end:           # 要連續兩張、標記與亮度都正常才算已知畫面
            self.nap()
            after = self.look()
            run = run + 1 if any(self.normal(after, n) for n in known) else 0
        self.snap("assist_again_after", after)
        if run < 2:
            raise FlowStop("按了一鍵協助之後出現不認得的畫面（可能是確認視窗），已停止並保留截圖；沒有按 Esc 也沒有按確定")
        return OK, note + "，也按了一鍵協助"

    # ---- 偵探行令：紅點 -> 分頁 -> 快速收取 ----
    def stable_dots(self, marker):
        """五個固定位置的紅點。頁面標記（marker）要在、亮度正常，而且連續兩張一致才算；
        一直不一致就取兩張的交集（保守：只認兩張都有的）。頁面被蓋住或變暗時紅點看不到，不能當成「沒有紅點」：
        等到 unknown_screen 上限仍不正常就整個停止，不按鍵。"""
        end, last, prev, bad = time.monotonic() + self.T["observe"], None, None, None
        unknown = set()                                 # 看不出來的原因（只有非 16:9 版面會有），回傳前各記一行
        self.dot_unknown = []                           # 給呼叫端：非空就不能下「沒有紅點」的結論
        unknown_keys = set()                            # 看不出來的是哪幾個紅點（寫紀錄用）

        def done(result):
            self.dot_unknown = sorted(unknown)
            self.dot_unknown_keys = frozenset(unknown_keys)
            for why in self.dot_unknown:
                self.say(f"紅點看不出來：{why}")
            return result

        while True:
            img = self.look()
            if not self.normal(img, marker):
                bad = bad or time.monotonic()
                last = prev = None
                if time.monotonic() - bad > self.T["unknown_screen"]:
                    self.snap("page_covered", img)
                    raise FlowStop(f"{zh(marker)}被蓋住或變暗，沒有按任何鍵")
                end = time.monotonic() + self.T["observe"]
                self.nap()
                continue
            bad = None
            seen = []
            for k in DOTS:
                dot = self.eyes.red_dot(img, k)
                if dot is None:
                    unknown.add(self.eyes.why)
                    unknown_keys.add(k)
                elif dot:
                    seen.append(k)
            cur = frozenset(seen)
            if cur == last:
                return done(cur)
            prev, last = last, cur
            if time.monotonic() > end:
                if prev is not None:                    # 走到這裡表示最後兩張不一樣
                    unknown.add("紅點一直在變")
                    unknown_keys.update(cur ^ prev)
                return done(cur & prev if prev is not None else cur)
            self.nap()

    def current_tab(self):
        """目前選取的紀事分頁：三個「未選取」範本恰好缺一個，連續兩張一致。看不出來回 None。"""
        end, last, run = time.monotonic() + self.T["page"], None, 0
        while True:
            img = self.look()
            absent = [k for k in TAB if not self.present(img, TAB[k])]
            cur = absent[0] if len(absent) == 1 else None
            run = run + 1 if cur is not None and cur == last else (1 if cur is not None else 0)
            last = cur
            if run >= 2:
                return cur
            if time.monotonic() > end:
                return None
            self.nap()

    def select_tab(self, page):
        if self.current_tab() == page:
            return
        hit = self.locate(self.look(), TAB[page])
        if hit is None or not hit.lit:
            raise ItemFailed(f"找不到可以點的{zh(TAB[page])}")
        self.say(f"切到 {page} 分頁（{TAB[page]}）")
        self.click(hit)
        self.asked.clear()
        self.game.sleep(self.T["settle"])
        if self.current_tab() != page:
            raise ItemFailed(f"點了{zh(TAB[page])}，但沒有切過去")

    def quick_lit(self, img):
        hit = self.eyes.find(img, "det_quick", self.cfg["match"]["score"])
        return hit is not None and hit.lit

    def quick_claim(self, page):
        """該頁有紅點時：確認快速收取存在且亮，點一次，等該頁紅點連續兩張消失。回傳 (狀態, 說明)。"""
        label = {"day": "當日", "week": "本週", "season": "本期", "log": "行錄"}[page]
        hit = self.locate(self.look(), "det_quick")
        if hit is None or not hit.lit:
            return UNSURE, f"{label}有紅點，但找不到可以按的「快速收取」，沒有按"
        claim = Claim(label, "det_quick")
        self.say(f"點 det_quick（{label}，只點一次）")
        self.click(hit)
        if self.first_claim:
            self.nap()
            self.snap("first_claim_after", self.look(), button=hit.name)
            raise FirstClaimDone(claim, hit.name)
        popup, gone, start, lv = 0, 0, time.monotonic(), None
        told, why = False, None
        while True:
            img = self.look()
            popup = popup + 1 if self.present(img, "popup_reward") else 0
            marker = "page_det_tasks" if page == "log" else "page_det_track"
            # 成功判定：頁面標記在且亮度正常、沒有視窗、該頁紅點不見，連續兩張
            # 只有確定「沒有紅點」(False) 才算消失；看不出來 (None) 不能當成領到了
            dot = self.eyes.red_dot(img, page) if popup == 0 and self.normal(img, marker) else True
            why = self.eyes.why if dot is None else None
            if dot is None and not told:
                self.say(f"看不出紅點有沒有消失：{why}")
                told = True
            # 第二個依據：「快速收取」不亮了。別的分頁還有紅點時它本來就亮（真實截圖 det3_tasks），那時不看，留到最後一頁一起確認
            others = page != "log" and any(self.eyes.red_dot(img, k) is not False for k in TAB if k != page)
            quick = dot is False and not others and self.quick_lit(img)
            gone = gone + 1 if dot is False and not quick else 0
            elapsed = time.monotonic() - start
            if popup >= 2:
                self.close_popup(claim)
                popup, gone, start = 0, 0, time.monotonic()      # 關完視窗重新計時，再看紅點
                continue
            if self.present(img, "det_levelup"):            # 升級動畫：只等待，不按任何鍵（動畫時間不算在逾時內，但最多等 8 秒）
                gone, lv = 0, lv or time.monotonic()
                if time.monotonic() - lv <= 8:
                    start = time.monotonic()
                    self.nap()
                    continue
            if gone >= 2 and elapsed >= self.T["popup_grace"]:
                self.say(f"{label}：依據：紅點連續兩張消失")
                return OK, label
            if elapsed > self.T["claim"]:
                self.snap("claim_unsure", img, button=hit.name)
                self.say(f"{label}：{why or '紅點未消失'}")
                return UNSURE, f"{label}按了「快速收取」，但" + ("看不出紅點有沒有消失" if why else "按鈕還亮著" if quick else "紅點還在")
            self.nap()

    def do_detective(self):
        self.do_step(Step("det_track", "page_det_track", skip_if="page_det_track"))
        self.game.sleep(self.T["settle"])
        done, notes, states = set(), [], []
        unknown = set()                                 # 有紅點看不出來（非 16:9 版面）：結果一定是「請看一下」
        for _ in range(len(TAB)):                       # 每頁最多一次，所以最多三輪，不會無限迴圈
            dots = self.stable_dots("page_det_track")
            unknown.update(self.dot_unknown)
            todo = [k for k in TAB if k in dots and k not in done]
            if not todo:
                break
            page = todo[0]
            done.add(page)
            self.status(f"偵探行令：{page}")
            self.select_tab(page)
            self.game.sleep(self.T["settle"])
            st, note = self.quick_claim(page)
            if st == OK:
                self.gain(note)
            else:
                notes.append(note)
            states.append(st)
        dots = self.stable_dots("page_det_track")
        unknown.update(self.dot_unknown)
        # 最後確認：三個分頁都沒紅點，「快速收取」也不亮，前面的「已領到」才有第二個依據
        if any(k in dots for k in TAB):
            states.append(UNSURE)
            notes.append("領完之後還看得到紅點")
        elif self.quick_lit(self.look()):
            states.append(UNSURE)
            notes.append("沒有紅點，但「快速收取」還是亮的")
        if "log" in dots:                              # 行錄放最後（紀事領完會升級）
            self.do_step(Step("det_tasks", "page_det_tasks", skip_if="page_det_tasks"))
            self.game.sleep(self.T["settle"])
            st, note = self.quick_claim("log")
            if st == OK:
                self.gain(note)
            else:
                notes.append(note)
            states.append(st)
        elif "chronicle" in dots and not any(k in dots for k in TAB):
            states.append(UNSURE)
            what = "分頁的紅點看不出來" if self.dot_unknown_keys & set(TAB) else "三個分頁都沒有紅點"
            notes.append(f"紀事圖示還有紅點，但{what}，沒有按")
        if unknown:
            states.append(UNSURE)
            notes.append("有紅點看不出來")
        if not states:
            return DONE, "沒有紅點，沒有可以領的"
        got = [f"已領到{'、'.join(self.got)}的獎勵"] if self.got else []
        return (UNSURE if UNSURE in states else OK), "；".join(got + notes)

    # ---- 城中漫遊與使用消耗品 ----
    def stable(self, marker, fn):
        """頁面標記（marker）亮度正常時呼叫 fn(img) 找東西，連續兩張數量相同才算。
        頁面一直被蓋住或變暗就整個停止，不按鍵。"""
        end, last, bad = time.monotonic() + self.T["observe"], None, None
        while True:
            img = self.look()
            if not self.normal(img, marker):
                bad, last = bad or time.monotonic(), None
                if time.monotonic() - bad > self.T["unknown_screen"]:
                    self.snap("page_covered", img)
                    raise FlowStop(f"{zh(marker)}被蓋住或變暗，沒有按任何鍵")
                end = time.monotonic() + self.T["observe"]
                self.nap()
                continue
            bad = None
            cur = fn(img)
            if last is not None and len(cur) == len(last):
                return cur
            last = cur
            if time.monotonic() > end:
                return cur
            self.nap()

    def wait_none(self, name, marker):
        """點完之後：頁面正常、而且畫面上一個 name 都沒有，連續兩張才回 True；超過 timeout.claim 回 False。"""
        score, run, start = self.cfg["match"]["score"], 0, time.monotonic()
        while True:
            img = self.look()
            run = run + 1 if self.normal(img, marker) and self.eyes.find(img, name, score) is None else 0
            elapsed = time.monotonic() - start
            if run >= 2 and elapsed >= self.T["popup_grace"]:
                return True
            if elapsed > self.T["claim"]:
                return False
            self.nap()

    def consume_open(self, img):
        """「使用任意1個消耗品」那一列同一列上的「前往」（有＝未完成；完成後是「領取」，領完是打勾）。
        不看亮暗：滑鼠停在那一列時整列會變亮（2026-12-23 實機）。「前往」只拿來看，永遠是禁點。"""
        score = self.cfg["match"]["score"]
        row = self.eyes.find(img, "roam_row_consume", score)
        if row is None:
            return []
        mid = row.rect[1] + row.rect[3] / 2
        return [h for h in self.eyes.find_all(img, "forbid_roam_goto", score)
                if abs(h.rect[1] + h.rect[3] / 2 - mid) <= ROW_DY]

    def find_consume(self):
        """找未完成的使用消耗品列；畫面上沒有就往下捲清單，直到找到、確定已完成、到底或捲滿次數。"""
        last, moved, stuck, self.list_why = None, False, 0, None    # list_why：看不出有沒有這一列的原因
        self.row_done = False                                   # 親眼看到這一列、而且已完成
        for i in range(SCROLL_TRIES + 1):
            todo = self.stable("page_roam", self.consume_open)
            img = self.last_img
            if todo:
                return todo
            box = self.eyes.list_box(img, LIST_TEXT)
            if box is None:
                self.say(self.eyes.why)
                self.list_why = "看不準清單的位置"
                return []
            x0, y0, x1, y1 = box
            row = self.eyes.find(img, "roam_row_consume", self.cfg["match"]["score"])
            if row is not None and row.rect[1] <= y1 - 75:          # 整列都看得到卻沒有「前往」：已完成
                self.row_done = True
                return []
            now = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
            if last is not None and now.shape == last.shape and cv2.matchTemplate(now, last, cv2.TM_CCOEFF_NORMED)[0, 0] > 0.9:
                stuck += 1
                if moved:                                       # 捲得動、後來不動了：到底
                    return []
                if stuck >= 2:                                  # 從頭到尾沒動過：可能是遊戲沒收到滾輪，不能當作到底
                    self.list_why = "清單捲不動"
                    return []
            elif last is not None:
                moved = True
            if i == SCROLL_TRIES:
                self.list_why = f"清單捲了 {SCROLL_TRIES} 次還沒到底"
                return []
            last = now
            try:
                self.game.scroll_list(random.randint(*SCROLL_NOTCHES))
            except (DangerScreen, MouseMoved) as e:
                raise FlowStop(str(e)) from e
            except DailyError as e:
                raise ItemFailed(str(e)) from e
            self.game.sleep(self.T["settle"])
        return []

    def wait_detail_change(self, before):
        """仍在消耗品頁、右側詳情和點之前明顯不同，連續兩張才回 True。"""
        run, end, told = 0, time.monotonic() + self.T["page"], False
        while True:
            img = self.look()
            diff = self.eyes.detail_diff(before, img) if self.normal(img, "page_consume") else 0.0
            if diff is None:                                    # 看不出來：當作沒改變
                if not told:
                    self.say(f"詳情有沒有改變看不出來：{self.eyes.why}")
                    told = True
                diff = 0.0
            run = run + 1 if diff > daily_vision.DETAIL_CHANGED else 0
            if run >= 2:
                return True
            if time.monotonic() > end:
                return False
            self.nap()

    def read_detail(self):
        """消耗品頁詳情的（截圖, 名稱區, 數量區）。頁面正常、沒有視窗、連續兩張一致才回傳，否則 None。"""
        end, last = time.monotonic() + self.T["page"], None
        while True:
            img = self.look()
            cur = None
            if self.normal(img, "page_consume") and not self.eyes.dialog(img):
                name = self.eyes.detail_region(img, daily_vision.NAME_ROI)
                count = self.eyes.detail_region(img, daily_vision.COUNT_ROI)
                if name is not None and count is not None:
                    cur = (img, name, count)
            if (cur and last and abs(cur[1] - last[1]).mean() <= daily_vision.DETAIL_CHANGED
                    and abs(cur[2] - last[2]).mean() <= daily_vision.COUNT_STABLE):
                return cur
            last = cur
            if time.monotonic() > end:
                return None
            self.nap()

    def wait_used(self, before, art):
        """數量少了才回 True：同一物品看數量區有沒有變；換成別的物品時，原本那格的圖案要從清單上消失。"""
        end = time.monotonic() + self.T["claim"]
        while True:
            now = self.read_detail()
            if now is not None:
                if abs(now[1] - before[1]).mean() <= daily_vision.DETAIL_CHANGED:
                    if abs(now[2] - before[2]).mean() > daily_vision.COUNT_CHANGED:
                        return True
                elif not self.eyes.has_art(now[0], art):
                    return True
            if time.monotonic() > end:
                return False
            self.nap()

    def wait_window(self, *kinds):
        """連續兩張看到指定的消耗品視窗（其中一種）才回 True。"""
        run, end = 0, time.monotonic() + self.T["page"]
        while True:
            run = run + 1 if self.eyes.consume_window(self.look()) in kinds else 0
            if run >= 2:
                return True
            if time.monotonic() > end:
                return False
            self.nap()

    def wait_consume_page(self, stop_on_window=False):
        """連續兩張回到消耗品頁回 True。stop_on_window：連續兩張看到確認窗就不再等。"""
        page, window, end = 0, 0, time.monotonic() + self.T["page"]
        while True:
            img = self.look()
            dialog = self.eyes.dialog(img) or self.eyes.consume_window(img) is not None
            page = page + 1 if not dialog and self.normal(img, "page_consume") else 0
            window = window + 1 if dialog else 0
            if page >= 2:
                return True
            if (stop_on_window and window >= 2) or time.monotonic() > end:
                return False
            self.nap()

    def close_consume_window(self):
        """回到消耗品頁；視窗還開著就按一次 Esc（等於取消）。回不去就整個停止。"""
        if self.wait_consume_page(stop_on_window=True):
            return
        self.esc()
        if not self.wait_consume_page():
            self.snap("consume_stuck", self.last_img)
            raise FlowStop("使用消耗品的視窗按了一次 Esc 後沒有回到消耗品頁，整個停止")

    def use_item(self, use):
        """按「使用」、選角色視窗按「確定」（預設選好的角色），血量已滿再按一次提示的「確定」。
        每個按鈕最多一次。回傳 (None 或沒做完的原因, 可不可以換下一個)。"""
        score = self.cfg["match"]["score"]
        self.click(use)
        self.game.sleep(self.T["settle"])
        if not self.wait_window("pick", "buff"):
            self.snap("consume_pick_unknown", self.last_img)
            if self.present(self.last_img, "page_consume"):      # 根本沒跳視窗：可能已經用掉，不換下一個
                return "按了「使用」卻沒有出現視窗", False
            return self.press_odd(self.last_img) or ("視窗認不出來，或「確定」是灰的，沒有使用", True)
        self.snap("consume_pick", self.last_img)
        ok = self.eyes.find(self.last_img, "consume_pick_ok", score)
        if ok is None or not ok.lit:
            return "視窗的「確定」看不清楚，沒有按，沒有使用", True
        try:                                                        # 點擊被拒也要照樣走 Esc 關視窗
            self.click(ok)
        except ItemFailed as e:
            return f"視窗的「確定」沒有按出去（{e}），沒有使用", False
        self.game.sleep(self.T["settle"])
        if self.wait_window("hpfull"):
            self.snap("consume_hpfull", self.last_img)
            full = self.eyes.find(self.last_img, "consume_hpfull_ok", score)
            if full is None or not full.lit:
                return "血量已滿提示的「確定」看不清楚，沒有按", False
            try:
                self.click(full)
            except ItemFailed as e:
                return f"血量已滿提示的「確定」沒有按出去（{e}）", False
            self.game.sleep(self.T["settle"])
        elif self.eyes.dialog(self.last_img) and self.eyes.consume_window(self.last_img) is None:
            return self.press_odd(self.last_img) or ("按「確定」後又跳出沒看過的視窗，沒有按", False)
        return None, False

    def press_odd(self, img):
        """沒看過的視窗：經驗本或 DeepSeek 說可以才按「確定」，最多連續 ODD_TRIES 個視窗。
        回傳和 use_item 一樣；一個都沒按就回 None。"""
        pressed = False
        for _ in range(ODD_TRIES):
            if getattr(self.game, "ratio_unsure", None):            # 版面沒把握就不知道暱稱在哪：不問也不按
                break
            hit = self.odd.decide(img)
            stop = getattr(self.game, "stop", None)
            if stop is not None and stop.is_set():                  # 等 DeepSeek 的時候按了停止
                raise Stopped
            if hit is None:
                break
            seen = daily_odd.gray(img)
            self.snap("consume_odd", img)
            self.eyes.odd_ok = (hit.name, seen)
            try:
                self.click(hit)
            except ItemFailed as e:
                return f"沒看過的視窗：「確定」沒有按出去（{e}）", False
            finally:
                self.eyes.odd_ok = None
            pressed = True
            self.game.sleep(self.T["settle"])
            if self.wait_window("hpfull"):
                full = self.eyes.find(self.last_img, "consume_hpfull_ok", self.cfg["match"]["score"])
                if full is None or not full.lit:
                    return "血量已滿提示的「確定」看不清楚，沒有按", False
                try:
                    self.click(full)
                except ItemFailed as e:
                    return f"血量已滿提示的「確定」沒有按出去（{e}）", False
                self.game.sleep(self.T["settle"])
                return None, False
            img = self.last_img
            self.snap("consume_odd_after", img)
            if (not self.eyes.dialog(img) or self.eyes.consume_window(img) is not None
                    or daily_odd.same(seen, daily_odd.gray(img))):  # 視窗關了，或還是同一個視窗（用完不會自己關）
                return None, False
        return ("沒看過的視窗沒有處理完", False) if pressed else None

    def do_consume(self):
        """城中漫遊有未完成的使用消耗品任務 -> 背包任意挑一個綠底消耗品（隨機）用掉一個。結束時停在消耗品頁。"""
        if self.consume_handled:
            return SKIPPED, "這一輪已經處理過"
        self.game.sleep(self.T["settle"])
        todo = self.find_consume()
        self.snap("consume_roam", self.last_img)
        if not todo:
            if self.list_why:
                return UNSURE, f"{self.list_why}，沒找到「使用任意1個消耗品」這個任務，沒有使用任何東西"
            return DONE, "這個任務已經完成了，不用再用" if self.row_done else "清單上沒有這個任務，不用做"
        self.consume_handled = True
        self.esc()                                                  # 城中漫遊 -> Esc 選單
        self.asked.clear()
        if not self.wait_marker("page_menu", self.T["page"]):
            raise ItemFailed("按 Esc 後沒有回到主選單")
        self.do_step(Step("menu_bag", "bag_tab_consume"))
        self.game.sleep(self.T["settle"])
        self.do_step(Step("bag_tab_consume", "page_consume", skip_if="page_consume"))
        self.game.sleep(self.T["settle"])
        score = self.cfg["match"]["score"]
        cells = self.stable("page_consume", self.eyes.green_cells)
        self.snap("consume_bag", self.last_img)
        if not cells:
            if self.eyes.why:
                self.say(self.eyes.why)
                return UNSURE, "看不準背包格子的位置，沒有使用任何東西"
            return FAIL, "任務還沒完成，但背包裡沒看到綠底的消耗品，沒有使用任何東西"
        tried = []
        for r, c, rect in random.sample(cells, len(cells)):         # 順序隨機；不能用的（例如沒人倒下時的復活道具）換下一個
            title = f"第 {r + 1} 列第 {c + 1} 個綠底消耗品"
            state, note, again = self.try_item(title, rect)
            if not again:
                return state, "；".join(tried + [note])
            tried.append(note)
            self.say(note)
        return UNSURE, "；".join(tried)

    def try_item(self, title, rect):
        """選一個綠底消耗品用掉。回傳 (狀態, 說明, 可不可以換下一個)：確定「確定」沒按過才可以換。"""
        score = self.cfg["match"]["score"]
        self.say(f"點{title}")
        self.odd.open = []
        before = self.look()
        self.click(daily_vision.Hit("green_cell", rect, 1.0, True))
        self.game.sleep(self.T["settle"])
        if not self.wait_detail_change(before):
            self.snap("consume_not_selected", self.last_img)
            raise ItemFailed("沒選到：點了格子之後右側詳情沒有改變，不往下做")
        self.snap("consume_selected", self.last_img)
        if not daily_vision.PRESS_USE:
            return SKIPPED, f"已選好{title}，按『使用』之後的畫面還沒看過，這一步先不按", False
        before = self.read_detail()
        if before is None:
            return UNSURE, f"已選好{title}，但數量看不清楚，沒有按「使用」", False
        use = self.eyes.find(before[0], "consume_use", score)
        if use is None or not use.lit:
            return UNSURE, f"已選好{title}，但找不到亮的「使用」，沒有按", False
        art = daily_vision.cell_art(before[0], rect)
        self.eyes.consume_dialog = True                              # 到回到消耗品頁為止，取消／確定窗不算危險
        try:
            problem, again = self.use_item(use)
            self.close_consume_window()
        finally:
            self.eyes.consume_dialog = False
        used = problem is None and self.wait_used(before, art)
        self.odd.finish(used)
        self.snap("consume_done", self.last_img)
        if problem:
            if again:                                                # 數量確定沒變才可以換下一個（只能用掉一個）
                now = self.read_detail()
                again = (now is not None and abs(now[1] - before[1]).mean() <= daily_vision.DETAIL_CHANGED
                         and abs(now[2] - before[2]).mean() <= daily_vision.COUNT_STABLE)
            return UNSURE, f"{title}：{problem}", again
        if used:
            return OK, f"已經用掉 1 個（{title}）", False
        return UNSURE, f"{title}：按了確定，但看不出數量有沒有減少，不會再按", False

    def roam_maybe(self, img):
        """分數在 ask_score 以上卻沒被當成可領的按鈕（真實截圖上沒得領時最高只有 0.66）。DeepSeek 明確說不是的不算。"""
        out = []
        for name, title in (("roam_claim", "「領取」"), ("roam_gift_ready", "禮物格")):
            if any(self.asked.get((h.name, h.rect[0] // 24, h.rect[1] // 24)) not in ("no", "other") for h in self.eyes.find_all(img, name)):
                out.append(title)
        return out

    def do_roam(self):
        """城中漫遊：按一次「領取」全部可領列一起領；左側禮物格點一次全部檔位一起領。"""
        score = self.cfg["match"]["score"]
        self.game.sleep(self.T["settle"])
        states, notes = [], []
        self.snap("roam_enter", self.look())

        count, gone = 0, False
        while count < ROAM_TRIES and not gone:
            hits = self.stable("page_roam", lambda img: self.lit_many(img, "roam_claim"))
            if not hits:
                break
            self.snap("roam_claim_before", self.last_img)
            self.say("點 roam_claim（城中漫遊「領取」，可領的一次全領）")
            self.click(hits[0])
            count += 1
            if self.first_claim:
                self.nap()
                self.snap("first_claim_after", self.look(), button=hits[0].name)
                raise FirstClaimDone(Claim("城中漫遊領取", "roam_claim"), hits[0].name)
            gone = self.wait_none("roam_claim", "page_roam")
            if gone:
                self.gain("清單「領取」")
            self.snap("roam_claim_after", self.last_img)
        if count:
            states.append(OK if gone else UNSURE)
            self.say(f"清單「領取」按了 {count} 次")
            notes.append("已領到清單的獎勵" if gone else "按了清單的「領取」，但按鈕還在，看不出有沒有領完")
            self.game.sleep(self.T["settle"])

        claim, count, gone, popup = Claim("城中漫遊禮物格", "roam_gift_ready"), 0, False, False
        while count < ROAM_TRIES and not gone:
            hits = self.stable("page_roam", lambda img: self.eyes.find_all(img, "roam_gift_ready", score))
            if not hits:
                break
            best = max(hits, key=lambda h: h.score)
            self.snap("roam_gift_before", self.last_img)
            self.say("點 roam_gift_ready（進度禮物格，達到的檔位一次全領）")
            self.click(best)
            count += 1
            if self.first_claim:
                self.nap()
                self.snap("first_claim_after", self.look(), button=best.name)
                raise FirstClaimDone(claim, best.name)
            if self.wait_marker("popup_reward", self.T["claim"]):
                popup = True
                self.snap("roam_gift_popup", self.last_img)
                self.close_popup(claim)
            gone = self.wait_none("roam_gift_ready", "page_roam")
            self.snap("roam_gift_after", self.last_img)
        if count:
            states.append(OK if gone and popup else UNSURE)
            self.say(f"禮物格點了 {count} 次")
            notes.append("已領到進度禮物" if gone and popup else "點了進度禮物，禮物格變暗了，但沒看到「已獲得」" if gone else "點了進度禮物，但還亮著，看不出有沒有領完")

        if ("consume" in self.keys and not self.consume_handled and "roam_row_consume" in self.eyes.names()
                and self.stable("page_roam", self.consume_open)):
            self.say("領完後才出現使用消耗品任務")
            self.snap("roam_consume_appeared", self.last_img)
            self.extra = ("領完後才出現使用消耗品任務，這一輪不回頭做，下次可以補做",)
            notes += self.extra
        maybe = [] if UNSURE in states else self.stable("page_roam", self.roam_maybe)     # 領完也再看一次，當第二個依據
        if maybe:
            self.snap("roam_maybe", self.last_img)
            return UNSURE, "；".join([f"看到很像可以領的{'、'.join(maybe)}，但把握不夠，沒有按"] + notes)
        if not states:
            return DONE, "；".join(["沒有可以領的獎勵"] + notes)
        return (UNSURE if UNSURE in states else OK), "；".join(notes)

    in_page, got = False, ()        # 這一項是否已進到頁面、已經領到什麼（中途出錯或停止時寫結果用）

    def gain(self, what):
        if what not in self.got:
            self.got = (*self.got, what)

    def enter(self, item):
        """從主選單點進這一項的頁面。上一項做完直接停在主選單、卻沒走通時，退回大世界重新開選單再走一次（只重走這一次）。"""
        for again in (self.at_menu, False):
            self.at_menu = False
            try:
                self.open_menu()
                for step in item.steps:
                    self.do_step(step)
                return
            except ItemFailed as e:
                if not again or isinstance(e, MenuClosed):          # Esc 已經補按過，不再疊加
                    raise
                self.say(f"{item.title}：從主選單直接進入沒成功（{e}），退回大世界重來一次")
                self.go_home()

    def run_item(self, item):
        self.status(f"{item.title}：進入頁面")
        self.asked.clear()
        if item.phase == "consume" and "roam_row_consume" not in self.eyes.names():
            return Result(item.key, item.title, MISSING, "缺圖片範本，沒有做：roam_row_consume")
        try:
            if not (item.stay and self.present(self.look(), item.stay)):
                self.enter(item)
            self.in_page = True
            outs = []
            if item.phase == "assist":
                outs.append(self.do_assist())
            elif item.phase == "detective":
                outs.append(self.do_detective())
            elif item.phase == "consume":
                outs.append(self.do_consume())
            elif item.phase == "roam":
                outs.append(self.do_roam())
            for claim in item.claims:
                self.status(f"{item.title}：{claim.label}")
                outs.append(self.do_claim(claim))
                if outs[-1][0] == OK:
                    self.gain(claim.label)
        except ItemFailed as e:
            if self.got:                                            # 前面已經領到，後面才出錯：不寫成整項失敗
                return Result(item.key, item.title, UNSURE, f"已領到{'、'.join(self.got)}，之後出錯：{e}")
            if self.pressed:
                return Result(item.key, item.title, UNSURE, f"按了{self.pressed}之後出錯：{e}")
            return Result(item.key, item.title, FAIL, str(e))
        if item.phase:
            return Result(item.key, item.title, outs[0][0], outs[0][1])
        states = [s for s, _ in outs]
        status = (UNSURE if UNSURE in states else OK if OK in states else COOL if COOL in states else DONE)
        return Result(item.key, item.title, status, "；".join(n for _, n in outs))

    # ---- 看不出結果時回頭再看一次（只看，不按領取） ----
    def relook(self, item, res):
        """退出去、重新進同一頁看現在的樣子。看得出來就照實寫；還是看不出來就說發生了什麼，請使用者自己看。"""
        unsure = Result(item.key, item.title, UNSURE, f"{res.note}，{LOOK}")
        if self.first_claim:
            return unsure
        self.say(f"{item.title}：{res.note}。回頭再看一次，只看不按")
        self.pending, self.looking = res, True
        try:
            self.at_menu = self.go_home(menu_ok=True)
            self.asked.clear()
            self.enter(item)
            self.game.sleep(self.T["settle"])
            seen = self.view(item)
            self.snap("relook", self.last_img, item=item.key)
        except ItemFailed as e:
            self.say(f"回頭看沒成功：{e}")
            seen = None
        finally:
            self.looking = False
        self.pending = None
        if seen is None:
            return unsure
        if seen[0] == UNSURE:
            unsure.note = f"{res.note}；回頭再看，{seen[1]}，{LOOK}"
            return unsure
        return Result(item.key, item.title, seen[0], "；".join([seen[1], *self.extra]))

    def view(self, item):
        """只看現在的頁面，回傳 (狀態, 白話)；看不出來回 None。剛剛按過、現在確定沒得領了＝領到了。"""
        def gone(done, got):
            return (OK, got + "（回頭再看確認的）") if self.pressed else (DONE, done)

        if item.claims:
            claim = item.claims[0]
            state, _ = self.idle_state(claim)
            if state == "lit":
                return UNSURE, ("還有可以領的" if self.got else "按鈕還亮著，看起來沒領到") if self.pressed else "按鈕是亮的，但這次沒有按"
            if state is None:
                return None
            return gone("", WORDS[claim.button][OK]) if self.pressed else (state, self.idle_words(claim, state))
        if item.phase == "assist":
            text, _, empty = self.assist_state()
            if text:
                return UNSURE, "還看得到「協助完成，可領取獎勵」"
            return gone("" if self.pressed else self.assist_words(), "有領到，但沒有按一鍵協助") if empty else None
        if item.phase == "detective":
            self.do_step(Step("det_track", "page_det_track", skip_if="page_det_track"))
            self.game.sleep(self.T["settle"])
            dots = self.stable_dots("page_det_track")
            if self.dot_unknown or not dots and self.quick_lit(self.look()):
                return None
            return (UNSURE, "還看得到紅點") if dots else gone("沒有紅點，沒有可以領的", "已領到獎勵")
        if item.phase == "consume":
            if self.find_consume():
                return UNSURE, "任務還沒完成"
            return gone("這個任務已經完成了，不用再用", "已經用掉 1 個，任務完成了") if self.row_done else None
        if (self.stable("page_roam", lambda img: self.lit_many(img, "roam_claim")) or self.stable("page_roam", self.roam_maybe)):
            return UNSURE, "還看得到像是可以領的按鈕"
        return gone("沒有可以領的獎勵", "已領到獎勵")

    # ---- 主流程 ----
    def run(self, keys):
        """實機：依序做 keys 裡的項目，回傳 Report。共同範本不齊就丟 TemplatesMissing（不執行）。"""
        common, per = check_templates(self.eyes.names(), keys)
        hard = [n for n in common if n not in SOFT_COMMON]
        if hard:
            raise TemplatesMissing("共同範本不齊，不執行實機模式。缺：" + "、".join(common))
        lack = [n for n in ("danger_buy", "danger_gacha", "danger_paid") if n not in self.eyes.names()]
        if lack:
            self.say("提醒：危險畫面範本缺 " + "、".join(lack) + "，這些畫面（購買確認、抽卡、付費貨幣）目前只能靠通用的取消／確定確認窗偵測")
        self.first_claim = bool(common)
        if self.first_claim:
            self.say("缺 " + "、".join(common) + "：第一次領取模式，只會領一次，領完就停在原畫面")
        report = Report()
        key = None
        self.keys, self.consume_handled, self.at_menu = set(keys), False, False
        try:
            self.go_home()
            order = ordered(keys)
            todo = [k for k in order if not per[k]]                     # 真的會跑的項目（缺範本的不算下一項）
            for key in order:
                item = BY_KEY[key]
                self.in_page, self.got, self.pressed, self.pending = False, (), "", None
                self.weak, self.extra = False, ()
                if per[key]:
                    res = Result(key, item.title, MISSING, "缺圖片範本，沒有做：" + "、".join(per[key]))
                else:
                    res = self.run_item(item)
                    if res.status == UNSURE:
                        res = self.relook(item, res)
                    if res.status != MISSING or "缺圖片範本" not in res.note:      # 缺哪個範本要留檔名
                        res.note = plain(res.note)
                self.say(f"{res.title}：{res.status} {res.note}")
                report.results.append(res)
                self.emit("result", res)
                if not per[key]:
                    nxt = next(iter(todo[todo.index(key) + 1:]), None)
                    stay = BY_KEY[nxt].stay if nxt else None
                    if stay and res.status not in (FAIL, UNSURE) and self.present(self.look(), stay):
                        continue                                    # 還停在同一頁：直接接著做
                    # 後面還有項目就停在主選單直接進下一項；做完、失敗或看不出結果才退回大世界
                    self.at_menu = self.go_home(menu_ok=nxt is not None and res.status not in (FAIL, UNSURE))
                    self.game.sleep(random.uniform(*self.cfg["delay"]["between_items"]))
        except FirstClaimDone as e:
            res = Result(key, TITLES[key], UNSURE, f"按了一次{zh(e.button)}，還認不出領到的畫面，{LOOK}")
            report.results.append(res)
            self.emit("result", res)
            report.stopped = str(e)
            self.say(f"整個停止：{e}")
        except FlowStop as e:
            report.stopped = plain(str(e))
            self.interrupted(report, key, str(e))
            self.say(f"整個停止：{e}")
        except Stopped:
            self.interrupted(report, key, "按了停止")
            self.say("結果摘要：\n" + report.text())
            raise
        self.say("結果摘要：\n" + report.text())
        return report

    def interrupted(self, report, key, why):
        """整個停止時，進行中（還沒有結果）的項目在摘要補一筆：進到頁面了寫「請看一下」，還沒進去寫「失敗」。"""
        if key is not None and all(r.key != key for r in report.results):
            got = f"已領到{'、'.join(self.got)}，" if self.got else ""
            if self.pending is not None:                            # 回頭再看的途中停止：原本的結果照寫
                got = f"{self.pending.note}；"
            inside = self.in_page or self.pending is not None
            res = Result(key, TITLES[key], UNSURE if inside else FAIL, plain(f"{got}中途停止：{why}") + (f"，{LOOK}" if inside else ""))
            report.results.append(res)
            self.emit("result", res)

    # ---- 模擬模式：零輸入，只看 ----
    def watch(self, keys):
        """持續辨識目前畫面（自己翻頁），畫面或可點目標改變時記錄「看到 X，會點 Y」，直到停止。"""
        names = watch_names(keys)
        have = self.eyes.names()
        absent = [n for n in names if n not in have]
        self.say("模擬模式：只看不按，請自己在遊戲裡翻頁" + (f"（缺範本：{'、'.join(absent)}）" if absent else ""))
        last, score = None, self.cfg["match"]["score"]
        while True:
            while not self.game.ready():
                self.game.sleep(0.3)
            img = self.game.grab()
            note = getattr(self.game, "ratio_unsure", None) or getattr(self.game, "ratio_note", None)
            if note != self.ratio_said:                       # 非 16:9：用哪一種版面，或認不出來
                self.ratio_said = note
                if note:
                    self.say(note)
            danger = self.eyes.danger(img)
            seen, will = [], []
            for n in names:
                h = self.eyes.find(img, n)
                if h is None:
                    continue
                seen.append(n)
                if n in CLICKABLE and h.lit:
                    will.append(n if h.score >= score else f"{n}（分數 {h.score:.2f}，實機要先問 DeepSeek）")
            sig = (danger, tuple(seen), tuple(will))
            if sig != last:
                last = sig
                self.status("模擬：" + ("、".join(seen) or "沒有認得的標記"))
                warn = f"【危險畫面 {danger}，實機會立刻停止】" if danger else ""
                self.say(f"{warn}看到 {'、'.join(seen) or '（沒有認得的標記）'}，會點 {'、'.join(will) or '（沒有）'}")
            self.nap()
