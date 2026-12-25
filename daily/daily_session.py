"""把各個零件接起來跑一次：設定 -> 範本 -> 遊戲 -> 錄影 -> 流程。介面（daily_gui）在背景執行緒裡呼叫 run_session。"""
import daily_settings  # noqa: F401  （先把咖啡加進 sys.path）
import daily_flow
from daily_vision import Eyes

from pathlib import Path

LOGS = Path(__file__).resolve().parent / "logs"


def template_status(keys, folder=None):
    """不載入圖片、只看檔名：回傳 (缺的共同範本, {項目: 缺的範本}, 缺的危險畫面範本)。給介面顯示提示用。"""
    import daily_vision
    folder = Path(folder or daily_vision.TEMPLATES)
    have = daily_vision.with_virtual({p.stem for p in folder.glob("*.png")} |
                                     {k for k, v in daily_vision.DANGER_FALLBACK.items() if v.exists()})
    common, per = daily_flow.check_templates(have, keys)
    return common, per, [n for n in daily_vision.DANGER if n not in have]


def run_session(cfg, stop, emit, root=LOGS, game_factory=None, eyes=None, asker=None, shooter=None):
    """回傳 Report。game_factory(cfg, stop, eyes) 與 eyes 可由測試換掉。"""
    import bot                                           # 咖啡的 RunLog
    from daily_recorder import Recorder
    log = bot.RunLog(emit, root)
    recorder, report = None, None
    try:
        for n in daily_settings.NOTES:
            log(n)
        keys = [k for k in daily_settings.ITEM_KEYS if cfg["items"][k]]
        if not keys:
            raise daily_flow.FlowStop("沒有勾選任何項目")
        eyes = eyes or Eyes(cfg["match"])
        if game_factory is None:
            import daily_game
            import game as cgame
            if not cfg["dry_run"] and not cgame.is_admin():
                raise daily_flow.FlowStop("沒有系統管理員權限，遊戲收不到輸入。請用 啟動每日領獎.bat 開啟")
            game_factory = daily_game.DailyGame
        game = game_factory(cfg, stop, eyes)
        game.focus()
        if asker is None and cfg["deepseek"]["enabled"] and not cfg["dry_run"]:
            import ask
            asker = daily_flow.ButtonAsker(ask.Asker(cfg["deepseek"], log))
        recorder = Recorder(game, log.dir / "frames", cfg["frame_interval"], note=log, shooter=shooter)
        recorder.start()
        runner = daily_flow.Runner(cfg, game, eyes, asker, log, emit)
        if cfg["dry_run"]:
            runner.watch(keys)
        else:
            report = runner.run(keys)
            emit("summary", report.text())
    finally:
        if recorder:
            recorder.stop()
            log(f"錄影：存了 {recorder.saved} 張，略過 {recorder.skipped} 次，失敗 {recorder.failed} 次")
        log.close()
    return report
