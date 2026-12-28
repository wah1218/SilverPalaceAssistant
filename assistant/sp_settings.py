"""總介面自己的設定（外觀、大小、視窗位置、摺疊、上次停在哪一頁……）與 DeepSeek 金鑰。

各功能的設定仍放在各自的資料夾：coffee\\config.yaml、daily\\config.yaml。這裡只引用，不搬。
資料夾位置全部集中在這個檔，之後要搬到別台電腦時只需要看這裡。
"""
import copy
import math
import os
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
COFFEE, DAILY, DODGE = ROOT / "coffee", ROOT / "daily", ROOT / "dodge"
CONFIG = HERE / "config.yaml"
for _p in (DAILY, COFFEE):                      # 各功能的模組名稱不同，可以放在同一個程式裡引用
    if str(_p) not in sys.path:
        sys.path.append(str(_p))

SCALE_MIN, SCALE_MAX = 0.1, 5.0
FADE_MIN, FADE_MAX = 5, 600
CARD_MIN, CARD_MAX = 3, 600
HOLD_MIN, HOLD_MAX = 3, 120


def _source():
    """分享版附的更新來源（make_share 寫的）。自己在用的這份沒有這個檔，就是空白、不檢查。"""
    try:
        return (HERE / "update_from.txt").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


DEFAULTS = {
    "theme": "dark",
    "ui_scale": 1.0,
    "page": "coffee",                           # 上次停在哪一頁
    "groups": {},                               # 左邊清單的自由分類（見 sp_groups.arrange）；空的 = 沒改過，用預設
    "groups_prep": False,                       # 舊設定裡的「開發中」已經收起來過了沒（只做一次）
    "scarlet_moved": False,                     # 紅藤秘弈做好了：從收起來的「開發中」移到看得到的地方過了沒（只做一次）
    "unfolded": {},                             # {"coffee.status": True, ...}；沒有記錄的用各頁自己的預設
    "scroll": {},                               # 每一頁捲到哪裡（100% 大小時的像素）
    "window": [],                               # [左, 上, 寬, 高]；空的 = 還沒開過
    "maximized": False,
    "key_shown": False,                         # DeepSeek 金鑰是顯示還是隱藏
    "animate": True,                            # 轉場動畫
    "notify": True,                             # 跑完、停住或需要使用者處理時，跳出提示視窗
    "sound": True,                              # 提示視窗出現時的提示音
    "last": [],                                 # 最近一次執行的結果：[功能代號, 時間, 一句話]；看過就清掉
    "fade": True,                               # 跑完的結果字過一會自己消失（日誌裡還找得到）
    "fade_after": 25,                           # 幾秒後消失
    "card": True,                               # 跑完的提示視窗過一會自己收起；停住、需要處理的不會
    "card_after": 10,                           # 幾秒後收起
    "hold_on": True,                            # 使用者動滑鼠或鍵盤時，先停手讓給他
    "hold_secs": 10,                            # 停手幾秒後繼續
    "month_card": True,                         # 進遊戲跳出月卡的領取畫面時，先幫忙領（見 sp_card）
    "hold_seen": False,                         # 上面這件事的介紹看過了沒
    "floor_sync": False,                        # 咖啡工坊和紅藤秘弈的領獎下限用同一個數字
    "tips_seen": {},                            # 每一頁第一次的小提醒看過了沒：{"coffee": True}
    "warm": {},                                 # 按開始到第一次操作實際花幾秒：{"coffee": 9.2}，越跑越準
    "welcomed": False,                          # 第一次開啟的導覽（怎麼用、桌面圖示、API Key）看過了沒
    "groups_seen": False,                       # 自由分類的介紹看過了沒
    "start_asked": False,                       # 第一次按開始時，「直接開始／先模擬看看」問過了沒
    "update_from": _source(),                   # 更新來源：GitHub 倉庫（帳號/名稱）或資料夾；空的 = 不檢查
    "update_skip": {},                          # {"app": "1.1.0"}：剛退回的版本，打開時不再主動問
    "update_later": {},                         # {"app": "1.1.0"}：按過「之後再說」的版本，改用左下角的小提示，不再跳視窗
    "update_known": {},                         # 上次查到的新版本，下次打開不用等查完就能提示
    "seen_version": {},                         # {"app": "1.0.0"}：哪一版的「新增了什麼」看過了
    "auto_on": {},                              # 一鍵自動化：{"coffee": False}，沒寫的 = 要跑
    "auto_sub": {},                             # 一鍵自動化的小項：{"daily.mail": False}，沒寫的 = 跟著各自頁面的設定
    "auto_tell": {},                            # 一鍵自動化的每種通知：{"each": True}，沒寫的 = 用 features/auto.py 的預設
    "auto_ask": True,                           # 開始前先列出這次會跑哪些
    "auto_restore": True,                       # 遊戲縮到最小時自動叫回來
    "auto_seen": False,                         # 第一次開始前的通知說明看過了沒
    "auto_left": [],                            # 上次停在哪一項：[功能代號, 時間]；空的 = 有跑完
    "auto_placed": False,                       # 改過分類的人：一鍵自動化放進「自動化」那一類過了沒（只做一次）
    "dodge_press": False,                       # 輔助閃避：False = 只偵測
}


