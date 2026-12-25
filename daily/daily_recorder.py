"""錄影員：獨立執行緒，從開始到結束固定間隔截一張遊戲畫面，存成 frames\\ 底下的 jpg。

- 用自己的 mss 實例（mss 不能跨執行緒共用）。
- 遊戲不在前景時不截（避免拍到別的視窗），但記一筆。
- 存檔失敗只記錄，不影響主流程；停止時把執行緒收乾淨。
"""
import threading
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np



class Recorder:
    def __init__(self, game, frames_dir, interval=0.5, note=lambda msg: None, shooter=None):
        """game 要有 ready() 和 rect()；shooter(box) -> BGR 圖，測試時可換掉。"""
        self.game, self.dir, self.interval, self.note = game, Path(frames_dir), max(0.02, interval), note
        self.shooter = shooter
        self.saved = self.skipped = self.failed = 0
        self.stamps = []                                     # 每次截圖的時間（monotonic），測試用
        self._stop, self._thread, self._skip_noted = threading.Event(), None, False

    def start(self):
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.note(f"錄影資料夾建立失敗，不錄影：{e}")
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(5)
            self._thread = None

    def _shoot(self, sct):
        left, top, w, h = self.game.rect()
        if w < 640 or h < 360:
            raise ValueError("遊戲視窗太小")
        box = {"left": left, "top": top, "width": w, "height": h}
        if self.shooter:
            return self.shooter(box)
        return np.array(sct.grab(box), dtype=np.uint8)[:, :, :3].copy()

    def _run(self):
        sct = None
        try:
            if self.shooter is None:
                import mss
                sct = mss.MSS()                              # 自己的實例，在這個執行緒裡建立
            nxt = time.monotonic()
            while not self._stop.is_set():
                self.tick(sct)
                nxt = max(nxt + self.interval, self.stamps[-1] + self.interval * 0.8)   # 上一張存太久也不趕拍：兩張至少隔八成間隔
                if self._stop.wait(max(0.0, nxt - time.monotonic())):
                    break
                nxt = max(nxt, time.monotonic() - self.interval)   # 落後太多就不補拍，避免連拍
        except Exception as e:                               # 錄影出任何錯都不能拖垮主流程
            self.note(f"錄影停止：{type(e).__name__}")
        finally:
            if sct is not None:
                try:
                    sct.close()
                except Exception:
                    pass

    def tick(self, sct=None):
        """截一張（或略過）。獨立成方法，方便測試。"""
        self.stamps.append(time.monotonic())
        try:
            if not self.game.ready():
                self.skipped += 1
                if not self._skip_noted:                     # 每一段離開前景只記一筆，不洗版
                    self.note("遊戲不在前景，略過截圖")
                    self._skip_noted = True
                return False
            self._skip_noted = False
            img = self._shoot(sct)
            name = f"{self.saved + self.failed + 1:05d}_{datetime.now():%H%M%S-%f}"[:-3] + ".jpg"
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if not ok:
                raise OSError("編碼失敗")
            buf.tofile(str(self.dir / name))
            self.saved += 1
            return True
        except Exception as e:
            self.failed += 1
            if self.failed <= 3:
                self.note(f"錄影存檔失敗（{type(e).__name__}），不影響流程")
            return False
