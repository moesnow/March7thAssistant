"""自动对话引擎状态及选项。"""

from enum import Enum

from utils.autoplot_config import Crop, Img, Threshold


class EngineState(Enum):
    """自动对话引擎的内部运行状态"""
    IDLE = "idle"                       # 未启动
    MONITORING = "monitoring"           # 监控中，等待进入对话场景
    DIALOG_ACTIVE = "dialog_active"     # 对话中，正在执行点击循环
    WAITING_OPTION = "waiting_option"   # 暂停点击，等待用户手动选择对话选项


class Defaults:
    """AutoPlot 各选项的默认值"""
    AUTO_SKIP: bool = True
    AUTO_CLICK: bool = True
    AUTO_BATTLE_DETECT: bool = True
    AUTO_PHONE_DETECT: bool = True
