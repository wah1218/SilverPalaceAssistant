"""商店拿不定主意時問 DeepSeek；有火漆印章時每次都問，因為印章效果以遊戲當下顯示的文字為準。

只送牌局內容的文字和四格商品的裁切圖，不送整張截圖、UID、金鑰。答案必須是列出的選項而且買得起，否則當作沒回答，照本機的結果走。
"""
import base64
import json
import re
import threading

import cv2

import sc_eyes  # noqa: F401  先設好 import 路徑
import sc_rivals
import settings as coffee_settings          # 金鑰和連線設定照咖啡工坊的讀法
from sc_score import DATA, INFORMANTS, base_value

REROLL = "換一批"
# 蓋完的樣子看過、程式會用的印章，和效果文字裡一定要有的字（DeepSeek 看圖抄回來的，不符就不買）
SEALS = {"溢流": "加倍", "趨光": "月牙", "結晶": "雪花", "振翅": "羽毛", "生息": "薔薇", "衰變": "摧毀", "嬗變": "混沌"}
TIMEOUT = 26.0                              # 要看圖（印章、沒看過的畫面）時最多等幾秒；2026-12-22 的 30 次裡 28 次在 26 秒內
TIMEOUT_TEXT = 18.0                         # 只有文字時最多等幾秒
GOODS = (440, 282, 1492, 704)               # 四格商品的範圍：x0, y0, x1, y1
PLACES = ("左上", "右上", "左下", "右下")

SYSTEM = """你是紙牌遊戲《紅藤祕弈》的商店顧問。玩法類似 Balatro（小丑牌），名詞不同。你的工作是在商店裡從列出的選項中選一個，讓這一局最有機會打贏全部輪次。

【計分】一手的分數 = 傳聞 × 可信度（無條件捨去小數）。
計算順序：牌型的基礎傳聞和可信度 → 計分的牌由左到右，加上牌點和牌上的印記、附魔，再套用每位知情者的單張效果 → 各知情者由上到下套用整手效果和附魔。
所以加法效果要排在乘法效果前面才划算；加可信度在傳聞高時更值錢，反過來也一樣。
牌點：2~10 照數字，J、Q、K 各 10，A 是 11。人物牌指 J、Q、K。
花色有四種：薔薇、羽毛、雪花、月牙。很多效果只對指定花色有效，請先看清楚效果寫的是哪一種。

【牌型，由大到小】族中秘聞（同花順）、四家族（四條）、三二互證（葫蘆）、同族（同花）、連環（順子）、三方（三條）、雙發（兩對）、成對（一對）、散證（高牌）。
「包含」某牌型是指較大的牌型裡也含有它，例如三二互證包含三方和成對，族中秘聞包含同族和連環。
一般只有組成牌型的牌會計分；有特別效果時例外。

【流程】每輪要在有限的出牌次數內累積到目標分；棄牌可以換新牌。過關後進商店。目標分每輪增加，打完最後一輪就贏。
【線索（錢）】每次過關得到線索。固定給幾則、剩餘的出牌和棄牌給幾則、有沒有利息，每位對手不同，一律看題目裡「線索規則」那一行。
【對手】每位對手有自己的角色條件，會改變牌組、手牌數、出牌次數、知情者格數或線索，看題目裡「對手」和「牌組」那兩行；牌組裡沒有的牌（例如沒有 J、Q、K）就不要為它買東西。
【商品】知情者：持續有效的被動效果，格數有限。拉格：永久提升一種牌型的等級。火漆印章：一次性，用來強化、改變或摧毀牌組裡的牌。
印章的效果每次可能不同，一律以附圖上的文字為準，不要用你記得的內容。附圖是商店的四格商品：左上、右上、左下、右下。選項裡的「畫面上的說明」是文字辨識讀出來的，常漏掉彩色的字（尤其是花色名稱），和附圖不同時以附圖為準。附圖也看不清楚時，不要買它。

【怎麼判斷】
1. 先看下一輪的目標分和目前能打的分數：已經遠遠夠用時，優先考慮後面幾輪的成長和利息；快不夠時優先立刻變強。
2. 本機試算的「提升」是用幾百手模擬牌算的，知情者和拉格以它為主要依據；它沒有算進去的因素（之後的配合、花色是否集中、成長速度、利息）由你補上。
3. 改花色的印章：只有在打法靠同族，或持有指定該花色的知情者時才值得，並且要改成最有利的那種花色。
4. 加印記或附魔的印章：優先給最常打出、會計分的高點數牌。摧毀牌的印章：用來去掉最用不到的低點數或花色不合的牌。
   混沌印記會讓牌失去點數和花色，不再算人物牌，也湊不成成對、三方、同族，不要蓋在人物牌或常用來組牌型的牌上。
5. 已經是最後一輪之前的商店時，線索留著沒有用。知情者已滿、線索又超過利息上限（或沒有利息）時，優先升級最常打出的牌型，或換一批找它的拉格。
6. 選項寫「現在不能買」的不要選，請從其他選項裡挑最好的。
7. 「經驗」是過去實際對局的紀錄，標「推測」的樣本很少，只能參考，和這一局的試算衝突時以試算為準。
8. 沒有明顯值得買的就選「不買」，不要為了花錢而買。
9. 一次把這間店想買的都說完：choice 是第一個，also 是接下來的（總價要付得起，也可以用「換一批」當最後一個）。程式會照順序做，不會再問一次。

【回答格式】只回一個 JSON 物件，不要有其他文字：
{"choice": 選項編號（整數，必須是列出的編號）, "target": "若選印章，寫要用在哪幾張牌以及原因；不是印章就寫空字串", "effect": "若選印章或知情者，照抄附圖上它的效果文字；否則空字串", "also": [買完第一個之後，這間店還要接著做的選項編號，依順序；沒有就空陣列], "confidence": 0 到 1 的小數, "reason": "40 字以內的理由"}"""


