"""按鍵表：config.yaml 的 keymap。程式內所有按鍵一律從這裡讀（動作代號用英文，中文名只用在給 brain 的按鍵表）。
本模組不 import config（config 會 import 本模組）；驗證失敗丟 ValueError，由 config 包成 ConfigError。"""
import unicodedata

# 自備白名單（試跑時不可 import pydirectinput），皆為 pydirectinput KEYBOARD_MAPPING 內的名稱
ALLOWED_KEYS = (set("abcdefghijklmnopqrstuvwxyz0123456789") | {f"f{i}" for i in range(1, 12)} | {
    "esc", "space", "enter", "tab", "shift", "shiftleft", "shiftright", "ctrl", "ctrlleft", "ctrlright",
    "up", "down", "left", "right", "backspace", "delete", "home", "end", "pageup", "pagedown", "insert"})
BANNED_KEYS = {"f12", "alt", "altleft", "altright", "printscreen", "prtsc", "prtscr", "apps"}
MOUSE_KEYS = {"mouse_left", "mouse_right", "mouse_middle"}
ALT = "alt"  # 只供游標流程內部使用，brain 不可要求
KEYMAP_KEYS = ALLOWED_KEYS | MOUSE_KEYS | {ALT}

DEFAULT_KEYMAP = {
    "explore": {  # 探索
        "forward": "w", "back": "s", "left": "a", "right": "d", "walk_run": "ctrl",
        "attack": "mouse_left", "parry": "mouse_right",  # 化解（已確認是滑鼠右鍵）
        "skill": "e", "ultimate": "q", "dash": "shift", "interact": "f",
        "partner_1": "1", "partner_2": "2", "partner_3": "3", "partner_4": "4",
        "quest_track": "g", "mount": "v",
        "observe": "mouse_right",  # 長按進觀察模式（滑鼠鍵待確認）
        "lock_on": "",  # 鎖定目標（待確認；空字串＝未設定，反射層不按。可填 mouse_middle、mouse_right 或鍵名）
        "jump": "space"},
    "menu": {  # 選單
        "items": "b", "character": "c", "map": "m",  # 地圖已確認
        "escape": "esc", "commission": "j", "partner": "t", "todo": "f2",
        "show_cursor": "alt",  # 探索與戰鬥要按住才有游標
        "events": "f1", "breach": "f3", "time": "n", "letters": "i", "wheel": "tab", "guide": "h",
        "shop": "f5", "chat": "enter", "detective_order": "l", "stage_plan": "k", "photo": "f6"},
    "play": {  # 玩法
        "stealth": "z", "reenact": "r",  # 重現街景
        "reset": "p"},
}
DEFAULT_FORBIDDEN = ["f5", "enter", "p"]  # 商城、聊天、重置；由使用者自行移除才開放
DEFAULT_PENDING = ["observe", "lock_on"]  # 待確認：brain 絕不使用（lock_on 只有反射層在設定後才會按）

ZH = {  # 給 brain 的按鍵表用的中文名
    "forward": "前進", "back": "後退", "left": "向左", "right": "向右", "walk_run": "走跑切換", "attack": "攻擊",
    "parry": "化解", "skill": "技能", "ultimate": "大招", "dash": "衝刺", "interact": "互動",
    "partner_1": "夥伴1", "partner_2": "夥伴2", "partner_3": "夥伴3", "partner_4": "夥伴4",
    "quest_track": "任務追蹤", "mount": "坐騎", "observe": "觀察模式", "lock_on": "鎖定", "jump": "跳躍",
    "items": "背包", "character": "角色", "map": "地圖", "escape": "返回選單", "commission": "委託", "partner": "夥伴",
    "todo": "待辦", "show_cursor": "顯示游標", "events": "活動", "breach": "破幕", "time": "時間", "letters": "信件",
    "wheel": "輪盤", "guide": "指南", "shop": "商城", "chat": "聊天", "detective_order": "偵探指令",
    "stage_plan": "舞台企劃", "photo": "拍照", "stealth": "潛行", "reenact": "重現街景", "reset": "重置"}
# 禁止鍵對應的按鈕名稱（label 等於這些就不點）；另加上各動作的中文名
LABEL_ALIASES = {"chat": ("開始聊天",), "reset": ("重置",)}
DIRECTION = {"w": "forward", "a": "left", "s": "back", "d": "right"}
ACTIONS = {a: g for g, d in DEFAULT_KEYMAP.items() for a in d}


def _norm(s):
    return " ".join(unicodedata.normalize("NFKC", str(s)).lower().split())


OPTIONAL = {"lock_on"}   # 允許空字串（未設定）的動作


