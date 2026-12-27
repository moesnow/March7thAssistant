import sys

from PIL import Image
from .background_input import GameWindowLost
from .windows_input import WindowsInputApi
from module.config import cfg
from module.config.platform import get_control_backend, get_ui_profile, is_touch_device
from utils.memory_diagnostics import game_exit_message


class Screenshot:
    @staticmethod
    def is_application_fullscreen(window):
        if get_control_backend(cfg) != "local":
            return True
        import pyautogui
        screen_width, screen_height = pyautogui.size()
        return (window.width, window.height) == (screen_width, screen_height)

    @staticmethod
    def get_window_real_resolution(window):
        backend = get_control_backend(cfg)
        if backend == "cloud":
            return 1920, 1080
        if backend != "local":
            from module.game import get_game_controller
            return get_game_controller(backend).get_resolution()
        if sys.platform == "linux":
            # X11 窗口即客户区，无 Win32 客户区/边框换算。
            from module.game import linux
            size = linux.client_size(window.xid)
            return size if size else (0, 0)
        import win32gui  # 延迟导入，避免非 Windows 平台报错
        left, top, right, bottom = win32gui.GetClientRect(window._hWnd)
        return right - left, bottom - top

    @staticmethod
    def get_window_region(window):
        if get_control_backend(cfg) != "local":
            return (0, 0, *Screenshot.get_window_real_resolution(window))
        if Screenshot.is_application_fullscreen(window):
            return (window.left, window.top, window.width, window.height)
        else:
            real_width, real_height = Screenshot.get_window_real_resolution(window)
            other_border = (window.width - real_width) // 2
            up_border = window.height - real_height - other_border
            return (window.left + other_border, window.top + up_border, window.width - other_border - other_border, window.height - up_border - other_border)

    @staticmethod
    def get_window(title):
        if get_control_backend(cfg) != "local":
            return False
        if sys.platform == "linux":
            from module.game import linux
            return linux.find_window(title, getattr(cfg, "game_process_name", None)) or False
        import pyautogui
        windows = pyautogui.getWindowsWithTitle(title)
        if windows:
            for window in windows:
                if window.title == title:
                    return window
        return False

    # @staticmethod
    # def get_virtual_screen_offset():
    #     if cfg.cloud_game_enable:
    #         return None, None
    #     from desktopmagic.screengrab_win32 import getDisplayRects  # 延迟导入，避免非 Windows 平台报错
    #     rects = getDisplayRects()
    #     min_x = min([rect[0] for rect in rects])
    #     min_y = min([rect[1] for rect in rects])
    #     return -min_x, -min_y

    @staticmethod
    def capture_screen_with_mss(region):
        import mss

        with mss.mss() as sct:
            screenshot = sct.grab(region)
            return Image.frombytes('RGB', screenshot.size, screenshot.rgb)

    @staticmethod
    def capture_window_background(hwnd, region, crop_params, offset=(0, 0)):
        """
        后台截取指定窗口，不会包含覆盖在其上的其他窗口（如浮窗）
        crop_params: (left_ratio, top_ratio, width_ratio, height_ratio)
        offset: (offset_x, offset_y)
        """
        import win32gui
        import win32ui
        import win32con
        from PIL import Image

        # 获取窗口坐标
        # left, top, right, bot = win32gui.GetWindowRect(hwnd)
        left, top, width, height = region

        # 创建设备上下文
        hwndDC = win32gui.GetWindowDC(hwnd)
        mfcDC = win32ui.CreateDCFromHandle(hwndDC)
        saveDC = mfcDC.CreateCompatibleDC()

        # 创建位图对象
        saveBitMap = win32ui.CreateBitmap()
        saveBitMap.CreateCompatibleBitmap(mfcDC, width, height)
        saveDC.SelectObject(saveBitMap)

        # 使用 PrintWindow 截取后台内容
        win32gui.SendMessage(hwnd, win32con.WM_PAINT, 0, 0)  # 触发重绘
        import ctypes
        # 0	默认模式，抓取整个窗口（含边框）
        # 1	只抓取客户区，不含标题栏
        # 2	强制完整渲染（部分游戏需要这个标志）
        # 3	强制渲染 + 只抓客户区
        result = ctypes.windll.user32.PrintWindow(hwnd, saveDC.GetSafeHdc(), 3)

        # 转换为 PIL 图像
        bmpinfo = saveBitMap.GetInfo()
        bmpstr = saveBitMap.GetBitmapBits(True)
        img = Image.frombuffer('RGB', (bmpinfo['bmWidth'], bmpinfo['bmHeight']), bmpstr, 'raw', 'BGRX', 0, 1)

        # 清理内存
        win32gui.DeleteObject(saveBitMap.GetHandle())
        saveDC.DeleteDC()
        mfcDC.DeleteDC()
        win32gui.ReleaseDC(hwnd, hwndDC)

        if result != 1:
            return None  # 截图失败

        # 执行原来的 crop 逻辑
        crop_left = int(width * crop_params[0] + offset[0])
        crop_top = int(height * crop_params[1] + offset[1])
        crop_width = int(width * crop_params[2])
        crop_height = int(height * crop_params[3])

        return img.crop((crop_left, crop_top, crop_left + crop_width, crop_top + crop_height))

    @staticmethod
    def take_screenshot(title, crop=(0, 0, 1, 1), use_background_screenshot=None, prefer_frame_screenshot=True,
                        require_background=None, capture_deadline=None):
        backend = get_control_backend(cfg)
        if backend != "local":
            from module.game import get_game_controller
            options = {"capture_deadline": capture_deadline} if is_touch_device(backend) else {}
            return get_game_controller(backend).capture_frame(crop=crop, prefer_frame=prefer_frame_screenshot, **options)

        window = Screenshot.get_window(title)
        if window and sys.platform == "linux":
            from module.game import linux
            from .input_base import background_enabled
            if window.minimized:
                return False
            required_background = (background_enabled(cfg) if require_background is None
                                   else require_background) and title == cfg.game_title_name
            use_background = required_background or (
                cfg.use_background_screenshot if use_background_screenshot is None
                else use_background_screenshot)
            if not use_background:
                # 前台截图：合成实际可见画面（含遮挡其上的弹层）；XWayland 下整屏
                # XGetImage 为全黑，改为逐窗口合成，取不到时按失败处理。
                geometry = linux.window_geometry(window.xid)
                if geometry is None:
                    return False
                client_left, client_top = geometry["client_left"], geometry["client_top"]
                client_width, client_height = geometry["client_width"], geometry["client_height"]
                left = client_left + int(client_width * crop[0])
                top = client_top + int(client_height * crop[1])
                width = int(client_width * crop[2])
                height = int(client_height * crop[3])
                screenshot = linux.capture_visible_image(left, top, width, height)
                if screenshot is None:
                    return False
            else:
                # 后台截图：直接 XGetImage 游戏窗口自身，不受遮挡影响，
                # 与 Windows 后台截图（PrintWindow）语义一致。
                captured = linux.capture_window_image(window.xid, crop)
                if captured is None:
                    return False
                screenshot, (left, top, width, height) = captured
            real_width = window.client_width
            if real_width > 1920 and (title != cfg.game_title_name or get_ui_profile(cfg).name == "pc_1080"):
                screenshot_scale_factor = 1920 / real_width
                screenshot = screenshot.resize((int(1920 * crop[2]), int(1080 * crop[3])))
            else:
                screenshot_scale_factor = 1
            screenshot_pos = (
                int(left),
                int(top),
                int(width * screenshot_scale_factor),
                int(height * screenshot_scale_factor),
            )
            return screenshot, screenshot_pos, screenshot_scale_factor
        if window:
            from .input_base import background_enabled
            required_background = (background_enabled(cfg) if require_background is None else require_background) and title == cfg.game_title_name
            if required_background:
                import win32gui
                if win32gui.IsIconic(window._hWnd):
                    return False
            left, top, width, height = Screenshot.get_window_region(window)
            if width <= 0 or height <= 0:
                return False

            screenshot = None

            use_background = cfg.use_background_screenshot if use_background_screenshot is None else use_background_screenshot
            use_background = required_background or use_background

            if use_background:
                try:
                    screenshot = Screenshot.capture_window_background(window._hWnd, (left, top, width, height), crop)
                except Exception:
                    screenshot = None

            if screenshot is None:
                if required_background:
                    return False
                # import pyautogui

                # all_screens = cfg.all_screens
                # if all_screens:
                #     offset_x, offset_y = Screenshot.get_virtual_screen_offset()
                # else:
                #     offset_x, offset_y = 0, 0

                # screenshot = pyautogui.screenshot(region=(
                #     int(left + width * crop[0] + offset_x),
                #     int(top + height * crop[1] + offset_y),
                #     int(width * crop[2]),
                #     int(height * crop[3])
                # ), allScreens=all_screens)

                capture_left = int(left + width * crop[0])
                capture_top = int(top + height * crop[1])
                capture_width = int(width * crop[2])
                capture_height = int(height * crop[3])

                monitor = {
                    "left": capture_left,
                    "top": capture_top,
                    "width": capture_width,
                    "height": capture_height
                }
                try:
                    screenshot = Screenshot.capture_screen_with_mss(monitor)
                except Exception:
                    return False

            real_width, _ = Screenshot.get_window_real_resolution(window)
            if real_width > 1920 and (title != cfg.game_title_name or get_ui_profile(cfg).name == "pc_1080"):
                screenshot_scale_factor = 1920 / real_width
                screenshot = screenshot.resize((int(1920 * crop[2]), int(1080 * crop[3])))
            else:
                screenshot_scale_factor = 1

            screenshot_pos = (
                int(left + width * crop[0]),
                int(top + height * crop[1]),
                int(width * crop[2] * screenshot_scale_factor),
                int(height * crop[3] * screenshot_scale_factor)
            )

            return screenshot, screenshot_pos, screenshot_scale_factor

        if sys.platform == "win32" and not require_background and title == getattr(cfg, "game_title_name", None):
            process_name = getattr(cfg, "game_process_name", None)
            if process_name:
                from utils.windows_session import process_session_id

                try:
                    running = WindowsInputApi().process_running(process_name, session_id=process_session_id())
                except Exception:
                    return False
                if running is False:
                    raise GameWindowLost(game_exit_message())
        if (sys.platform == "linux" and not require_background
                and title == getattr(cfg, "game_title_name", None)):
            # 窗口消失时区分“正在启动/重建窗口”与“游戏已退出”，后者交给上层重启游戏。
            from module.game import linux
            process_name = getattr(cfg, "game_process_name", None)
            try:
                running = linux.process_running(process_name) if process_name else None
            except Exception:
                running = None
            if running is False:
                raise GameWindowLost(game_exit_message())
        return False
