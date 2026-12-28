"""設定：預設值、讀寫 config.yaml、DeepSeek 金鑰讀取。"""
import copy
import os
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "config.yaml"
KEY_FILE = HERE.parent / ".cache" / "deepseek_key.txt"

# 兩個數字的清單是 [最小, 最大]，單位秒；每次在範圍內隨機取值。各項說明見 README.md。
DEFAULTS = {
    "rounds": 1,
    "until_low": False,          # True = 不限局數，做到空閒行程不夠領獎為止
    "dry_run": True,
    "auto_travel": True,         # 不在咖啡機前時，從大世界自己走過去（Esc → 城中動向 → 萬能事務 → 咖啡工坊 → 快速移動 → 往前走）
    "busy_first": False,         # 電腦很忙時優先執行：做咖啡期間，把自己這個程式的優先權調到「高於一般」
    "theme": "dark",
    "ui_scale": 1.0,             # 介面大小（文字和元件一起縮放，1 = 100%）
    "unfolded": {"status": True, "delay": False, "click": False, "match": False, "gauge": False, "timeout": False},     # 哪幾塊是展開的（status 是主頁的執行狀況）
    "window": {"title": "SilverPalace  ", "process": "SilverPalaceClient-Win64-Shipping.exe"},
    "stamina_cost": 2,           # 領一份獎勵要用的空閒行程（開局不用）
    "rechallenge_min": 100,      # 領獎下限：領獎前空閒行程不到這個數字就不領。只管領獎，不影響打幾局
    "delay": {
        "before_click": [0.03, 0.09],
        "click_hold": [0.04, 0.09],
        "after_click": [0.04, 0.11],
        "before_key": [0.05, 0.12],
        "key_hold": [0.04, 0.09],
        "mouse_move": [0.08, 0.18],
        "between_rounds": [1.5, 3.5],
        "min_gap": 0.14,          # 人類下限：兩次輸入（點擊、按鍵）的間隔至少這麼久，設定再小也不會更快
    },
    "click_radius": [0.0, 0.6],
    "match": {"icon_score": 0.35, "icon_margin": 0.12, "cell_score": 0.75, "screen_score": 0.75, "mark_brightness": 100},
    "gauge": {"latency_ms": 45, "margin_px": 6, "cooldown": [0.12, 0.25], "aim": "inner"},
    "timeout": {"step_change": 2.5, "page_stuck": 3.0, "unknown_screen": 10.0, "start_game": 20.0, "f_prompt": 10.0, "settle": 30.0, "walk": 15.0},
    "deepseek": {"enabled": True, "model": "deepseek-flash", "base_url": "https://api.deepseek.com", "timeout": 6.0},
}


class ConfigError(Exception):
    pass


def _merge(base, extra, path=""):
    """把 extra 疊到 base 上；型別不符或不認得的鍵直接報錯，避免設定打錯卻默默失效。"""
    for k, v in (extra or {}).items():
        where = f"{path}{k}"
        if k not in base:
            raise ConfigError(f"config.yaml 有不認得的設定：{where}")
        cur = base[k]
        if isinstance(cur, dict):
            if not isinstance(v, dict):
                raise ConfigError(f"{where} 應該是一組設定")
            _merge(cur, v, where + ".")
        elif isinstance(cur, list):
            ok = isinstance(v, list) and len(v) == 2 and all(isinstance(n, (int, float)) and not isinstance(n, bool) for n in v)
            if not ok or not 0 <= v[0] <= v[1]:
                raise ConfigError(f"{where} 應該是 [最小, 最大]，而且最小不能大於最大")
            base[k] = [float(n) for n in v]
        elif isinstance(cur, bool) or isinstance(cur, str):
            if not isinstance(v, type(cur)):
                raise ConfigError(f"{where} 的型別不對")
            base[k] = v
        else:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
                raise ConfigError(f"{where} 應該是不小於 0 的數字")
            base[k] = type(cur)(v)
    return base


def load(path=CONFIG):
    cfg = copy.deepcopy(DEFAULTS)
    if Path(path).exists():
        try:
            data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            raise ConfigError(f"config.yaml 格式錯誤：{e}") from e
        if data is not None and not isinstance(data, dict):
            raise ConfigError("config.yaml 格式錯誤")
        _merge(cfg, data)
    return cfg


def save(cfg, path=CONFIG):
    text = "# 咖啡工坊設定。可以在介面上改，也可以直接改這個檔；說明見 README.md。\n"
    text += yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False)
    tmp = Path(path).with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def read_key():
    """先讀環境變數，再讀金鑰檔。回傳值只能交給 API 用戶端，不可印出或寫進紀錄。"""
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key and KEY_FILE.exists():
        key = KEY_FILE.read_text(encoding="utf-8-sig").strip()
    return key