def describe(player, clues, slots, items, notes, reroll=None):
    """把目前狀況寫成文字；選項 0 是不買。"""
    rival, effects = getattr(player, "rival", sc_rivals.FIRST), player.stage.get("effects", [])
    lines = [f"第 {player.round} 輪剛過關，全部 {player.rounds} 輪。",
             "接下來各輪的目標分：" + ("、".join(map(str, player.targets[player.round:])) or "不明"),
             f"對手：{rival}，角色條件：{sc_rivals.get(rival)['rule']}",
             "這一關的效果：" + ("；".join(effects) or "沒有讀到"),
             "線索規則：" + sc_rivals.clue_rule(rival, any("線索" in e for e in effects) or player.stage.get("endless", True)),
             f"目前線索：{clues}", "", f"【持有的知情者】{len(player.informants)}/{slots}，由上到下："]
    for i in player.informants:
        info = INFORMANTS.get(i.name, {})
        lines.append(f"- {i.name}：{player.texts.get(i.name) or info.get('text', '效果不明')}"
                     + (f"；目前累積 {i.stack:g}" if "stack" in info else "") + (f"；附魔 {i.enchant}" if i.enchant else "") + ("；宿命（不能賣）" if i.fixed else ""))
    if not player.informants:
        lines.append("- 沒有")
    lines += ["", "【各牌型目前等級】"]
    for h in DATA["hands"]:
        lv = player.levels.get(h, 1)
        c, m = base_value(h, lv)
        lines.append(f"- {h}：{lv} 級，基礎 {c} × {m}")
    lines += ["", "【牌組】" + sc_rivals.deck_rule(rival) + (f"，已改動：{'；'.join(player.deck_changes)}" if player.deck_changes else "，沒有改動過"),
              "", "【這一局買過的東西】" + ("；".join(player.history) or "還沒買過"), "", "【經驗】" + (player.lessons or "還沒有"), "", f"【本機試算】{notes[0]}", "", "【選項】", "0. 不買"]
    kinds = {"informant": "知情者", "lager": "拉格", "seal": "火漆印章", "unknown": "沒有資料的商品"}
    for n, it in enumerate(items, 1):
        note = next((x for x in notes[1:] if x.startswith(it.name or "（讀不出名稱）")), "")
        lines.append(f"{n}. （{PLACES[it.cell]}）[{kinds[it.kind]}] {it.name or '（讀不出名稱）'}，價格 {it.price or '讀不到'}"
                     + (f"，附魔 {it.enchant}" if it.enchant else "") + ("，宿命（買了就不能賣）" if it.fate or it.enchant == "宿命" else "") + f"。畫面上的說明：{it.text or '讀不到'}"
                     + (f"。本機試算：{note.split('：')[-1]}" if it.kind in ("informant", "lager") else "。本機無法試算")
                     + ("。現在不能買（這種印章程式還不會用，或手上已有一枚）" if it.kind == "seal" and (it.name not in SEALS or player.seals) else "。買不起" if it.price > clues else "。知情者已滿，不能買" if it.kind == "informant" and len(player.informants) >= slots else ""))
    if reroll is not None:
        lines.append(f"{len(items) + 1}. 換一批商品，花 {reroll} 線索（同一間店每換一次貴 1）")
    return "\n".join(lines)


def allowed(it, clues, owned, slots):
    """這個商品能不能當成有效答案。"""
    if it.kind == "seal" and it.name not in SEALS:
        return False
    return bool(it.name) and 0 < it.price <= clues and it.kind != "unknown" and not (it.kind == "informant" and owned >= slots)


def within(seconds, do):
    """最多等這麼久，超過就丟 TimeoutError。連線套件的逾時是「多久沒收到資料」，總時間可能更長。"""
    box = {}

    def run():
        try:
            box["ok"] = do()
        except Exception as e:
            box["error"] = e
    job = threading.Thread(target=run, daemon=True)
    job.start()
    job.join(seconds)
    if job.is_alive():
        raise TimeoutError
    if "error" in box:
        raise box["error"]
    return box["ok"]


