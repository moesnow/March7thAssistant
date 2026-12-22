"""将 Automation 的鼠标接口映射到 PlayCover（MaaTools）单指触摸。"""
from module.automation.adb_input import AdbInput
from module.game.playcover_transport import PlayCoverError
from module.localization import tr


class PlayCoverInput(AdbInput):
    """与 AdbInput 共用 tap/touch/swipe 接口，由 PlayCoverGameController.send_input 发送。"""

    def secretly_write(self, text, interval=0.1):
        raise PlayCoverError("text_unsupported", tr("PlayCover 后端不支持文本输入，请在游戏窗口中手动输入"))
