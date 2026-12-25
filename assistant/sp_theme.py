"""外觀的選項：深色、淺色用咖啡工坊 theme.py 原本的色票，這裡再加一種灰色。

要再加一種外觀：在 theme.THEMES 放一份色票，再加進 LOOKS。
"""
import sp_settings  # noqa: F401  （先載入，才找得到咖啡的 theme）
import theme

# 石墨灰：由深到淺四層（凹槽、頁面、卡片、按鈕），邊線細、陰影淡
GRAYS = {
    "cool": dict(                                       # 微微偏冷，像陽極處理的金屬
        page=("#3c4046", "#33363b"), card=("#484c53", "#42464c"), well="#2a2d31", raised=("#5c6169", "#53585f"),
        primary=("#f2f4f6", "#d9dde2"), on_primary="#1f2225", title="#f5f6f8", text="#d8dbdf", muted="#c0c4ca",
        edge=(255, 255, 255, .13), shine=(255, 255, 255, .10), primary_shine=(255, 255, 255, 1.0),
        shadow=(12, 14, 17, .22), on="#eef0f3", knob_on="#2a2d31", knob_off="#cfd3d8",
        green="#a3dcae", amber="#eccb8a", red="#f7b0ab"),
    "warm": dict(                                       # 微微偏暖，像石材
        page=("#413f3c", "#373532"), card=("#4d4b47", "#474541"), well="#2d2b29", raised=("#625f5a", "#595651"),
        primary=("#f6f4f1", "#dfdbd5"), on_primary="#23211f", title="#f8f6f3", text="#dcd9d4", muted="#c6c2bc",
        edge=(255, 250, 242, .13), shine=(255, 250, 242, .10), primary_shine=(255, 255, 255, 1.0),
        shadow=(17, 14, 11, .22), on="#f1eeea", knob_on="#2d2b29", knob_off="#d3cfc9",
        green="#a8daae", amber="#eccb8a", red="#f7b1aa"),
}
theme.THEMES["gray"] = GRAYS["cool"]
LOOKS = (("dark", "深色"), ("light", "淺色"), ("gray", "灰色"))
KEYS, NAMES = [k for k, _ in LOOKS], [n for _, n in LOOKS]


def index(name):
    return KEYS.index(name) if name in KEYS else 0