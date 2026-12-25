"""每日領獎的設定：預設值、讀寫 config.yaml、延遲下限。

沿用咖啡工坊 settings 的嚴格檢查（不認得的鍵、型別不符一律報錯）與 DeepSeek 金鑰讀取。
"""
import copy
import math
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
COFFEE = HERE.parent / "coffee"
if str(COFFEE) not in sys.path:
    sys.path.insert(0, str(COFFEE))                # 重用咖啡的 game / vision / theme；每日領獎自己的模組一律 daily_ 開頭

from settings import ConfigError, _merge, read_key  # noqa: E402,F401  （咖啡的 settings）

CONFIG = HERE / "config.yaml"
# 執行順序。roam（城中漫遊）固定最後：其他日常做完，它才有最多東西可領。順序要和 daily_flow.ITEMS 一樣
ITEM_KEYS = ("estate", "assist", "mail", "signin", "detective", "consume", "roam")

# 兩個數字的清單是 [最小, 最大]，單位秒；每次在範圍內隨機取值。
DEFAULTS = {
    "items": {"estate": True, "assist": True, "mail": True, "signin": True, "detective": True, "consume": True, "roam": True},
    "dry_run": True,
    "assist_again": False,       # 協助報告上的「一鍵協助」：按下後的畫面還沒人看過，預設關閉（關閉時維持禁點）
    "theme": "dark",
    "ui_scale": 1.15,
    "window": {"title": "SilverPalace  ", "process": "SilverPalaceClient-Win64-Shipping.exe"},
    "delay": {
        "before_click": [0.15, 0.45],
        "click_hold": [0.05, 0.12],
        "after_click": [0.4, 0.9],
        "before_key": [0.15, 0.4],
        "key_hold": [0.05, 0.11],
        "mouse_move": [0.2, 0.5],
        "between_items": [0.8, 2.0],
        "min_gap": 0.35,
    },
    "click_radius": [0.0, 0.6],
    "match": {"score": 0.82, "ask_score": 0.70, "color_dist": 20.0},
    "frame_interval": 0.5,
    "timeout": {"page": 6.0, "page_slow": 25.0, "claim": 6.0, "popup_grace": 1.5, "observe": 3.0, "popup_close": 5.0,
                "unknown_screen": 12.0, "esc_wait": 2.5, "settle": 0.8},
    "limit": {"esc": 6},
    "deepseek": {"enabled": True, "model": "deepseek-flash", "base_url": "https://api.deepseek.com", "timeout": 6.0},
}

# 人類下限（寫死在程式，設定檔改不掉）：(最小值的下限, 最大值的下限)；min_gap 是單一數字
FLOORS = {
    "before_click": (0.08, 0.20), "click_hold": (0.03, 0.06), "after_click": (0.20, 0.40),
    "mouse_move": (0.12, 0.30), "before_key": (0.08, 0.20), "key_hold": (0.03, 0.06),
    "between_items": (0.50, 1.00), "min_gap": 0.25,
}
FRAME_FLOOR = 0.2
# 延遲的上限（寫死）：設定檔打錯一個零（例如 click_hold 10 秒）也不會讓流程卡死或按住不放
CEILINGS = {
    "before_click": (1.0, 2.0), "click_hold": (0.15, 0.3), "after_click": (3.0, 5.0),
    "mouse_move": (1.0, 2.0), "before_key": (1.0, 2.0), "key_hold": (0.15, 0.3),
    "between_items": (10.0, 20.0), "min_gap": 3.0,
}


def clamp_delays(cfg):
    """把低於人類下限的延遲拉回下限（就地修改），回傳被改過的項目名稱。"""
    changed, d = [], cfg["delay"]
    for k, floor in FLOORS.items():
        v = d[k]
        if isinstance(floor, tuple):
            ceil = CEILINGS[k]
            new = [min(max(v[0], floor[0]), ceil[0]), min(max(v[1], floor[1]), ceil[1])]
            new[1] = max(new[0], new[1])
        else:
            new = min(max(v, floor), CEILINGS[k])
        if new != v:
            d[k], changed = new, changed + [k]
    return changed


