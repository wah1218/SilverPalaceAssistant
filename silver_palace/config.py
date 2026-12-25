"""設定載入與嚴格驗證、金鑰讀取、輸出遮蔽（redact）。"""
import math
import os
import queue
import re
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import yaml


class ConfigError(Exception):
    pass


# ---------- 金鑰遮蔽：所有寫檔與印出的文字都要先經過 redact ----------
_SECRETS = []
KEY_ENV = {"deepseek": "DEEPSEEK_API_KEY", "qwen": "DASHSCOPE_API_KEY"}  # 供應商 -> 環境變數
KEY_FILE = Path(__file__).resolve().parent.parent / ".cache" / "deepseek_key.txt"     # 沒有環境變數時讀這個（使用者自己存的；程式只讀不寫）


def set_secrets(values):
    _SECRETS[:] = [v for v in values if v]


def redact(text):
    for s in _SECRETS:
        text = text.replace(s, "***")
    return text


_OUT = queue.SimpleQueue()
_pending = [0]
_out_lock = threading.Lock()
_writer = []


def _writer_loop():
    try:  # 在背景執行緒做，stdout 若卡住也不會拖住主執行緒
        sys.stdout.reconfigure(errors="replace")
    except BaseException:
        pass
    while True:
        s = _OUT.get()
        try:
            print(s, flush=True)
        except BaseException:  # stdout 壞了或被關閉也不影響程式
            pass
        with _out_lock:
            _pending[0] -= 1


def start_writer():
    with _out_lock:
        if _writer:
            return
        _writer.append(threading.Thread(target=_writer_loop, daemon=True, name="stdout-writer"))
    _writer[0].start()


def say(*parts):
    """非阻塞輸出：交給背景寫出執行緒，stdout 卡住或拋例外都不會拖住呼叫者。"""
    text = redact(" ".join(str(p) for p in parts))
    start_writer()
    with _out_lock:
        _pending[0] += 1
    _OUT.put(text)


def flush_output(timeout=0.5):
    """等待輸出送完，最多 timeout 秒；回傳是否還有未送出的（表示 stdout 卡住）。"""
    end = threading.Event()
    for _ in range(int(timeout / 0.01)):
        if _pending[0] <= 0:
            return False
        end.wait(0.01)
    return _pending[0] > 0


def clean_key(v):
    """去掉貼上時混進來的空白、換行、看不見的字元和前後引號。"""
    v = "".join(c for c in v if not c.isspace() and c not in "\ufeff\u200b\u200c\u200d\u2060")
    return v.strip("\"'“”‘’")


def key_note(v):
    """DeepSeek 金鑰的樣子對不對；只講長度，不透露內容。正常回 None。"""
    if re.fullmatch(r"sk-[0-9a-f]{32}", v):
        return None
    why = "像是貼了兩次" if v.count("sk-") > 1 else "開頭不是 sk-" if not v.startswith("sk-") else \
        f"長度 {len(v)}，通常是 35，可能少貼或多貼了字" if len(v) != 35 else "中間有不常見的字元"
    return f"DEEPSEEK_API_KEY 看起來不太對：{why}。請重新複製完整的金鑰再設定一次"


def read_keys(required=True, vision_provider="deepseek"):
    """從環境變數讀金鑰，DeepSeek 沒有時改讀 KEY_FILE；只要求實際會用到的供應商，缺少時（required）丟 ConfigError。
    回傳 {'vision':..., 'brain':...}。沒用到的金鑰若有設定，也一樣列入遮蔽。"""
    values = {p: clean_key(os.environ.get(env, "")) for p, env in KEY_ENV.items()}
    if not values["deepseek"]:
        try:
            raw = KEY_FILE.read_bytes()
            values["deepseek"] = clean_key(raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "ignore"))
        except OSError:
            pass
    set_secrets(values.values())
    used = {"vision": vision_provider, "brain": "deepseek"}
    keys = {k: values[p] for k, p in used.items()}
    missing = [KEY_ENV[p] for p in dict.fromkeys(used.values()) if not values[p]]
    if required and missing:
        raise ConfigError("缺少環境變數：" + "、".join(missing) + "（請自行在系統設定，不要寫進檔案）")
    return keys


