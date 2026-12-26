"""本地游戏窗口查找。每次重新查询，兼容启动或切换语言时标题变化。"""

ZH_TITLE = "崩坏：星穹铁道"
JA_TITLE = "崩壊：スターレイル"


def find_game_window(gui, title, window_class="UnityWndClass"):
    hwnd = gui.FindWindow(window_class, title)
    if hwnd or title not in (ZH_TITLE, JA_TITLE):
        return hwnd
    return gui.FindWindow(window_class, JA_TITLE if title == ZH_TITLE else ZH_TITLE)