def _ok(key, v):
    number = lambda n: isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n)
    if key == "theme":
        return v in ("dark", "light", "gray")
    if key == "ui_scale":
        return number(v) and SCALE_MIN <= v <= SCALE_MAX
    if key == "fade_after":
        return number(v) and FADE_MIN <= v <= FADE_MAX
    if key == "card_after":
        return number(v) and CARD_MIN <= v <= CARD_MAX
    if key == "hold_secs":
        return number(v) and HOLD_MIN <= v <= HOLD_MAX
    if key in ("update_skip", "update_later", "update_known", "seen_version"):
        return isinstance(v, dict) and all(isinstance(k, str) and isinstance(x, str) for k, x in v.items())
    if key in ("page", "update_from"):
        return isinstance(v, str)
    if key == "groups":
        return isinstance(v, dict)                  # 細節由 sp_groups.arrange 檢查
    if key in ("unfolded", "auto_on", "auto_sub", "auto_tell", "tips_seen"):
        return isinstance(v, dict) and all(isinstance(k, str) and isinstance(b, bool) for k, b in v.items())
    if key == "warm":
        return isinstance(v, dict) and all(isinstance(k, str) and number(n) and 0 < n < 600 for k, n in v.items())
    if key == "scroll":
        return isinstance(v, dict) and all(isinstance(k, str) and number(n) for k, n in v.items())
    if key == "auto_left":
        return isinstance(v, list) and (not v or len(v) == 2 and all(isinstance(x, str) for x in v))
    if key == "last":
        return isinstance(v, list) and (not v or len(v) == 3 and all(isinstance(x, str) for x in v))
    if key == "window":
        return isinstance(v, list) and (not v or len(v) == 4 and all(number(n) for n in v) and min(v[2:]) > 0)
    return isinstance(v, bool)


def load(path=None):
    """讀設定。這裡只有外觀類的設定，壞掉的項目直接用預設值，不擋住介面。"""
    path, cfg = Path(path or CONFIG), copy.deepcopy(DEFAULTS)
    if not path.exists():
        return _first_run(cfg)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, OSError, UnicodeDecodeError):
        data = None
    for k, v in (data if isinstance(data, dict) else {}).items():
        if k in cfg and _ok(k, v):
            cfg[k] = v
    if isinstance(data, dict) and "start_asked" not in data and cfg["welcomed"]:
        cfg["start_asked"] = True                   # 有這個詢問之前就在用的人：照他現在的設定，不問
    return cfg


def _first_run(cfg):
    """第一次開：外觀和大小沿用咖啡工坊現在的樣子。"""
    try:
        import settings
        old = settings.load()
    except Exception:
        return cfg
    for k in ("theme", "ui_scale"):
        if _ok(k, old[k]):
            cfg[k] = old[k]
    return cfg


def write(path, text):
    """先寫暫存檔再換過去，寫到一半斷電也不會弄壞原本的檔。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def save(cfg, path=None):
    write(path or CONFIG, "# Silver Palace Assistant 介面設定，由程式自動存檔。\n" + yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))


# ---- DeepSeek 金鑰：絕不能寫進紀錄，只有輸入框按「顯示」時才看得到 ----
def key_file():
    import settings
    return settings.KEY_FILE


def saved_key():
    try:
        return key_file().read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeDecodeError):
        return ""


def env_key():
    return os.environ.get("DEEPSEEK_API_KEY", "").strip()


def save_key(text):
    """存金鑰；空白或格式明顯不對就不動原本的檔。錯誤訊息不能帶出金鑰內容。"""
    key = text.strip()
    if not key:
        raise ValueError("欄位是空的，沒有更動原本的金鑰")
    if not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("金鑰裡有空白或中文，請重新貼上")
    write(key_file(), key)
    return key


def mask(text):
    """紀錄裡萬一出現金鑰，換成只剩末四碼。"""
    for key in {saved_key(), env_key()}:
        if len(key) >= 8:
            text = text.replace(key, f"（金鑰，{len(key)} 字，末四碼 {key[-4:]}）")
    return text
