"""認「化解」「閃避」提示。只看畫面，不送任何輸入。

提示固定出現在畫面正中偏下，所以只看那一小塊。座標都以 1920x1080 為準，其他分辨率先縮放成一樣大再比對。
只比對不透明的圖示本體（滑鼠圖示、Shift 按鍵框）：文字半透明，火焰或白光前會看不清楚。
"""
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"
W, H = 1920, 1080
ROI = (860, 620, 1060, 800)          # 截圖範圍 x0, y0, x1, y1（留大一點，存證據圖時看得到文字）
SLIDE = 3                            # 圖示位置容許的誤差（像素）

# 名稱 -> 圖示外框（ROI 內座標，含邊界）、圓角、認定門檻
PROMPTS = {
    "化解": {"file": "parry.png", "box": (92, 73, 108, 97), "round": 7, "on": 0.85},
    "閃避": {"file": "dodge.png", "box": (70, 73, 130, 97), "round": 3, "on": 0.85},
}
OFF = 0.75                           # 低於這個分數才算提示消失（沒有提示的畫面實測最高 0.71）


def read_image(path, flag=cv2.IMREAD_COLOR):
    """cv2.imread 不支援中文路徑。"""
    return cv2.imdecode(np.fromfile(str(path), np.uint8), flag)


def write_image(path, img):
    ok, buf = cv2.imencode(".png", img)
    if ok:
        buf.tofile(str(path))


def icon_mask(w, h, r):
    """圓角長方形：四個角會露出背景，不比對。"""
    m = np.zeros((h, w), np.uint8)
    cv2.rectangle(m, (r, 0), (w - 1 - r, h - 1), 1, -1)
    cv2.rectangle(m, (0, r), (w - 1, h - 1 - r), 1, -1)
    for x in (r, w - 1 - r):
        for y in (r, h - 1 - r):
            cv2.circle(m, (x, y), r, 1, -1)
    return m.astype(np.float32)


def panels(w, h):
    """遊戲畫面 w x h 時要看哪幾塊：[(左, 上, 寬, 高, 縮放後的高)]，縮放後寬度都和 ROI 一樣。

    16:9 位置固定。更寬的畫面：介面照高度縮放、左右置中。
    更方的畫面（16:10、4:3）：不確定介面照寬度還是高度縮放、從中間還是底部算，所以都找。
    """
    x0, y0, x1, y1 = ROI
    rw, rh = x1 - x0, y1 - y0

    def at(s, gap=0.0):
        """gap：上下各多出來的高度。從「置中」找到「靠底部」。"""
        out_h = rh + int(np.ceil(gap / s))
        return round(w / 2 + (x0 - W / 2) * s), round(y0 * s + gap), round(rw * s), round(out_h * s), out_h

    if abs(w / h - W / H) <= 0.01:
        sx, sy = w / W, h / H
        return [(round(x0 * sx), round(y0 * sy), round(rw * sx), round(rh * sy), rh)]
    if w / h > W / H:
        return [at(h / H)]
    return [at(w / W, (h - H * w / W) / 2), at(h / H)]


def capture(w, h, grab):
    """用 grab(左, 上, 寬, 高) 截一次圖，縮放成 1920x1080 的大小；要看兩塊時左右並排。"""
    ps = panels(w, h)
    left, top = min(p[0] for p in ps), min(p[1] for p in ps)
    raw = grab(left, top, max(p[0] + p[2] for p in ps) - left, max(p[1] + p[3] for p in ps) - top)
    rw, tall, out = ROI[2] - ROI[0], max(p[4] for p in ps), []
    for x, y, pw, ph, out_h in ps:
        img = raw[y - top:y - top + ph, x - left:x - left + pw]
        if img.shape[:2] != (out_h, rw):
            img = cv2.resize(img, (rw, out_h), interpolation=cv2.INTER_AREA if pw > rw else cv2.INTER_CUBIC)
        if out_h < tall:
            img = cv2.copyMakeBorder(img, 0, tall - out_h, 0, 0, cv2.BORDER_CONSTANT)
        out.append(img)
    return out[0] if len(out) == 1 else np.hstack(out)


class Detector:
    def __init__(self, folder=TEMPLATES):
        self.items = {}
        for name, p in PROMPTS.items():
            path = Path(folder) / p["file"]
            if not path.exists():
                raise FileNotFoundError(f"找不到樣本圖 {path}，請先執行 make_templates.py")
            t = read_image(path, cv2.IMREAD_GRAYSCALE).astype(np.float32)
            x0, y0, x1, y1 = p["box"]
            if t.shape != (y1 - y0 + 1, x1 - x0 + 1):
                raise ValueError(f"樣本圖大小不對：{path}")
            self.items[name] = (t, icon_mask(t.shape[1], t.shape[0], p["round"]), p["box"])

    def scores(self, roi):
        """roi 是 capture() 的 BGR 圖，回傳 {名稱: 分數}，完全相同是 1。"""
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY).astype(np.float32)
        more = gray.shape[0] - (ROI[3] - ROI[1])         # 比較高的圖要往下多找一段
        out = {}
        for name, (t, m, (x0, y0, x1, y1)) in self.items.items():
            best = -1.0
            for px in range(0, gray.shape[1], ROI[2] - ROI[0]):
                area = gray[y0 - SLIDE:y1 + 1 + SLIDE + more, px + x0 - SLIDE:px + x1 + 1 + SLIDE]
                r = cv2.matchTemplate(area, t, cv2.TM_CCOEFF_NORMED, mask=m)
                r = r[np.isfinite(r) & (r <= 1.001)]     # 純色畫面會算出無限大，不算數
                if r.size:
                    best = max(best, float(r.max()))
            out[name] = best
        return out