class Advisor:
    def __init__(self, say, client=None):
        self.late = False                       # 上一次問有沒有等到答案
        self.say, self.client, self.cfg = say, client, coffee_settings.DEFAULTS["deepseek"]
        if client is None:
            key = coffee_settings.read_key()
            if not key:
                say("沒有 DeepSeek 金鑰，商店只用本機判斷")
                return
            from openai import OpenAI
            self.client = OpenAI(api_key=key, base_url=self.cfg["base_url"], timeout=TIMEOUT, max_retries=0)

    def odd(self, system, question, img):
        """突發情況用：整張畫面塗掉個人資訊、縮小後傳出去。"""
        return self.ask(question, img, system, None)

    def ask(self, question, img=None, system=SYSTEM, area=GOODS):
        """回傳答案 dict 或 None。錯誤只記種類，避免訊息夾帶金鑰。area：只傳這一塊；None 是整張。
        所有圖都從這裡出去，一律先塗掉 UID、頭像、稱號、暱稱；不確定遮不遮得到就不問。"""
        self.late = False
        if self.client is None:
            return None
        content = [{"type": "text", "text": question}]
        if img is not None:
            low = min(sc_eyes.NAME_BOX[3], area[1]) if area else sc_eyes.NAME_BOX[3]
            safe = sc_eyes.private(img, low)
            if safe is None:
                self.say("畫面有黑邊或比例不對，不確定個人資訊遮不遮得到，不傳給 DeepSeek")
                return None
            safe = cv2.resize(safe, (1280, 720) if area is None else (1920, 1080), interpolation=cv2.INTER_AREA)
            safe = sc_eyes.private(safe, low)                 # 縮小時邊界會混到一點原圖，再塗一次
            if safe is None:
                return None
            x0, y0, x1, y1 = area or (0, 0, 1280, 720)
            png = base64.b64encode(cv2.imencode(".png", safe[y0:y1, x0:x1])[1]).decode()
            content.append({"type": "image_url", "image_url": {"url": "data:image/png;base64," + png}})
        try:
            r = within(TIMEOUT_TEXT if img is None else TIMEOUT, lambda: self.client.chat.completions.create(
                model=self.cfg["model"], response_format={"type": "json_object"},
                messages=[{"role": "system", "content": system}, {"role": "user", "content": content}]))
            d = json.loads(r.choices[0].message.content)
            return d if isinstance(d, dict) else None
        except Exception as e:
            self.late = True
            self.say(f"DeepSeek 沒有回答（{type(e).__name__}），照本機的結果")
            return None

    def choose(self, player, clues, slots, items, notes, img=None, reroll=None):
        """回傳 (商品或 None, 答案)；沒有合格的答案時第二個是 None。"""
        question = describe(player, clues, slots, items, notes, reroll)
        d = self.ask(question, img if any(it.kind in ("seal", "unknown") for it in items) else None)      # 只有要看印章效果時才傳圖
        n = (d or {}).get("choice")
        if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= len(items) + (reroll is not None):
            return None, None
        if n == len(items) + 1:
            self.say(f"DeepSeek 選：換一批（{str(d.get('reason', ''))[:120]}）", question=question, answer=d)
            return REROLL, d
        it = items[n - 1] if n else None
        if it and it.kind == "seal" and it.name in SEALS and SEALS[it.name] not in str(d.get("effect", "")):
            self.say(f"DeepSeek 抄回的「{it.name}」效果和已知的不同，不採用：{str(d.get('effect', ''))[:60]}")
            return None, None
        if it and (not allowed(it, clues, len(player.informants), slots) or it.kind == "seal" and player.seals):
            self.say(f"DeepSeek 選了不能買的「{items[n - 1].name}」，不採用")
            return None, None
        more = d.get("also") if n and isinstance(d.get("also"), list) else []
        d["plan"] = [REROLL if k == len(items) + 1 else items[k - 1].name for k in more
                     if isinstance(k, int) and not isinstance(k, bool) and k != n and (1 <= k <= len(items) or k == len(items) + 1 and reroll is not None)]
        self.say(f"DeepSeek 選：{'，再'.join([items[n - 1].name if n else '不買', *d['plan']])}（{str(d.get('reason', ''))[:120]}）", question=question, answer=d)
        return (items[n - 1] if n else None), d


AHEAD = 1.5                                 # 目前能打的分是之後最高目標的幾倍，就算遠遠夠用
SUITS = ("趨光", "結晶", "振翅", "生息")


def should_ask(items, gains, player=None, power=0, way=""):
    """要不要問 DeepSeek。gains 是每則線索換到的提升，由大到小；power、way 是目前大約能打幾分、靠哪種打法。
    分數已經遠遠夠用就照本機的結果；有用得上的印章、或前兩名差不多時才問。沒資料的商品問了也不能買，不為它問。"""
    left = player.targets[player.round:] if player else []
    if left and power >= AHEAD * max(left):
        return False
    suited = player is None or way == "同族" or any(re.search("薔薇|羽毛|雪花|月牙|花色|同族", INFORMANTS.get(i.name, {}).get("text", "")) for i in player.informants)
    if any(i.kind == "seal" and i.name in SEALS and (suited or i.name not in SUITS) for i in items) and not (player and player.seals):
        return True
    return len(gains) >= 2 and gains[1] > 0.6 * gains[0]