# ---------- 欄位檢查器 ----------
def _num(lo, hi, integer=False):
    def check(path, v):
        try:
            ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
        except OverflowError:  # 超大整數
            ok = False
        if integer:
            ok = ok and isinstance(v, int)
        if not ok or not lo <= v <= hi:
            raise ConfigError(f"{path} 必須是{'整數' if integer else '數字'}，範圍 {lo}~{hi}，目前是 {v!r}")
        return v
    return check


def _bool(path, v):
    if not isinstance(v, bool):
        raise ConfigError(f"{path} 必須是布林 true/false（不接受字串或數字），目前是 {v!r}")
    return v


def _str(nonempty=False):
    def check(path, v):
        if not isinstance(v, str) or (nonempty and not v.strip()):
            raise ConfigError(f"{path} 必須是{'非空' if nonempty else ''}字串，目前是 {v!r}")
        return v
    return check


def _enum(*opts):
    def check(path, v):
        if v not in opts:
            raise ConfigError(f"{path} 必須是 {' / '.join(opts)} 其中之一，目前是 {v!r}")
        return v
    return check


def _dict(path, v):
    if not isinstance(v, dict):
        raise ConfigError(f"{path} 必須是對照表（可為 {{}}），目前是 {v!r}")
    return v


def _strlist(path, v):
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ConfigError(f"{path} 必須是字串清單，目前是 {v!r}")
    return v


def _range(lo, hi):
    """[最小, 最大] 兩個數字，各在 lo~hi 內，且最小<=最大。"""
    one = _num(lo, hi)

    def check(path, v):
        if not isinstance(v, list) or len(v) != 2:
            raise ConfigError(f"{path} 必須是 [最小, 最大] 兩個數字，目前是 {v!r}")
        a, b = one(path, v[0]), one(path, v[1])
        if a > b:
            raise ConfigError(f"{path} 的最小值不可大於最大值，目前是 {v!r}")
        return [a, b]
    return check


def _irange(lo, hi):
    """[最小, 最大] 兩個整數。"""
    one = _num(lo, hi, True)

    def check(path, v):
        if not isinstance(v, list) or len(v) != 2:
            raise ConfigError(f"{path} 必須是 [最小, 最大] 兩個整數，目前是 {v!r}")
        a, b = one(path, v[0]), one(path, v[1])
        if a > b:
            raise ConfigError(f"{path} 的最小值不可大於最大值，目前是 {v!r}")
        return [a, b]
    return check