# 安全值的硬性上下限（寫死在程式；設定檔超界就拉回邊界並記錄）。(路徑, 下限, 上限)
LIMITS = (
    (("match", "score"), 0.75, 0.98),
    (("match", "ask_score"), 0.55, 0.96),            # 另外一定要低於 score（見 load）
    (("match", "color_dist"), 5.0, 40.0),
    (("frame_interval",), FRAME_FLOOR, 0.5),         # 不得大於 0.5：截圖太稀疏會看不到短暫的畫面
    (("limit", "esc"), 1, 10),
    (("timeout", "page"), 1.0, 60.0), (("timeout", "page_slow"), 5.0, 120.0), (("timeout", "claim"), 1.0, 60.0),
    (("timeout", "popup_grace"), 0.5, 10.0), (("timeout", "observe"), 0.5, 30.0), (("timeout", "popup_close"), 1.0, 30.0),
    (("timeout", "unknown_screen"), 2.0, 60.0), (("timeout", "esc_wait"), 0.5, 10.0), (("timeout", "settle"), 0.2, 10.0),
)
NOTES = []                       # 最近一次 load 的提醒（被拉回的值、被忽略的鍵），給介面與紀錄顯示
GUI_KEYS = ("items", "dry_run", "theme", "ui_scale")   # 介面會存的鍵；其餘（時間、門檻……）一律保留檔案裡手改的值


def _fix_nonfinite(cur, default, path, notes):
    """inf／nan 不是合法的數值：換回預設值並記錄。"""
    if isinstance(cur, dict) and isinstance(default, dict):
        for k in cur:
            if k in default:
                cur[k] = _fix_nonfinite(cur[k], default[k], path + (k,), notes)
    elif isinstance(cur, list) and isinstance(default, list) and len(cur) == len(default):
        return [_fix_nonfinite(c, d, path, notes) for c, d in zip(cur, default)]
    elif isinstance(cur, float) and not math.isfinite(cur):
        notes.append("設定 " + ".".join(path) + f" = {cur} 不是有效數字，改用預設值 {default}")
        return default
    return cur


def _clamp_limits(cfg, notes):
    for path, lo, hi in LIMITS:
        d = cfg
        for k in path[:-1]:
            d = d[k]
        v = d[path[-1]]
        if path == ("match", "ask_score"):
            hi = min(hi, cfg["match"]["score"] - 0.02)          # ask_score 一定要低於 score
        new = min(max(v, lo), hi)
        if new != v:
            d[path[-1]] = new
            notes.append("設定 " + ".".join(path) + f" = {v} 超出安全範圍 [{lo}, {hi}]，改用 {new}")


def load(path=None, notes=None):
    """讀 config.yaml；沒有檔案就用預設值（dry_run 預設開）。介面上改過的設定都在檔案裡，下次打開維持一樣。
    超出安全範圍的數值拉回邊界，並記在 NOTES（與 notes 參數）。"""
    global NOTES
    path = Path(path or CONFIG)
    cfg, found = copy.deepcopy(DEFAULTS), []
    if path.exists():
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            raise ConfigError(f"config.yaml 格式錯誤：{e}") from e
        if data is not None and not isinstance(data, dict):
            raise ConfigError("config.yaml 格式錯誤")
        _merge(cfg, data)
    if cfg["theme"] not in ("dark", "light"):
        raise ConfigError("theme 只能是 dark 或 light")
    if not 0 <= cfg["click_radius"][1] <= 1:
        raise ConfigError("click_radius 要在 0 到 1 之間")
    for k in list(cfg):
        cfg[k] = _fix_nonfinite(cfg[k], DEFAULTS[k], (k,), found)
    _clamp_limits(cfg, found)
    clamp_delays(cfg)
    NOTES = found
    if notes is not None:
        notes.extend(found)
    return cfg


def save(cfg, path=None, keys=GUI_KEYS):
    """只寫介面管理的鍵（GUI_KEYS 與 deepseek.enabled），其餘保留檔案裡原本的內容（先讀回合併，不蓋掉手改值）。"""
    path = Path(path or CONFIG)
    data = {}
    if path.exists():
        try:
            old = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:                      # 語法錯誤：拒絕存檔，不覆寫使用者正在改的檔
            raise ConfigError(f"config.yaml 有語法錯誤，沒有存檔（請先修好再改設定）：{e}") from e
        if old is not None and not isinstance(old, dict):
            raise ConfigError("config.yaml 格式不對，沒有存檔")
        data = dict(old or {})
    for k in keys:
        data[k] = copy.deepcopy(cfg[k])
    ds = data.get("deepseek")                            # DeepSeek 只合併寫 enabled，其餘手改值保留
    ds = dict(ds) if isinstance(ds, dict) else {}
    ds["enabled"] = cfg["deepseek"]["enabled"]
    data["deepseek"] = ds
    text = "# 每日領獎設定。可以在介面上改，也可以直接改這個檔（按「開始」時會重新讀取）；說明見 README.md。\n"
    text += yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
