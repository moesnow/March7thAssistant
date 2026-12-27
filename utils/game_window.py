"""本地游戏窗口查找。每次重新查询，兼容启动或切换语言时标题变化。"""

ZH_TITLE = "崩坏：星穹铁道"
JA_TITLE = "崩壊：スターレイル"


def find_game_window(gui, title, window_class="UnityWndClass"):
    hwnd = gui.FindWindow(window_class, title)
    if hwnd or title != JA_TITLE:
        return hwnd
    # 日语客户端启动时可能暂用中文标题。默认简中只查原配置标题。
    return gui.FindWindow(window_class, ZH_TITLE)
