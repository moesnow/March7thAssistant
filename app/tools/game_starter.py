import os
from enum import Enum
from PySide6.QtCore import QThread, Signal


class GameStartStatus(Enum):
    SUCCESS = 1
    LOCAL_LAUNCH_FAIL = 2
    BROWSER_LAUNCH_FAIL = 3
    BROWSER_DOWNLOAD_FAIL = 4
    UNKNOWN_FAIL = 5


class GameLaunchThread(QThread):
    finished_signal = Signal(GameStartStatus)  # 传回结果状态

    def __init__(self, game, cfg):
        super().__init__()
        self.game = game
        self.cfg = cfg
        self.error_msg = ""
        self.local_path_missing = False

    def run(self):
        try:
            # 根据是否启用云游戏决定启动方式
            if self.cfg.cloud_game_enable:
                success = self.game.start_game_process(headless=False)
            else:
                success = self.game.start_game_process()

            # 根据结果发送信号
            if success:
                self.finished_signal.emit(GameStartStatus.SUCCESS)
            elif self.cfg.cloud_game_enable:
                # 外部浏览器不依赖内置浏览器或其驱动。
                if self.cfg.browser_type == "integrated" and not self.game.is_integrated_browser_downloaded():
                    self.finished_signal.emit(GameStartStatus.BROWSER_DOWNLOAD_FAIL)
                else:
                    self.finished_signal.emit(GameStartStatus.BROWSER_LAUNCH_FAIL)
            else:
                # 只在确实缺少文件时提示路径问题。路径可能在网络盘上，不在界面线程查询。
                path = getattr(self.game, "game_path", None)
                self.local_path_missing = isinstance(path, (str, os.PathLike)) and not os.path.isfile(path)
                self.finished_signal.emit(GameStartStatus.LOCAL_LAUNCH_FAIL)
        except Exception as e:
            self.error_msg = str(e)
            self.finished_signal.emit(GameStartStatus.UNKNOWN_FAIL)