def _hhmm(path, v):
    if isinstance(v, (bool, int, float)):  # YAML 會把沒加引號的 1:00 或 01:00 讀成整數（60 進位）
        raise ConfigError(f'{path} 必須是加引號的 "HH:MM" 字串（沒加引號的 1:00 會被 YAML 讀成整數 {v!r}），例如 "01:00"')
    if not isinstance(v, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
        raise ConfigError(f'{path} 必須是 "HH:MM" 字串（00:00~23:59），目前是 {v!r}')
    return v


def _timezone(path, v):
    try:
        from zoneinfo import ZoneInfo
        if not isinstance(v, str) or not v.strip():
            raise ValueError("空字串")
        ZoneInfo(v)
    except Exception as e:  # 找不到時區、名稱不合法、或缺 tzdata
        raise ConfigError(f"{path} 不是有效的時區名稱（需要已安裝 tzdata）：{v!r}（{type(e).__name__}）")
    return v


def _keymap(path, v):
    from .keymap import build_keymap  # 延遲 import：保持與 actions 的載入順序無關
    try:
        return build_keymap(v)
    except ValueError as e:
        raise ConfigError(str(e))


def _pos(path, v):
    """[x, y]，0~1000。"""
    one = _num(0, 1000)
    if not isinstance(v, list) or len(v) != 2:
        raise ConfigError(f"{path} 必須是 [x, y] 兩個數字（0~1000），目前是 {v!r}")
    return [one(path, v[0]), one(path, v[1])]


def _region(path, v):
    """[x1, y1, x2, y2]，0~1000，x1<=x2、y1<=y2。"""
    one = _num(0, 1000)
    if not isinstance(v, list) or len(v) != 4:
        raise ConfigError(f"{path} 必須是 [x1, y1, x2, y2] 四個數字（0~1000），目前是 {v!r}")
    r = [one(path, x) for x in v]
    if r[0] > r[2] or r[1] > r[3]:
        raise ConfigError(f"{path} 必須 x1<=x2 且 y1<=y2，目前是 {v!r}")
    return r

def _seed(path, v):
    if v is not None and (not isinstance(v, int) or isinstance(v, bool) or not 0 <= v < 2**63):
        raise ConfigError(f"{path} 必須是 null 或 0 以上的整數，目前是 {v!r}")
    return v


def _model(model, url, extra_body):
    return {"model": (model, _str(True)), "base_url": (url, _str(True)),
            "timeout_sec": (60, _num(1, 600)), "extra_body": (extra_body, _dict)}


# 結構：鍵 -> (預設值, 檢查器)，或巢狀 dict
SCHEMA = {
    "dry_run": (True, _bool),
    "window_title": ("白銀之城", _str(True)),
    "title_match": ("exact", _enum("exact", "contains")),
    "window_process": ("", _str()),
    "goal": ("看完劇情對話並探索", _str(True)),
    "capture_interval_sec": (1.0, _num(0.05, 600)),
    "diff_threshold": (1.5, _num(0, 255)),
    "resize_max_width": (1280, _num(64, 8192, True)),
    "resize_max_height": (720, _num(64, 8192, True)),
    "jpeg_quality": (80, _num(1, 100, True)),
    "max_steps": (0, _num(0, 10**9, True)),
    # 兩個模型都明確關閉思考模式（寫法各家不同）
    # 眼睛可切換供應商：load_config 會把選中的那組攤平成 cfg.vision.model 等欄位
    "vision": {
        "provider": ("deepseek", _enum("deepseek", "qwen")),
        "deepseek": _model("deepseek-flash", "https://api.deepseek.com", {"thinking": {"type": "disabled"}}),
        "qwen": _model("qwen3-vl-plus", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", {"enable_thinking": False}),
    },
    "brain": _model("deepseek-flash", "https://api.deepseek.com", {"thinking": {"type": "disabled"}}),
    "templates": {
        "enabled": (True, _bool),
        "match_threshold": (0.92, _num(0, 1)),
        "skip_vision_labels": ([], _strlist),
        "max_consecutive_hits": (3, _num(1, 10**6, True)),
        "max_count": (300, _num(1, 10**6, True)),
    },
    "screen_cache": {
        "enabled": (True, _bool),
        "max_distance": (10, _num(0, 256, True)),
        "max_block_diff": (1.5, _num(0, 255)),
        "max_count": (500, _num(1, 10**6, True)),
        "max_consecutive_hits": (3, _num(1, 10**6, True)),
    },
    "fast_lane": {"interval_sec": (0.1, _num(0.01, 10))},
    # 操作節奏像真人；enabled=false 時行為與原本完全相同
    "humanize": {
        "enabled": (True, _bool),
        "seed": (None, _seed),
        "mouse_move_ms": ([180, 650], _range(1, 60000)),
        "mouse_curve": ([0.03, 0.12], _range(0, 0.5)),
        "click_area": (0.6, _num(0.01, 1)),
        "click_hold_ms": ([60, 150], _range(1, 2000)),
        "key_tap_ms": ([50, 120], _range(1, 2000)),
        "duration_jitter": (0.15, _num(0, 0.9)),
        "move_look_chance": (0.3, _num(0, 1)),
        "move_look_dx": ([10, 60], _range(0, 500)),
        "move_look_dy": ([0, 15], _range(0, 500)),
        "action_gap_ms": ([150, 600], _range(0, 10000)),
        "idle_chance": (0.08, _num(0, 1)),
        "idle_ms": ([500, 3000], _range(0, 60000)),
        "persona": ("像好奇的新玩家：看到沒接過的任務、NPC、寶箱會想去看看；但 goal 優先。", _str()),
        # 追加的風險字（內建風險字不可移除，只能追加）
        "extra_risk_words": ([], _strlist),
        # 遊玩時段：玩一段隨機時長後休息，並避開安靜時段（不關遊戲）
        "schedule": {
            "enabled": (True, _bool),
            "play_hours": ([2, 4], _range(0.01, 24)),
            "rest_minutes": ([20, 60], _range(0, 1440)),
            "quiet_start": ("01:00", _hhmm),   # 必須加引號；start==end 表示不設安靜時段
            "quiet_end": ("05:00", _hhmm),
            "timezone": ("Asia/Taipei", _timezone),
        },
        # 偶爾失誤（只在安全的探索畫面、組內最前的 click／move）
        "mistakes": {
            "enabled": (True, _bool),
            "chance": (0.03, _num(0, 1)),
            "click_offset_px": ([6, 22], _range(1, 300)),
            "wrong_key_ms": ([80, 200], _range(1, 2000)),
            "fix_delay_ms": ([200, 500], _range(0, 5000)),
        },
        # 閱讀時間：看到沒讀過的文字先停一下再動作
        "reading": {
            "enabled": (True, _bool),
            "ms_per_char": ([120, 200], _range(0, 2000)),
            "min_ms": (600, _num(0, 60000)),
            "max_ms": (8000, _num(0, 60000)),
            "skip_chance": (0.15, _num(0, 1)),
            "skip_at": ([0.3, 0.7], _range(0, 1)),
            "recheck_diff": (12.0, _num(0, 255)),
        },
        # 路線變化（只在安全的探索畫面、組內最前的 move）
        "route": {
            "enabled": (True, _bool),
            "chance": (0.35, _num(0, 1)),
            "min_move_ms": (800, _num(1, 5000)),
            "side_ms": ([120, 400], _range(1, 5000)),
        },
        # 閒逛：偶爾看看四周或開地圖
        "stroll": {
            "enabled": (True, _bool),
            "chance": (0.05, _num(0, 1)),
            "cooldown_minutes": ([10, 20], _range(0, 1440)),
            "max_per_hour": (3, _num(0, 1000, True)),
            "look_count": ([2, 4], _irange(1, 20)),
            "look_dx": ([60, 250], _range(1, 500)),
            "look_pause_ms": ([400, 1200], _range(0, 10000)),
            "map_enabled": (True, _bool),
            "map_share": (0.3, _num(0, 1)),
            "map_ms": ([2000, 5000], _range(0, 60000)),
        },
        # 操作習慣養成：同一件事可按鍵也可點按鈕時，剛開始隨機選，之後依「有效」的成功次數慢慢固定成習慣
        "habits": {
            "enabled": (True, _bool),
            "formation_successes": (20, _num(1, 10**6, True)),  # 成功累積到這麼多次，偏好完全形成
            "habit_rate": (0.9, _num(0.5, 1)),                  # 習慣形成後選偏好方式的機率
            "fail_limit": (3, _num(1, 1000, True)),             # 某方式連續失敗這麼多次就暫時不選
        },
    },
    # 按鍵表（嚴格驗證；可只寫要改的）。程式內所有按鍵一律從這裡讀。
    "keymap": ({}, _keymap),
    # 游標：探索／戰鬥要按住 Alt 才有游標；劇情畫面移動滑鼠游標就出現
    "cursor": {
        "alt_screens": (["探索", "戰鬥"], _strlist),
        "alt_settle_ms": ([80, 180], _range(0, 5000)),
        "wiggle_screens": (["對話", "過場動畫"], _strlist),
        "wiggle_px": ([5, 20], _range(1, 200)),
        "wiggle_settle_ms": ([150, 350], _range(0, 5000)),
    },
    # 劇情畫面（screen 為「對話」或「過場動畫」）；座標為 0~1000
    "story": {
        "allow_skip": (False, _bool),
        "autoplay_enabled": (True, _bool),
        "continue_enabled": (True, _bool),
        "autoplay_pos": ([901, 71], _pos),
        "skip_pos": ([960, 71], _pos),
        "icon_tolerance": (25, _num(0, 500)),
        "subtitle_region": ([120, 700, 880, 1000], _region),
        "decor_region": ([780, 600, 1000, 1000], _region),
        "autoplay_stall_sec": (20, _num(1, 3600)),
    },
    # 跑圖調整：move 分段、移動後重新看畫面、點擊世界目標前先確認位置
    "travel": {
        "enabled": (True, _bool),
        "max_segment_ms": (1500, _num(100, 5000, True)),   # 一段 move 的時間上限（含 humanize 浮動後）
        "target_match": (0.75, _num(0, 1)),               # 目標比對（TM_CCOEFF_NORMED）分數門檻
        "search_margin": (1.0, _num(0, 5)),               # 搜尋範圍：框四周各多留這麼多倍框寬高
        "max_target_miss": (2, _num(1, 100, True)),       # 同一目標連續放棄這麼多次後請 brain 改用別的方式
    },
    # 小圖示學習：memory/icons.md（人可讀可手改）與 icons_unknown.md
    "icons": {
        "enabled": (True, _bool),
        "min_effective": (2, _num(1, 1000, True)),        # 同一圖示＋做法有效這麼多次就追加一行 notes
        "max_unknown": (200, _num(0, 10**6, True)),       # icons_unknown.md 最多列數
        "crop_max": (100, _num(0, 10**6, True)),          # icons_crops/ 最多張數
    },
    # 反射層：背景執行緒本地比對提示範本，不等雲端（購買、確認、禁止鍵、跳過劇情一律不在反射層做）
    "reflex": {
        "enabled": (True, _bool),
        "combat": (True, _bool),                             # false＝不接管戰鬥（只做探索）
        "interval_ms": (50, _num(10, 1000, True)),
        # 人的反應時間（化解、閃避、按提示鍵）：從截到提示算起，隨機；偶爾慢一點；不超過上限
        "reaction_ms": ([140, 260], _range(0, 1000)),
        "reaction_slow": (0.1, _num(0, 1)),
        "reaction_slow_ms": ([60, 160], _range(0, 1000)),
        "reaction_max_ms": (380, _num(0, 2000)),
        # 探索時持續走路、跟追蹤標記、判斷 F 提示（navigate.py、interact.py）
        "explore": {
            "enabled": (False, _bool),
            "license_sec": (10, _num(1, 60)),
            "enemy_hold_sec": (3, _num(0, 60)),
            "step_gap_sec": (0.2, _num(0.05, 10)),
            "near_m": (5, _num(1, 50)),
            "near_steps": (10, _num(1, 100, True)),
            "stuck_sec": (0.5, _num(0.2, 5)),
            "no_progress_sec": (25, _num(5, 600)),
            "gain_sec": (10, _num(3, 120)),              # 這麼久都沒有更接近目標：換一條路、重新看地圖
            "map": (True, _bool),                        # 開 M 地圖規劃路線（mapnav.py）
            "map_timeout_sec": (20, _num(3, 60)),        # 看地圖每次最多等幾秒
            "map_min_m": (40, _num(10, 1000)),           # 離目標比這近就不開地圖，直接看路走
            "fast_travel": (True, _bool),                # 能快速移動就用
            "fast_min_m": (120, _num(20, 5000)),         # 離目標比這近就不用快速移動
            "horse": (True, _bool),                      # 大路夠長時召喚馬
            "wall_sec": (15, _num(2, 120)),
            "walk_within_deg": (60, _num(5, 180)),
            "turn_speed": (90, _num(20, 300)),
            "turn_max_dps": (120, _num(20, 360)),         # 鏡頭每秒最多轉幾度（遊戲約 120）
            "overshoot_chance": (0.15, _num(0, 1)),       # 大轉彎偶爾轉過頭再修回來
            "overshoot_deg": ([3, 8], _range(0, 30)),
            "weave_deg": ([0, 5], _range(0, 20)),         # 走路時方向小幅左右偏
            "weave_sec": ([1.5, 4], _range(0.2, 30)),
            "glance_per_min": (0.8, _num(0, 10)),         # 平均每分鐘停手看一眼幾次（0＝不看）
            "glance_ms": ([300, 900], _range(0, 5000)),
            "glance_deg": ([12, 30], _range(0, 120)),
            "key_tap_ms": ([45, 110], _range(10, 500)),   # 跳躍等點按的按住時間
            "route_ahead_m": ([7, 11], _range(1, 30)),    # 跟路線時往前看幾公尺（每段重抽）
            "route_sway_m": (0.8, _num(0, 5)),            # 大路上每段隨機偏左右最多幾公尺
            "invert_x": (False, _bool),
            "interact": (True, _bool),
            "ask_timeout_sec": (4, _num(1, 30)),
            "ask_hold_sec": (1.5, _num(0, 10)),
            "path": (True, _bool),
            "path_sec": (0.7, _num(0.5, 60)),
            "path_wall_sec": (0.7, _num(0.2, 60)),
            "path_timeout_sec": (4, _num(1, 30)),
            "path_hold_sec": (2, _num(0, 10)),
        },
        "hint_region": ([150, 100, 850, 850], _region),      # 0~1000：提示搜尋區
        "hud_exclude": ([700, 850, 1000, 1000], _region),    # 右下角常駐說明：所有提示種類排除，也不學
        "bar_region": ([250, 0, 750, 200], _region),         # 血條搜尋區（另加 hint_region）；上方中間固定血條不當敵人位置
        "match_threshold": (0.82, _num(0.3, 1)),
        "strict_threshold": (0.88, _num(0.3, 1)),            # danger／parry／dodge：1 幀但門檻較高
        "confirm_frames": (2, _num(1, 20, True)),
        "gone_ms": (300, _num(0, 10000, True)),              # 消失這麼久再出現才算新的提示
        "min_interval_ms": ({"parry": 300, "dodge": 500, "danger": 500, "key": 500, "lock": 1000, "enemy_bar": 1000},
                            _dict),
        "learn_confirmations": (3, _num(1, 50, True)),
        "learn_ncc": (0.8, _num(0.3, 1)),
        "max_templates": (8, _num(1, 100, True)),
        "disable_misses": (3, _num(1, 100, True)),
        "combat_sec": (10, _num(1, 600)),                    # Qwen 說過戰鬥後，本地證據的有效秒數
        "hp_drop_points": (3, _num(1, 100)),
        "max_candidates": (30, _num(0, 10**4, True)),
        "sample_source_height": (1080, _num(100, 8192, True)),   # samples 圖檔裁自幾 p 的截圖
        "max_errors": (5, _num(1, 100, True)),
        "actions": {
            "stop_enemy": (True, _bool), "stop_danger": (True, _bool), "stop_interact": (True, _bool),
            "combat_attack": (True, _bool), "combat_parry": (True, _bool), "combat_dodge": (True, _bool),
            "combat_interact": (True, _bool), "combat_key_hint": (True, _bool), "explore_interact": (False, _bool),
        },
        "camera_track": {
            "enabled": (True, _bool),
            "deadzone": (120, _num(0, 2000)),                # 720p 畫面的像素
            "gain": (0.35, _num(0, 5)),
            "max_step_px": (60, _num(1, 1000)),
            "interval_ms": (120, _num(10, 5000, True)),
            "invert_x": (False, _bool),
            "invert_y": (False, _bool),
        },
    },
    "static_force_after": (10, _num(1, 10**6, True)),
    "notes_recent_lines": (20, _num(1, 1000, True)),
}


def _build(schema, data, path):
    if not isinstance(data, dict):
        raise ConfigError(f"{path or '設定檔'} 必須是對照表")
    unknown = set(data) - set(schema)
    if unknown:
        raise ConfigError(f"未知的設定鍵：{', '.join(path + k for k in sorted(unknown, key=str))}")
    out = {}
    for key, spec in schema.items():
        if isinstance(spec, dict):
            out[key] = _build(spec, data.get(key, {}), f"{path}{key}.")
        else:
            default, check = spec
            out[key] = check(f"{path}{key}", data.get(key, default))
    return out


def _ns(d):
    return SimpleNamespace(**{k: (_ns(v) if isinstance(v, dict) and k not in ("extra_body", "keymap", "min_interval_ms") else v) for k, v in d.items()})


def load_config(path):
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as e:
        raise ConfigError(f"讀取設定檔失敗：{e}")
    built = _build(SCHEMA, data, "")
    provider = built["vision"]["provider"]
    built["vision"] = {"provider": provider, **built["vision"][provider]}
    rd = built["humanize"]["reading"]
    if rd["min_ms"] > rd["max_ms"]:
        raise ConfigError(f"humanize.reading.min_ms 不可大於 max_ms，目前是 {rd['min_ms']!r} > {rd['max_ms']!r}")
    mi = built["reflex"]["min_interval_ms"]
    if set(mi) - {"parry", "dodge", "danger", "key", "lock", "enemy_bar"} or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 60000 for v in mi.values()):
        raise ConfigError(f"reflex.min_interval_ms 只接受 parry/dodge/danger/key/lock/enemy_bar，值 0~60000：{mi!r}")
    built["reflex"]["min_interval_ms"] = {**{"parry": 300, "dodge": 500, "danger": 500, "key": 500, "lock": 1000,
                                             "enemy_bar": 1000}, **mi}
    cur = built["cursor"]
    both = set(cur["alt_screens"]) & set(cur["wiggle_screens"])
    if both:
        raise ConfigError(f"cursor.alt_screens 與 wiggle_screens 不可重複：{sorted(both)}")
    return _ns(built)