def _key(path, v, optional=False):
    if not isinstance(v, str):
        raise ValueError(f"{path} 必須是字串（要加引號，例如 \"1\"），目前是 {v!r}")
    k = v.strip().lower()
    if optional and not k:
        return ""
    if k == "f12":
        raise ValueError(f"{path}：F12 是緊急停止鍵，不可出現在 keymap")
    if k not in KEYMAP_KEYS:
        raise ValueError(f"{path} 不是已知的按鍵名稱：{v!r}")
    return k


def build_keymap(user):
    """使用者設定（可只寫要改的）與預設合併後驗證，回傳完整的 dict。"""
    if user is None:
        user = {}
    if not isinstance(user, dict):
        raise ValueError(f"keymap 必須是對照表，目前是 {user!r}")
    unknown = set(user) - set(DEFAULT_KEYMAP) - {"forbidden_keys", "pending"}
    if unknown:
        raise ValueError(f"keymap 有未知的項目：{', '.join(sorted(map(str, unknown)))}")
    out = {}
    for g, defaults in DEFAULT_KEYMAP.items():
        mine = user.get(g, {})
        if not isinstance(mine, dict):
            raise ValueError(f"keymap.{g} 必須是對照表，目前是 {mine!r}")
        bad = set(mine) - set(defaults)
        if bad:
            raise ValueError(f"keymap.{g} 有未知的動作：{', '.join(sorted(map(str, bad)))}")
        out[g] = {a: _key(f"keymap.{g}.{a}", mine.get(a, k), a in OPTIONAL) for a, k in defaults.items()}
    for name, default in (("forbidden_keys", DEFAULT_FORBIDDEN), ("pending", DEFAULT_PENDING)):
        v = user.get(name, default)
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise ValueError(f"keymap.{name} 必須是字串清單，目前是 {v!r}")
        out[name] = [x.strip().lower() for x in v]
    for k in out["forbidden_keys"]:
        if k not in KEYMAP_KEYS:
            raise ValueError(f"keymap.forbidden_keys 有未知的按鍵名稱：{k!r}")
    if ALT in out["forbidden_keys"]:
        raise ValueError("alt 供游標流程內部使用，不可列入 keymap.forbidden_keys")
    for a in out["pending"]:
        if a not in ACTIONS:
            raise ValueError(f"keymap.pending 有未知的動作：{a!r}")
    seen = {}
    for g in DEFAULT_KEYMAP:
        for a, k in out[g].items():
            if a in out["pending"] or not k:
                continue
            if k in seen:
                raise ValueError(f"按鍵重複：{seen[k]} 與 {a} 都用 {k!r}")
            seen[k] = a
    return out


class Keymap:
    def __init__(self, data=None):
        self.data = data if data is not None else build_keymap({})
        self.forbidden = set(self.data["forbidden_keys"]) | {"f12"}
        self.pending = set(self.data["pending"])

    def key(self, action):
        return self.data[ACTIONS[action]][action]

    def direction_key(self, letter):
        """move 的 W/A/S/D 是方向代號，實際按鍵由 forward/left/back/right 對應。"""
        return self.key(DIRECTION[letter.lower()])

    def is_forbidden(self, k):
        return isinstance(k, str) and k.strip().lower() in self.forbidden

    def _usable(self):
        """brain 可用的 (動作, 鍵)：非 forbidden、非 pending、非滑鼠鍵、非 alt。"""
        for g in DEFAULT_KEYMAP:
            for a, k in self.data[g].items():
                if a not in self.pending and k and k not in MOUSE_KEYS and k != ALT and k not in self.forbidden:
                    yield a, k

    def brain_keys(self):
        return {k for _, k in self._usable()}

    def brain_table(self):
        """給 brain 的按鍵表：中文名 -> 鍵。"""
        return {ZH[a]: k for a, k in self._usable()}

    def warnings(self):
        """只警告不擋的設定：lock_on 與其他動作用同一個鍵（例如 observe、parry 都是 mouse_right）。"""
        k = self.data["explore"].get("lock_on", "")
        if not k:
            return []
        dup = [a for g in DEFAULT_KEYMAP for a, v in self.data[g].items() if a != "lock_on" and v == k]
        return [f"keymap.explore.lock_on 的 {k!r} 與 {', '.join(dup)} 重複（只警告；戰鬥中按下可能同時觸發）"] if dup else []

    def forbidden_labels(self):
        """禁止鍵對應的按鈕名稱（正規化後）。"""
        out = set()
        for a, g in ACTIONS.items():
            if self.data[g][a] in self.forbidden:
                out |= {_norm(ZH[a]), *map(_norm, LABEL_ALIASES.get(a, ()))}
        return out


DEFAULT = Keymap()
