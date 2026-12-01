"""模拟宇宙扩展装置共用的玩法查找与滑动选择。"""

from module.automation.background_input import GameWindowLost, InputInterrupted
from module.logger import log


EXPANSIONS = ("寰宇蝗灾", "黄金与机械", "不可知域")
TITLE_AREA = (80, 20, 300, 120)
SELECTED_AREA = (750, 530, 1100, 595)
SWIPE_TOP = (1280 / 1920, 380 / 1080)
SWIPE_BOTTOM = (1280 / 1920, 830 / 1080)


class ExpansionSelectionError(RuntimeError):
    pass


def selected_expansion(frame):
    """只读取扩展装置中央选中项，避开上下相邻玩法的名称。"""
    if not frame.has("扩展装置", area=TITLE_AREA):
        return None
    label = frame.find(*EXPANSIONS, area=SELECTED_AREA)
    return label.text if label else None


def select_expansion(frame, target, *, observe, swipe, sleep, check):
    """选中指定玩法并返回新画面，不点击进入。

    frame 提供 has/find；observe 返回同类新画面。swipe 接收归一化起止坐标。
    调用方提供同一操作的检查、等待与输入函数，沿用其停止状态和截止时间。
    三种玩法共用此入口，不依赖各自的任务与主页识别。
    """
    if target not in EXPANSIONS:
        raise ValueError(f"未知模拟宇宙扩展玩法：{target}")
    remaining = 6
    # 漏读和转场只复核画面，不计为输入失败，也不在未知选中项上盲目滑动。
    for _ in range(40):
        check()
        current = selected_expansion(frame)
        if current == target:
            return frame
        if current is None:
            sleep(.3)
            frame = observe()
            continue
        if not remaining:
            break
        upward = EXPANSIONS.index(current) < EXPANSIONS.index(target)
        start, end = (SWIPE_BOTTOM, SWIPE_TOP) if upward else (SWIPE_TOP, SWIPE_BOTTOM)
        check()
        remaining -= 1
        try:
            swipe(start, end)
        except (GameWindowLost, InputInterrupted):
            raise
        except Exception as exc:
            check()
            log.warning(f"扩展装置滑动回执暂不可用，先复核当前玩法：{exc}")
        sleep(.6)
        # 给原操作等待回执，确认仍停在原玩法后才允许重发。
        for _ in range(8):
            frame = observe()
            selected = selected_expansion(frame)
            if selected is not None and selected != current:
                break
            sleep(.3)
    raise ExpansionSelectionError(f"未能在扩展装置中选中「{target}」，已停止进入玩法")
