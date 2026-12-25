import unittest
import base64
import os
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch
from urllib3.exceptions import ReadTimeoutError
from selenium.common.exceptions import InvalidSessionIdException, TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import wait as selenium_wait
import pytest

from module.game.cloud import (
    CloudGameController,
    CloudGameProbeUnready,
    CloudGameQueueTimeoutError,
    CloudGameZeroDurationError,
)
from utils.pause import PauseController, RunStopRequested


@pytest.mark.parametrize("stop_at", ("playtime", "enter_button", "paid_queue"))
def test_enter_cloud_game_stops_before_the_next_browser_click(monkeypatch, stop_at):
    from module.game import cloud as cloud_module

    control = PauseController()
    control._enabled = True
    monkeypatch.setattr(cloud_module, "pause_ctl", control)
    controller = object.__new__(CloudGameController)
    controller._preserve_browser_on_exit = False
    controller.logger = MagicMock()
    controller.cfg = SimpleNamespace(browser_dump_cookies_enable=False, cloud_game_max_queue_time=10,
                                     cloud_game_use_paid_time=True)
    controller._check_login = MagicMock(return_value=True)
    controller.driver = driver = MagicMock()
    driver.command_executor._client_config.timeout = 120
    driver.find_elements.return_value = []

    def playtime():
        if stop_at == "playtime":
            control.request_stop()
        return 10, 5

    def find_button(*_):
        if stop_at == "enter_button":
            control.request_stop()
        return SimpleNamespace(is_displayed=lambda: True)

    clicks = []

    def execute(script, *_):
        if ".click();" in script:
            clicks.append((script.strip(), control.stop_requested))
        if 'return "select_queue"' in script:
            if not clicks:
                return "lobby"
            if stop_at == "paid_queue":
                control.request_stop()
            return "select_queue"

    controller._get_remaining_playtime = playtime
    driver.find_element.side_effect = find_button
    driver.execute_script.side_effect = execute

    with pytest.raises(RunStopRequested):
        controller.enter_cloud_game()

    assert clicks == ([("arguments[0].click();", False)] if stop_at == "paid_queue" else [])


class FakeDriver:
    def __init__(self):
        self.commands = []

    def execute_cdp_cmd(self, command, params):
        self.commands.append((command, params))


class FakeLogger:
    def __init__(self):
        self.warnings = []

    def debug(self, _message):
        pass

    def warning(self, message):
        self.warnings.append(message)


class TestCloudGameSessionState(unittest.TestCase):
    def setUp(self):
        self.controller = object.__new__(CloudGameController)
        self.controller.driver = MagicMock()
        self.controller.driver.command_executor._client_config.timeout = 120
        self.visible = MagicMock()
        self.visible.is_displayed.return_value = True
        self.hidden = MagicMock()
        self.hidden.is_displayed.return_value = False

    def elements(self, title=(), button=(), player=()):
        self.controller.driver.find_elements.side_effect = lambda by, selector: (
            title if '连接中断' in selector else button if '退出游戏' in selector else player)

    def test_disconnected_player_is_not_an_active_session(self):
        self.elements([self.visible], [self.visible], [self.visible])
        with self.assertRaisesRegex(ConnectionError, '会话已断开'):
            self.controller.is_in_game()

    def test_hidden_old_dialog_does_not_disconnect_live_player(self):
        self.elements([self.hidden], [self.hidden], [self.visible])
        self.assertTrue(self.controller.is_in_game())

    def test_title_without_exit_button_does_not_disconnect(self):
        self.elements([self.visible], [], [self.visible])
        self.assertTrue(self.controller.is_in_game())

    def test_hidden_player_is_not_in_game(self):
        self.elements(player=[self.hidden])
        self.assertFalse(self.controller.is_in_game())

    def test_no_driver_is_not_in_game(self):
        self.controller.driver = None
        self.assertFalse(self.controller.is_in_game())

    def test_player_probe_bounds_webdriver_timeout_and_restores_previous_value(self):
        config = self.controller.driver.command_executor._client_config

        def find(*_):
            self.assertEqual(config.timeout, 3)
            raise ReadTimeoutError(None, None, "read timeout")

        self.controller.driver.find_elements.side_effect = find
        with self.assertRaisesRegex(TimeoutError, "读取云游戏会话状态超时"):
            self.controller.is_in_game()
        self.assertEqual(config.timeout, 120)


class TestCloudGameWorkflowConnection(unittest.TestCase):
    def setUp(self):
        self.controller = object.__new__(CloudGameController)
        self.controller.driver = None
        self.controller.cfg = SimpleNamespace(
            browser_type="integrated", browser_debug_port=9222,
            browser_headless_enable=True,
        )
        self.controller.logger = MagicMock()
        self.controller.user_profile_path = "."
        self.controller._prepare_browser_and_driver = MagicMock(return_value=("chrome", "chromedriver"))
        self.controller.get_m7a_browsers = MagicMock(return_value=[])
        self.controller.close_all_m7a_browser = MagicMock()
        self.controller._get_port_bind_error = MagicMock()
        self.controller._find_available_port = MagicMock()
        self.controller._refresh_page = MagicMock()
        self.controller.enter_cloud_game = MagicMock()

    def browser(self, headless):
        process = MagicMock()
        process.cmdline.return_value = [
            "chrome", CloudGameController.BROWSER_TAG, "--remote-debugging-port=9333",
        ] + (["--headless=new"] if headless else [])
        self.controller.get_m7a_browsers.return_value = [process]

    @staticmethod
    def driver(in_game=True):
        driver = MagicMock()
        driver.command_executor._client_config.timeout = 120
        player = MagicMock()
        player.is_displayed.return_value = in_game
        driver.find_elements.side_effect = lambda by, selector: [player] if selector == ".game-player" else []
        return driver

    def test_missing_browser_does_not_launch_one(self):
        self.assertFalse(self.controller.connect_to_running_game())
        self.controller._prepare_browser_and_driver.assert_not_called()
        self.controller.close_all_m7a_browser.assert_not_called()
        self.controller.enter_cloud_game.assert_not_called()

    def test_browser_discovery_supports_desktop_platforms_and_requires_tag(self):
        controller = object.__new__(CloudGameController)
        for name in ("chrome.exe", "chrome", "Google Chrome for Testing", "Google Chrome",
                     "msedge.exe", "Microsoft Edge", "chromium", "chromium-browser"):
            with self.subTest(name=name):
                browser = MagicMock()
                browser.info = {"name": name}
                browser.cmdline.return_value = [name, CloudGameController.BROWSER_TAG]
                unrelated = MagicMock()
                unrelated.info = {"name": name}
                unrelated.cmdline.return_value = [name]
                with patch("module.game.cloud.psutil.process_iter", return_value=[browser, unrelated]):
                    self.assertEqual(controller.get_m7a_browsers(), [browser])

    def test_connects_to_actual_browser_mode_and_debug_port(self):
        for headless in (False, True):
            with self.subTest(headless=headless):
                self.controller.driver = None
                self.controller.cfg.browser_headless_enable = not headless
                self.browser(headless)
                driver = self.driver()
                with patch("module.game.cloud.webdriver.Chrome", return_value=driver) as connect:
                    self.assertTrue(self.controller.connect_to_running_game())
                connect.assert_called_once()
                options = connect.call_args.kwargs["options"]
                self.assertEqual(options.debugger_address, "127.0.0.1:9333")
                self.assertEqual(options.arguments, [])
                self.assertIs(self.controller.driver, driver)
                self.assertEqual(self.controller.is_headless(), headless)
                self.assertEqual(self.controller.cfg.browser_headless_enable, not headless)
                driver.execute_cdp_cmd.assert_any_call("Emulation.setDeviceMetricsOverride", {
                    "width": 1920, "height": 1080, "deviceScaleFactor": 1, "mobile": False,
                })
        self.controller._get_port_bind_error.assert_not_called()
        self.controller._find_available_port.assert_not_called()
        self.controller.close_all_m7a_browser.assert_not_called()
        self.controller._refresh_page.assert_not_called()
        self.controller.enter_cloud_game.assert_not_called()

    def test_failed_connection_does_not_close_or_replace_browser(self):
        self.browser(False)
        with patch("module.game.cloud.webdriver.Chrome", side_effect=WebDriverException("lost")) as connect:
            self.assertFalse(self.controller.connect_to_running_game())
        connect.assert_called_once()
        self.controller.close_all_m7a_browser.assert_not_called()
        self.controller._refresh_page.assert_not_called()
        self.controller.enter_cloud_game.assert_not_called()

    def test_failed_viewport_override_drops_driver_before_next_attach(self):
        self.browser(False)
        stale_driver, next_driver = self.driver(), self.driver()
        stale_driver.service.process.poll.return_value = None
        def stale_command(command, arguments):
            if command == "Emulation.setDeviceMetricsOverride":
                raise WebDriverException("viewport unavailable")
            return {"result": {"value": False}}

        stale_driver.execute_cdp_cmd.side_effect = stale_command

        with patch("module.game.cloud.webdriver.Chrome", side_effect=[stale_driver, next_driver]) as connect:
            self.assertFalse(self.controller.connect_to_running_game())
            self.assertIsNone(self.controller.driver)
            self.assertTrue(self.controller.connect_to_running_game())

        self.assertEqual(connect.call_count, 2)
        stale_driver.service.process.terminate.assert_called_once_with()
        next_driver.execute_cdp_cmd.assert_any_call("Emulation.setDeviceMetricsOverride", {
            "width": 1920, "height": 1080, "deviceScaleFactor": 1, "mobile": False,
        })
        self.assertEqual(next_driver.execute_cdp_cmd.call_count, 2)
        self.controller.close_all_m7a_browser.assert_not_called()

    def test_existing_camera_state_is_read_when_attaching_to_the_browser(self):
        self.browser(False)
        for active in (False, True):
            with self.subTest(active=active):
                driver = self.driver()
                driver.execute_cdp_cmd.side_effect = lambda command, arguments: (
                    {"result": {"value": active}} if command == "Runtime.evaluate" else {})
                self.controller.driver = None
                with patch("module.game.cloud.webdriver.Chrome", return_value=driver):
                    self.assertTrue(self.controller.connect_to_running_game())
                self.assertIs(self.controller._relative_mouse_active, active)
        self.controller.close_all_m7a_browser.assert_not_called()

    def test_failed_player_probe_drops_stale_driver_before_next_attach(self):
        self.browser(False)
        self.controller.driver = stale_driver = self.driver()
        stale_driver.find_elements.side_effect = WebDriverException("invalid session")
        stale_driver.service.process.poll.return_value = None

        with patch("module.game.cloud.webdriver.Chrome", return_value=self.driver()) as connect:
            self.assertFalse(self.controller.connect_to_running_game())
            self.assertTrue(self.controller.connect_to_running_game())

        connect.assert_called_once()
        stale_driver.service.process.terminate.assert_called_once_with()
        self.controller.close_all_m7a_browser.assert_not_called()

    def test_transient_disconnect_reuses_the_same_driver(self):
        self.controller.driver = driver = self.driver()
        in_game = driver.find_elements.side_effect
        visible = SimpleNamespace(is_displayed=lambda: True)
        driver.find_elements.side_effect = lambda *_: [visible]

        self.assertFalse(self.controller.connect_to_running_game())
        self.assertIs(self.controller.driver, driver)

        driver.find_elements.side_effect = in_game
        self.assertTrue(self.controller.connect_to_running_game())
        self.assertIs(self.controller.driver, driver)
        self.controller.close_all_m7a_browser.assert_not_called()

    def test_connect_only_exit_preserves_browser_and_normal_start_restores_cleanup(self):
        self.browser(True)
        driver = self.driver()
        driver.service.process.poll.return_value = None
        with patch("module.game.cloud.webdriver.Chrome", return_value=driver):
            self.assertTrue(self.controller.connect_to_running_game())
        self.controller._clean_at_exit()

        self.assertIsNone(self.controller.driver)
        driver.service.process.terminate.assert_called_once_with()
        driver.quit.assert_not_called()
        self.controller.close_all_m7a_browser.assert_not_called()

        with patch.object(self.controller, "_connect_or_create_browser"), patch.object(
                self.controller, "_confirm_viewport_resolution"):
            self.assertTrue(self.controller.start_game_process())
        self.controller._clean_at_exit()
        self.controller.close_all_m7a_browser.assert_called_once_with(headless=True)

    def test_cleanup_follows_actual_cloud_session(self):
        self.browser(True)
        driver = self.driver()
        with (
            patch("module.game.cloud.atexit.register") as register,
            patch("module.game.cloud.webdriver.Chrome", return_value=driver),
            patch.object(self.controller, "_confirm_viewport_resolution"),
        ):
            self.assertTrue(self.controller.start_game_process())
            self.assertTrue(self.controller.start_game_process())
        register.assert_called_once_with(self.controller._clean_at_exit)

        with patch.object(os.path, "exists", return_value=False):
            self.assertTrue(self.controller.stop_game())
        self.controller.close_all_m7a_browser.reset_mock()
        self.controller._clean_at_exit()
        self.controller.close_all_m7a_browser.assert_not_called()

    def test_connected_browser_without_game_does_not_enter_queue(self):
        self.browser(False)
        with patch("module.game.cloud.webdriver.Chrome", return_value=self.driver(in_game=False)):
            self.assertFalse(self.controller.connect_to_running_game())
        self.controller.enter_cloud_game.assert_not_called()

    def test_existing_driver_is_reused(self):
        self.controller.driver = self.driver()
        self.assertTrue(self.controller.connect_to_running_game())
        self.controller.get_m7a_browsers.assert_not_called()

    def test_disconnected_session_is_rejected(self):
        self.controller.driver = self.driver()
        self.controller.is_in_game = MagicMock(side_effect=ConnectionError("云游戏会话已断开"))
        self.assertFalse(self.controller.connect_to_running_game())
        self.controller.close_all_m7a_browser.assert_not_called()
        self.controller.enter_cloud_game.assert_not_called()


class TestCloudGameScreenshotTimeout(unittest.TestCase):
    def setUp(self):
        self.controller = object.__new__(CloudGameController)
        self.controller.driver = MagicMock()
        self.config = SimpleNamespace(timeout=120)
        self.controller.driver.command_executor._client_config = self.config
        self.controller._ensure_window_not_minimized_for_frame_capture = MagicMock()
        self.controller.logger = FakeLogger()

    def test_capture_limits_http_timeout_and_restores_it(self):
        def capture(*args):
            self.assertEqual(self.config.timeout, 15)
            return {'data': base64.b64encode(b'frame').decode()}
        self.controller.driver.execute_cdp_cmd.side_effect = capture
        self.assertEqual(self.controller._take_browser_screenshot(), b'frame')
        self.assertEqual(self.config.timeout, 120)
        self.controller.driver.get_screenshot_as_png.assert_not_called()

    def test_transport_timeout_does_not_enter_webdriver_fallback(self):
        self.controller.driver.execute_cdp_cmd.side_effect = ReadTimeoutError(None, '/', 'stalled')
        with self.assertRaisesRegex(TimeoutError, '截图请求超时'):
            self.controller._take_browser_screenshot()
        self.controller.driver.get_screenshot_as_png.assert_not_called()
        self.assertEqual(self.config.timeout, 120)

    def test_wrapped_transport_timeout_does_not_enter_webdriver_fallback(self):
        def capture(*_args):
            raise WebDriverException('CDP failed') from ReadTimeoutError(None, '/', 'stalled')
        self.controller.driver.execute_cdp_cmd.side_effect = capture
        with self.assertRaisesRegex(TimeoutError, '截图请求超时'):
            self.controller._take_browser_screenshot()
        self.controller.driver.get_screenshot_as_png.assert_not_called()
        self.assertEqual(self.config.timeout, 120)

    def test_implicit_wrapped_timeout_does_not_enter_webdriver_fallback(self):
        def capture(*_args):
            try:
                raise ReadTimeoutError(None, '/', 'stalled')
            except ReadTimeoutError:
                raise WebDriverException('CDP failed')
        self.controller.driver.execute_cdp_cmd.side_effect = capture
        with self.assertRaisesRegex(TimeoutError, '截图请求超时'):
            self.controller._take_browser_screenshot()
        self.controller.driver.get_screenshot_as_png.assert_not_called()

    def test_non_timeout_cdp_error_allows_webdriver_fallback(self):
        self.controller.driver.execute_cdp_cmd.side_effect = WebDriverException('CDP failed')
        self.controller.driver.get_screenshot_as_png.return_value = b'png'
        self.assertEqual(self.controller._take_browser_screenshot(), b'png')
        self.controller.driver.get_screenshot_as_png.assert_called_once_with()
        self.assertEqual(self.config.timeout, 120)

    def test_renderer_timeout_does_not_enter_webdriver_fallback(self):
        self.controller.driver.execute_cdp_cmd.side_effect = TimeoutException('renderer stalled')
        with self.assertRaises(TimeoutError):
            self.controller._take_browser_screenshot()
        self.controller.driver.get_screenshot_as_png.assert_not_called()

    def test_shorter_existing_timeout_is_preserved_during_fallback(self):
        self.config.timeout = 3
        self.controller.driver.execute_cdp_cmd.return_value = {}
        def fallback():
            self.assertEqual(self.config.timeout, 3)
            return b'png'
        self.controller.driver.get_screenshot_as_png.side_effect = fallback
        self.assertEqual(self.controller._take_browser_screenshot(), b'png')
        self.assertEqual(self.config.timeout, 3)

    def test_unbounded_timeout_is_capped_and_restored(self):
        self.config.timeout = None
        def capture(*args):
            self.assertEqual(self.config.timeout, 15)
            raise ReadTimeoutError(None, '/', 'stalled')
        self.controller.driver.execute_cdp_cmd.side_effect = capture
        with self.assertRaises(TimeoutError):
            self.controller._take_browser_screenshot()
        self.assertIsNone(self.config.timeout)


class TestCloudGameBackgroundRendering(unittest.TestCase):
    def test_visible_browser_keeps_rendering_without_front_window_focus(self):
        controller = object.__new__(CloudGameController)
        controller.cfg = SimpleNamespace(browser_scale_factor=1, browser_persistent_enable=False,
                                         cloud_game_fullscreen_enable=False, browser_launch_argument=[])
        args = controller._get_browser_arguments(False)
        self.assertIn('--disable-backgrounding-occluded-windows', args)
        self.assertIn('--disable-renderer-backgrounding', args)
        self.assertIn('--disable-background-timer-throttling', args)
        self.assertNotIn('--headless=new', args)


class TestCloudGameStalledShutdown(unittest.TestCase):
    def test_unresponsive_driver_does_not_skip_process_cleanup(self):
        controller = object.__new__(CloudGameController)
        controller.driver = driver = MagicMock()
        config = SimpleNamespace(timeout=120)
        driver.command_executor._client_config = config
        def stalled(*args):
            self.assertEqual(config.timeout, 15)
            raise ReadTimeoutError(None, '/', 'stalled')
        driver.execute.side_effect = stalled
        driver.quit.side_effect = stalled
        controller.log_debug = MagicMock()
        controller.log_info = MagicMock()
        controller.log_warning = MagicMock()
        controller.close_all_m7a_browser = MagicMock(return_value=[object()])
        with patch.object(os.path, 'exists', return_value=False):
            self.assertTrue(controller.stop_game())
        controller.close_all_m7a_browser.assert_called_once()
        self.assertIsNone(controller.driver)
        self.assertEqual(config.timeout, 120)


class TestCloudGamePointerLock(unittest.TestCase):
    def create_controller(self):
        controller = object.__new__(CloudGameController)
        controller.driver = FakeDriver()
        controller.logger = FakeLogger()
        return controller

    def test_pointer_lock_is_denied_in_headless_mode(self):
        controller = self.create_controller()

        controller._configure_pointer_lock(headless=True)

        self.assertEqual(
            controller.driver.commands[0][0],
            "Page.addScriptToEvaluateOnNewDocument",
        )
        params = controller.driver.commands[0][1]
        self.assertTrue(params["runImmediately"])
        self.assertIn("requestPointerLock", params["source"])
        self.assertIn("document.exitPointerLock", params["source"])

    def test_pointer_lock_is_unchanged_in_visible_mode(self):
        controller = self.create_controller()

        controller._configure_pointer_lock(headless=False)

        self.assertEqual(controller.driver.commands, [])


class TestCloudGameHeadlessOverride(unittest.TestCase):
    def create_controller(self, configured_headless=True):
        controller = object.__new__(CloudGameController)
        controller.cfg = MagicMock(browser_headless_enable=configured_headless)
        controller._headless_override = None
        return controller

    def test_headless_mode_follows_config_by_default(self):
        controller = self.create_controller(configured_headless=True)

        self.assertTrue(controller.is_headless())

    def test_visible_override_does_not_change_config(self):
        controller = self.create_controller(configured_headless=True)
        controller._headless_override = False

        self.assertFalse(controller.is_headless())
        self.assertTrue(controller.cfg.browser_headless_enable)

    def test_start_process_records_runtime_override(self):
        controller = self.create_controller(configured_headless=True)
        controller._connect_or_create_browser = MagicMock()
        controller._confirm_viewport_resolution = MagicMock()

        self.assertTrue(controller.start_game_process(headless=False))
        controller._connect_or_create_browser.assert_called_once_with(headless=False)
        self.assertFalse(controller.is_headless())
        self.assertTrue(controller.cfg.browser_headless_enable)

        # 下一次正常启动应恢复全局无窗口设置。
        self.assertTrue(controller.start_game_process())
        controller._connect_or_create_browser.assert_called_with(headless=True)
        self.assertTrue(controller.is_headless())

    def test_visible_override_stays_visible_after_login(self):
        controller = self.create_controller()
        controller.driver = None
        controller._connect_or_create_browser = MagicMock()
        controller._confirm_viewport_resolution = MagicMock()
        controller.logger = MagicMock()
        controller._check_login = MagicMock(side_effect=[False, True, True])
        controller._get_login_timeout_seconds = MagicMock(return_value=300)
        controller._check_login_timeout = MagicMock()
        controller._restart_browser = MagicMock()
        controller._run_qr_login_flow = MagicMock()
        controller._get_remaining_playtime = MagicMock(return_value=(60, 0))
        controller._click_enter_game = MagicMock()
        controller._wait_in_queue = MagicMock(return_value=True)
        controller._save_cookies = MagicMock()

        self.assertTrue(controller.start_game_process(headless=False))
        self.assertTrue(controller.enter_cloud_game())

        controller._restart_browser.assert_not_called()
        controller._run_qr_login_flow.assert_not_called()
        self.assertFalse(controller.is_headless())
        self.assertTrue(controller.cfg.browser_headless_enable)

    def test_start_game_passes_headless_override_to_cloud_browser(self):
        import tasks.game

        with patch("tasks.game.cloud_game") as mock_cloud_game, \
             patch("tasks.game.cfg", SimpleNamespace(cloud_game_enable=True)), \
             patch("tasks.game.auto"), \
             patch("tasks.game.screen") as mock_screen, \
             patch("tasks.game.log"):

            mock_cloud_game.start_game_process.return_value = True
            mock_cloud_game.is_in_game.return_value = True
            mock_screen.get_current_screen.return_value = True

            tasks.game.start(headless=False)

            mock_cloud_game.start_game_process.assert_called_once_with(headless=False)


class TestCloudGameUnconfirmedLogin(unittest.TestCase):
    """登录状态未确认（_check_login 返回 None）不等于未登录。"""

    def create_controller(self, restart_on_not_logged_in=False):
        controller = object.__new__(CloudGameController)
        controller.cfg = MagicMock(
            browser_headless_enable=True,
            browser_headless_restart_on_not_logged_in=restart_on_not_logged_in,
            browser_dump_cookies_enable=False,
        )
        controller._headless_override = None
        controller.driver = None
        controller.logger = MagicMock()
        controller._connect_or_create_browser = MagicMock()
        controller._confirm_viewport_resolution = MagicMock()
        controller._get_login_timeout_seconds = MagicMock(return_value=300)
        controller._check_login_timeout = MagicMock()
        controller._restart_browser = MagicMock()
        controller._run_qr_login_flow = MagicMock()
        controller._get_remaining_playtime = MagicMock(return_value=(60, 0))
        controller._click_enter_game = MagicMock()
        controller._wait_in_queue = MagicMock(return_value=True)
        controller._save_cookies = MagicMock()
        controller.try_dump_page = MagicMock()
        self.assertTrue(controller.start_game_process())
        return controller

    def test_headless_restart_starts_a_new_page_readiness_wait(self):
        controller = self.create_controller(restart_on_not_logged_in=True)
        controller._check_login = MagicMock(side_effect=[False, True, True])

        self.assertTrue(controller.enter_cloud_game())

        self.assertEqual(controller._restart_browser.call_args_list, [call(headless=False), call(headless=True)])
        wait_for_page = call(timeout=CloudGameController.LOGIN_PAGE_READY_TIMEOUT)
        self.assertEqual(controller._check_login.call_args_list, [wait_for_page, call(), wait_for_page])

    def test_preserved_browser_still_fails_on_first_unconfirmed_state(self):
        controller = self.create_controller()
        controller._preserve_browser_on_exit = True
        controller._check_login = MagicMock(side_effect=[None, True])

        self.assertFalse(controller.enter_cloud_game())

        controller._check_login.assert_called_once()
        controller._run_qr_login_flow.assert_not_called()


@pytest.mark.parametrize("fault", (
    "slow_lobby", "slow_login", "renderer_timeout", "transport_timeout", "not_ready", "stop", "session_lost",
))
def test_normal_cloud_startup_login_wait(monkeypatch, fault):
    from module.game import cloud
    from tasks import game

    elapsed = page_opened_at = 0.0
    logged_in = playing = False
    lobby_clicks = []
    login_probes = []
    qr_requests = []
    probe_failure = {
        "renderer_timeout": TimeoutException("测试渲染器短暂超时"),
        "transport_timeout": ReadTimeoutError(None, None, "测试驱动读取短暂超时"),
    }.get(fault)

    def sleep(seconds):
        nonlocal elapsed
        elapsed += seconds
        if elapsed > 180:
            pytest.fail("云游戏登录模拟超过时间上限")

    clock = SimpleNamespace(monotonic=lambda: elapsed, sleep=sleep)
    for module in (cloud, game, selenium_wait):
        monkeypatch.setattr(module, "time", clock)
    control = PauseController()
    control._enabled = True
    monkeypatch.setattr(control, "_arm_stop_timer", MagicMock())
    monkeypatch.setattr("utils.pause.log", MagicMock())
    for module in (cloud, game):
        monkeypatch.setattr(module, "pause_ctl", control)

    cfg = SimpleNamespace(
        script_path=None, control_backend="cloud", start_game_timeout=1, browser_headless_enable=True,
        browser_headless_restart_on_not_logged_in=False,
        browser_dump_cookies_enable=False, cloud_game_max_queue_time=10,
    )
    controller = CloudGameController(cfg=cfg, logger=MagicMock())
    driver = MagicMock()
    client_config = driver.command_executor._client_config
    client_config.timeout = 120
    element = SimpleNamespace(is_displayed=lambda: True)
    driver.find_element.return_value = element
    marker_after = 30 if fault == "not_ready" else 16

    def entry_state():
        if playing:
            return "game_running"
        if logged_in:
            return "signed_in_lobby"
        if elapsed - page_opened_at < marker_after:
            return None
        return "login" if fault == "slow_login" else "signed_in_lobby"

    def find_elements(by, selector):
        nonlocal probe_failure
        # 计入驱动请求耗时，避免模拟时钟总是恰好落在 Selenium 的轮询截止点。
        if by == By.ID and selector == "mihoyo-login-platform-iframe":
            login_probes.append((elapsed, client_config.timeout))
            sleep(0.01)
            return [element] if entry_state() == "login" else []
        if not selector.startswith("div.user-aid.wel-card__aid"):
            return []
        login_probes.append((elapsed, client_config.timeout))
        age = elapsed - page_opened_at
        if fault == "session_lost" and controller._connect_or_create_browser.call_count == 1:
            raise InvalidSessionIdException("测试会话已断开")
        if fault == "stop" and age >= 8:
            control.request_stop()
            return []
        if probe_failure is not None and age >= 1:
            error, probe_failure = probe_failure, None
            sleep(0.01)
            raise error
        sleep(30 - age if fault == "not_ready" and 29.5 <= age < 30 else 0.01)
        return [element] if entry_state() == "signed_in_lobby" else []

    def execute(script, *_):
        nonlocal playing
        if script == "arguments[0].click();":
            lobby_clicks.append(elapsed)
            playing = True
        if "return entryState();" in script:
            return entry_state()
        return playing

    def open_browser(**_):
        nonlocal page_opened_at
        page_opened_at = elapsed
        controller.driver = driver

    def complete_qr_login(*_):
        nonlocal logged_in
        qr_requests.append((elapsed, entry_state()))
        if entry_state() == "login":
            logged_in = True
        else:
            sleep(10)

    driver.find_elements.side_effect = find_elements
    driver.execute_script.side_effect = execute
    controller._connect_or_create_browser = MagicMock(side_effect=open_browser)
    controller._run_qr_login_flow = MagicMock(side_effect=complete_qr_login)
    controller._get_login_timeout_seconds = MagicMock(return_value=60)
    controller._get_remaining_playtime = MagicMock(return_value=(60, 0))
    controller.try_dump_page = MagicMock()
    controller.stop_game = MagicMock()
    monkeypatch.setattr(game, "cfg", cfg)
    monkeypatch.setattr(game, "cloud_game", controller)
    monkeypatch.setattr(game, "log", MagicMock())
    auto = MagicMock(**{"click_element.return_value": True})
    monkeypatch.setattr(game, "auto", auto)
    monkeypatch.setattr(game, "screen", MagicMock(**{"get_current_screen.return_value": True}))

    if fault == "not_ready":
        with pytest.raises(game.GameStartupUnavailable, match="云游戏页面未就绪"):
            game.start_game()
        assert elapsed == pytest.approx(30)
        last_probe_at, last_probe_timeout = login_probes[-1]
        assert 29.5 <= last_probe_at < 30
        assert last_probe_timeout == pytest.approx(30 - last_probe_at)
    elif fault == "stop":
        with pytest.raises(RunStopRequested):
            game.start_game()
        assert login_probes[-1][0] == elapsed
        assert 8 <= elapsed < 8.6
    else:
        game.start_game()

    assert controller._connect_or_create_browser.call_count == (2 if fault == "session_lost" else 1)
    assert controller.stop_game.call_count == (1 if fault == "session_lost" else 0)
    if fault == "slow_login":
        [(qr_at, marker)] = qr_requests
        assert marker == "login" and 16 <= qr_at < 17
    else:
        assert not qr_requests
    assert client_config.timeout == 120
    if fault in {"not_ready", "stop"}:
        assert controller._preserve_browser_on_exit
        controller._get_login_timeout_seconds.assert_not_called()
        assert not lobby_clicks
        auto.click_element.assert_not_called()
    else:
        [clicked_at] = lobby_clicks
        assert 16 <= clicked_at - page_opened_at < 17
        auto.click_element.assert_called_once()


class TestCloudGameDebugPort(unittest.TestCase):
    def create_controller(self):
        controller = object.__new__(CloudGameController)
        controller.logger = FakeLogger()
        return controller

    def test_find_available_port_prefers_configured_range(self):
        controller = self.create_controller()

        with patch.object(
            controller,
            "_is_port_available",
            side_effect=[False, False, True],
        ):
            port = controller._find_available_port(9222)

        self.assertEqual(port, 9224)
        self.assertEqual(controller.logger.warnings, [])

    def test_port_bind_error_is_preserved_for_diagnostics(self):
        bind_error = OSError(10013, "permission denied")
        socket_context = MagicMock()
        socket_context.__enter__.return_value.bind.side_effect = bind_error

        with patch("module.game.cloud.socket.socket", return_value=socket_context):
            result = CloudGameController._get_port_bind_error(9222)

        self.assertIs(result, bind_error)

    def test_find_available_port_falls_back_to_system_assigned_port(self):
        controller = self.create_controller()

        with (
            patch.object(controller, "_is_port_available", return_value=False),
            patch.object(controller, "_get_system_assigned_port", return_value=49152),
        ):
            port = controller._find_available_port(9222)

        self.assertEqual(port, 49152)
        self.assertEqual(
            controller.logger.warnings,
            ["端口范围 9222-9231 均不可用，将使用系统分配的端口 49152"],
        )

    def test_system_assigned_port_reports_socket_error(self):
        socket_context = MagicMock()
        socket_context.__enter__.return_value.bind.side_effect = OSError(
            10013,
            "permission denied",
        )

        with patch("module.game.cloud.socket.socket", return_value=socket_context):
            with self.assertRaisesRegex(
                RuntimeError,
                r"系统自动分配可用端口失败（错误码 10013:",
            ):
                CloudGameController._get_system_assigned_port()

    def test_system_assigned_port_uses_port_zero(self):
        socket_context = MagicMock()
        socket_context.__enter__.return_value.getsockname.return_value = (
            "127.0.0.1",
            49152,
        )

        with patch("module.game.cloud.socket.socket", return_value=socket_context):
            port = CloudGameController._get_system_assigned_port()

        socket_context.__enter__.return_value.bind.assert_called_once_with(
            ("127.0.0.1", 0)
        )
        self.assertEqual(port, 49152)


class TestCloudGameZeroDuration(unittest.TestCase):
    def test_error_type(self):
        self.assertTrue(issubclass(CloudGameZeroDurationError, RuntimeError))

    def test_enter_cloud_game_raises_zero_duration_error(self):
        controller = object.__new__(CloudGameController)
        controller.driver = MagicMock()
        controller._preserve_browser_on_exit = False
        controller.driver.command_executor._client_config.timeout = 120
        controller.cfg = MagicMock()
        controller.cfg.browser_headless_enable = False
        controller.cfg.browser_dump_cookies_enable = False
        controller.cfg.cloud_game_url = "https://sr.mihoyo.com/cloud"

        controller._check_login = MagicMock(return_value=True)
        controller._get_remaining_playtime = MagicMock(return_value=(0, 0))
        controller.log_info = MagicMock()
        controller.log_warning = MagicMock()
        controller.log_error = MagicMock()
        controller.log_debug = MagicMock()

        with self.assertRaises(CloudGameZeroDurationError):
            controller.enter_cloud_game()

    def test_start_game_zero_duration_stops_browser_without_retry(self):
        import tasks.game

        with patch("tasks.game.cloud_game") as mock_cloud_game, \
             patch("tasks.game.cfg", SimpleNamespace(cloud_game_enable=True)), \
             patch("tasks.game.auto"), \
             patch("tasks.game.log"):

            mock_cloud_game.start_game_process.return_value = True
            mock_cloud_game.is_in_game.return_value = False
            mock_cloud_game.enter_cloud_game.side_effect = CloudGameZeroDurationError("云游戏剩余时长为 0，停止运行")

            with self.assertRaises(CloudGameZeroDurationError):
                tasks.game.start_game()

            self.assertEqual(mock_cloud_game.enter_cloud_game.call_count, 1)
            mock_cloud_game.stop_game.assert_called_once()

    def test_zero_duration_waits_for_next_scheduled_run_in_loop_mode(self):
        import tasks.game

        with patch("tasks.game.cfg") as mock_cfg, \
             patch("tasks.game.notif") as mock_notif, \
             patch("tasks.game.log"), \
             patch("tasks.game.after_finish_is_loop") as mock_wait:

            mock_cfg.after_finish = "Loop"
            mock_cfg.notify_template = {"ErrorOccurred": "发生错误 {error}"}

            self.assertTrue(tasks.game.wait_after_cloud_zero_duration(CloudGameZeroDurationError("时长为 0")))

            mock_notif.flush_batch.assert_called_once()
            mock_wait.assert_called_once_with()

    def test_zero_duration_is_left_to_caller_outside_loop_mode(self):
        import tasks.game

        with patch("tasks.game.cfg") as mock_cfg, \
             patch("tasks.game.notif") as mock_notif, \
             patch("tasks.game.after_finish_is_loop") as mock_wait:

            mock_cfg.after_finish = "None"

            self.assertFalse(tasks.game.wait_after_cloud_zero_duration(CloudGameZeroDurationError("时长为 0")))

            mock_notif.flush_batch.assert_not_called()
            mock_wait.assert_not_called()

    def test_after_finish_is_loop_uses_schedule_without_power_check(self):
        import tasks.game

        with patch("tasks.game.cfg") as mock_cfg, \
             patch("tasks.game.Power") as mock_power, \
             patch("tasks.game.get_game_controller"), \
             patch("tasks.game.Date") as mock_date, \
             patch("tasks.game.is_gui_started", return_value=True), \
             patch("tasks.game.notif"), \
             patch("tasks.game.log"), \
             patch("sys.exit", side_effect=SystemExit(0)):

            mock_cfg.loop_mode = "power"
            mock_cfg.scheduled_time = "4:00"

            with self.assertRaises(SystemExit):
                tasks.game.after_finish_is_loop()

            mock_power.get.assert_not_called()
            mock_date.time_to_seconds.assert_called_once_with("4:00")


def _make_queue_wait_env(monkeypatch, *, preserve_browser=False, max_queue_minutes=60, use_paid=False):
    from module.game import cloud as cloud_module

    now = [0.0]

    def sleep(seconds):
        now[0] += seconds
        assert now[0] <= 7200, "云游戏排队等待模拟超出时间上限"

    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=sleep)
    monkeypatch.setattr(cloud_module, "time", clock)
    monkeypatch.setattr(selenium_wait, "time", clock)

    controller = object.__new__(CloudGameController)
    controller.driver = driver = MagicMock()
    driver.command_executor._client_config.timeout = 120
    controller._webkit_session = None
    controller._preserve_browser_on_exit = preserve_browser
    controller._queue_deadline = None
    controller._entry_request = "sent"
    controller._paid_time = 0
    controller.logger = MagicMock()
    controller.cfg = SimpleNamespace(
        cloud_game_max_queue_time=max_queue_minutes,
        cloud_game_use_paid_time=use_paid,
    )
    controller._wait_game_canvas_ready = MagicMock(return_value=True)
    return controller, driver, now, sleep


def test_read_entry_state_uses_custom_timeout_and_restores_config():
    controller = object.__new__(CloudGameController)
    controller.driver = driver = MagicMock()
    client_config = driver.command_executor._client_config
    client_config.timeout = 120
    seen_timeouts = []

    def execute(_script):
        seen_timeouts.append(client_config.timeout)
        if len(seen_timeouts) == 2:
            raise ReadTimeoutError(None, None, "read timeout")
        return "signed_in_lobby"

    driver.execute_script.side_effect = execute

    assert controller._read_entry_state() == "signed_in_lobby"
    assert client_config.timeout == 120

    with pytest.raises(CloudGameProbeUnready, match="云游戏入口状态读取超时"):
        controller._read_entry_state(timeout=15)

    assert seen_timeouts == [CloudGameController.ENTRY_STATE_PROBE_TIMEOUT, 15.0]
    assert client_config.timeout == 120


def test_wait_in_queue_uses_relaxed_probe_timeout_for_slow_entry_transition(monkeypatch):
    # 复现 #1633：点击进入游戏后约 2 秒触发页面初始化卡顿（单次 execute_script 阻塞 ~11 秒），
    # 队列过渡阶段应使用 15 秒探测超时而不是 3 秒，单次调用即可等到状态就绪，避免命令堆积和重启浏览器。
    controller, driver, now, sleep = _make_queue_wait_env(monkeypatch)
    client_config = driver.command_executor._client_config
    probe_timeouts = []
    polls = [0]

    def execute(script, *_args):
        if script.endswith("return entryState();"):
            polls[0] += 1
            probe_timeouts.append(client_config.timeout)
            if polls[0] <= 4:
                return "signed_in_lobby"
            # 模拟约 10.8 秒的渲染器阻塞：超时为 3 秒时会 ReadTimeoutError，超时为 15 秒时应正常返回
            if client_config.timeout < 11:
                sleep(client_config.timeout)
                raise ReadTimeoutError(None, None, f"read timeout={client_config.timeout}")
            sleep(10.8)
            return "game_loading" if polls[0] == 5 else "game_running"
        return None

    driver.execute_script.side_effect = execute

    assert controller._wait_in_queue(3600) is True
    assert probe_timeouts[0] == CloudGameController.QUEUE_STATE_PROBE_TIMEOUT
    assert probe_timeouts[4] == CloudGameController.QUEUE_STATE_PROBE_TIMEOUT
    assert client_config.timeout == 120
    controller._wait_game_canvas_ready.assert_called_once()


def test_wait_in_queue_retries_transient_probe_timeout_and_slow_queue_popup(monkeypatch):
    # 首次进入过渡期遇到单次 ReadTimeoutError（超过 15 秒）或排队框在 10~30 秒间才出现，都应继续等待并成功进入。
    controller, driver, now, sleep = _make_queue_wait_env(monkeypatch)
    client_config = driver.command_executor._client_config
    timed_out_once = [False]
    queue_wait_errors = [0]

    def execute(script, *_args):
        if script.endswith("return entryState();"):
            if not timed_out_once[0] and now[0] >= 2.0:
                timed_out_once[0] = True
                sleep(client_config.timeout)
                raise ReadTimeoutError(None, None, "read timeout=15")
            if now[0] < 18.0:
                return "signed_in_lobby"
            if now[0] < 25.0:
                return "in_queue"
            return "game_running"
        if "time-hide__text" in script:
            queue_wait_errors[0] += 1
            raise ReadTimeoutError(None, None, "eta read timeout")
        return None

    driver.execute_script.side_effect = execute

    assert controller._wait_in_queue(3600) is True
    assert timed_out_once[0] is True
    assert queue_wait_errors[0] >= 1
    assert client_config.timeout == 120
    assert any("读取云游戏入口状态短暂超时" in call_args.args[0] for call_args in controller.logger.warning.call_args_list)


def test_wait_in_queue_bounds_persistent_probe_timeout_to_entry_window(monkeypatch):
    controller, driver, now, sleep = _make_queue_wait_env(monkeypatch)
    client_config = driver.command_executor._client_config
    observed_timeouts = []

    def execute(script, *_args):
        if script.endswith("return entryState();"):
            observed_timeouts.append(client_config.timeout)
            sleep(client_config.timeout)
            raise ReadTimeoutError(None, None, "persistent timeout")
        return None

    driver.execute_script.side_effect = execute

    assert controller._wait_in_queue(3600) is False
    assert now[0] == pytest.approx(CloudGameController.QUEUE_ENTRY_WAIT_TIMEOUT)
    assert len(observed_timeouts) == 2
    assert observed_timeouts[0] == pytest.approx(CloudGameController.QUEUE_STATE_PROBE_TIMEOUT)
    assert observed_timeouts[1] == pytest.approx(CloudGameController.QUEUE_ENTRY_WAIT_TIMEOUT - 15.5)
    assert client_config.timeout == 120
    assert any("云游戏入口状态读取持续超时" in call_args.args[0] for call_args in controller.logger.error.call_args_list)


def test_wait_in_queue_raises_queue_timeout_when_remaining_time_shorter_than_entry_window(monkeypatch):
    controller, driver, now, sleep = _make_queue_wait_env(monkeypatch)
    client_config = driver.command_executor._client_config

    def execute(script, *_args):
        if script.endswith("return entryState();"):
            sleep(client_config.timeout)
            raise ReadTimeoutError(None, None, "timeout")
        return None

    driver.execute_script.side_effect = execute

    with pytest.raises(CloudGameQueueTimeoutError, match="云游戏排队已达到等待时限"):
        controller._wait_in_queue(20)
    assert now[0] == pytest.approx(20.0)
    assert client_config.timeout == 120


def test_wait_in_queue_loop_tolerates_transient_probe_timeout_in_normal_mode(monkeypatch):
    controller, driver, now, sleep = _make_queue_wait_env(monkeypatch, preserve_browser=False)
    client_config = driver.command_executor._client_config
    loop_polls = [0]

    def execute(script, *_args):
        if script.endswith("return entryState();"):
            loop_polls[0] += 1
            if loop_polls[0] == 1:
                return "game_loading"
            if loop_polls[0] in (2, 3):
                sleep(client_config.timeout)
                raise ReadTimeoutError(None, None, "loading stall")
            return "game_running"
        return None

    driver.execute_script.side_effect = execute

    assert controller._wait_in_queue(3600) is True
    assert loop_polls[0] == 4
    assert client_config.timeout == 120


def test_wait_in_queue_loop_aborts_after_consecutive_probe_timeouts(monkeypatch):
    controller, driver, now, sleep = _make_queue_wait_env(monkeypatch, preserve_browser=False)
    client_config = driver.command_executor._client_config
    loop_polls = [0]

    def execute(script, *_args):
        if script.endswith("return entryState();"):
            loop_polls[0] += 1
            if loop_polls[0] == 1:
                return "game_loading"
            sleep(client_config.timeout)
            raise ReadTimeoutError(None, None, "frozen renderer")
        return None

    driver.execute_script.side_effect = execute

    assert controller._wait_in_queue(3600) is False
    # 1 次成功进入 game_loading + (QUEUE_LOOP_PROBE_MAX_FAILURES + 1) 次连续超时后熔断
    assert loop_polls[0] == 1 + CloudGameController.QUEUE_LOOP_PROBE_MAX_FAILURES + 1
    assert client_config.timeout == 120


def test_click_enter_game_ignores_transient_probe_timeout_inside_wait(monkeypatch):
    from module.game import cloud as cloud_module

    now = [0.0]
    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    monkeypatch.setattr(cloud_module, "time", clock)
    monkeypatch.setattr(selenium_wait, "time", clock)

    controller = object.__new__(CloudGameController)
    controller.driver = driver = MagicMock()
    driver.command_executor._client_config.timeout = 120
    controller.logger = MagicMock()
    controller._entry_request = None
    controller._queue_deadline = None

    button = SimpleNamespace(is_displayed=lambda: True)
    driver.find_elements.return_value = []
    driver.find_element.return_value = button

    state_calls = [0]
    clicked = []

    def execute(script, *args):
        if script.endswith("return entryState();"):
            state_calls[0] += 1
            if state_calls[0] == 2:
                raise ReadTimeoutError(None, None, "brief probe timeout")
            return "signed_in_lobby"
        if script == "arguments[0].click();":
            clicked.append(args[0])
            return True
        return None

    driver.execute_script.side_effect = execute

    assert controller._click_enter_game(timeout=5) is True
    assert clicked == [button]
    assert driver.command_executor._client_config.timeout == 120


def test_pc_queue_selection_supports_hide_info_items_and_class_fallback(monkeypatch):
    """PC 端选队脚本需兼容 .coin-prior-choose-item（含 hide-info）与 .clg-coin-prior-choose-dialog。"""
    controller, driver, _now, _sleep = _make_queue_wait_env(monkeypatch, preserve_browser=False)
    controller.cfg = SimpleNamespace(cloud_game_use_paid_time=False)
    controller._paid_time = 0
    controller._wait_game_canvas_ready = MagicMock(return_value=True)

    select_scripts = []
    states = iter(["select_queue", "game_running"])

    def execute(script, *args):
        if script.endswith("return entryState();"):
            assert ".clg-coin-prior-choose-dialog" in script
            return next(states, "game_running")
        if "coin-prior-choose-item" in script:
            select_scripts.append((script, args))
            return None
        return True

    driver.execute_script.side_effect = execute

    assert controller._wait_in_queue(300) is True
    assert len(select_scripts) == 1
    script, args = select_scripts[0]
    assert ".clg-coin-prior-choose-dialog" in script
    assert ".coin-prior-choose-item, .coin-prior-choose-item-include-info" in script
    assert args == (1,)


def test_pc_time_insufficient_dialog_ignores_hidden_and_paid_confirm_dialog():
    """PC 端时长不足检测应跳过隐藏节点，且不得把含「无法消耗免费时长」的付费二次确认弹窗误判为时长不足。"""
    controller = object.__new__(CloudGameController)
    controller.driver = MagicMock()

    controller.driver.find_elements.return_value = [
        SimpleNamespace(is_displayed=lambda: False, text="星云币时长不足"),
        SimpleNamespace(
            is_displayed=lambda: True,
            text="是否使用星云币时长进入游戏 使用后可优先排队进入游戏，本次游戏仅可使用星云币时长，无法消耗免费时长",
        ),
    ]
    assert controller._check_time_insufficient_dialog() is False

    controller.driver.find_elements.return_value = [
        SimpleNamespace(is_displayed=lambda: False, text="星云币时长不足"),
        SimpleNamespace(is_displayed=lambda: True, text="本次游戏享受了星云币专属优先通道，无法消耗免费时长"),
    ]
    assert controller._check_time_insufficient_dialog() is True


def test_pc_stop_game_leaves_queue_before_closing_browser_and_resets_state(monkeypatch):
    """PC 端 stop_game 关闭浏览器前若在排队，应先走退出排队确认流程，并重置队列等待状态。"""
    from module.game import cloud as cloud_module

    now = [0.0]
    sleeps = []
    monkeypatch.setattr(cloud_module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(cloud_module.time, "sleep", lambda s: (sleeps.append(s), now.__setitem__(0, now[0] + s)))

    controller = object.__new__(CloudGameController)
    controller._use_webkit = lambda: False
    controller.logger = MagicMock()
    controller._queue_deadline = 999.0
    controller._entry_request = "sent"
    controller._paid_time = 60
    controller.close_all_m7a_browser = MagicMock(return_value=[])

    driver = MagicMock()
    driver.command_executor._client_config.timeout = 120
    events = []
    responses = iter([
        {"ok": True, "action": "clicked_quit", "queuing": True},
        {"ok": True, "action": "confirm_leave_queue", "queuing": False},
    ])

    def exec_script(script, *_args):
        if "退出排队后再次进入将重新排队" in script:
            res = next(responses)
            events.append(("leave_step", res["action"]))
            return res
        return None

    driver.execute_script.side_effect = exec_script
    driver.execute.side_effect = lambda cmd: events.append(("driver_execute", cmd))
    driver.quit.side_effect = lambda: events.append(("driver_quit", None))
    controller.driver = driver

    with patch.object(os.path, "exists", return_value=False):
        assert controller.stop_game() is True

    assert events[0] == ("leave_step", "clicked_quit")
    assert events[1] == ("leave_step", "confirm_leave_queue")
    assert events[2][0] == "driver_execute"
    assert events[3] == ("driver_quit", None)
    assert any(s >= 0.5 for s in sleeps), "确认退排后应留出短暂窗口让 leaveDispatchQueue 请求发出"
    assert controller.driver is None
    assert controller._queue_deadline is None
    assert controller._entry_request is None
    assert controller._paid_time == 0
    assert driver.command_executor._client_config.timeout == 120


def test_pc_queue_unlimited_waits_past_120_minutes_without_timeout(monkeypatch):
    """cloud_game_max_queue_time=0 表示无限制排队：超过 120 分钟不主动超时，排进后正常进入游戏。"""
    import math
    from module.game import cloud as cloud_module

    now = [0.0]

    def fake_sleep(seconds):
        assert math.isfinite(seconds) and seconds >= 0
        now[0] += seconds

    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=fake_sleep)
    monkeypatch.setattr(cloud_module, "time", clock)
    monkeypatch.setattr(selenium_wait, "time", clock)

    controller = object.__new__(CloudGameController)
    controller.driver = driver = MagicMock()
    driver.command_executor._client_config.timeout = 120
    controller._webkit_session = None
    controller._preserve_browser_on_exit = False
    controller._queue_deadline = None
    controller._entry_request = "sent"
    controller._paid_time = 0
    controller.logger = MagicMock()
    controller.cfg = SimpleNamespace(cloud_game_max_queue_time=0, cloud_game_use_paid_time=False)
    controller._wait_game_canvas_ready = MagicMock(return_value=True)
    controller._confirm_viewport_resolution = MagicMock()

    polls = [0]
    saw_inf_deadline = []

    def execute(script, *_args):
        if script.endswith("return entryState();"):
            polls[0] += 1
            if polls[0] <= 3:
                saw_inf_deadline.append(controller._queue_deadline)
                now[0] += 3600.0  # 累计推进 3 小时（> 120 分钟）
                return "in_queue"
            return "game_running"
        return None

    driver.execute_script.side_effect = execute

    assert controller._finish_cloud_entry() is True
    assert now[0] > 7200.0
    assert saw_inf_deadline and all(math.isinf(d) for d in saw_inf_deadline)
    assert controller._queue_deadline is None
    controller._wait_game_canvas_ready.assert_called_once()
    controller._confirm_viewport_resolution.assert_called_once()


def test_pc_change_auto_battle_fetches_uid_on_first_launch_and_merges_existing():
    """PC 云游戏：首次无 App_LastUserID 时通过网页接口补全 UID，切号时合并写入，失败静默降级且日志不泄露 UID。"""
    import json

    storage: dict[str, str] = {}
    async_calls: list[tuple] = []

    def make_driver(async_result):
        driver = MagicMock()
        driver.command_executor._client_config.timeout = 120

        def exec_sync(script, *args):
            if "localStorage.getItem('cg_hkrpg_cn_cloudData')" in script:
                return storage.get("cg_hkrpg_cn_cloudData")
            if "localStorage.setItem('cg_hkrpg_cn_cloudData'" in script:
                storage["cg_hkrpg_cn_cloudData"] = args[0]
                return None
            return None

        def exec_async(script, *args):
            async_calls.append((script, args))
            if isinstance(async_result, Exception):
                raise async_result
            return async_result

        driver.execute_script.side_effect = exec_sync
        driver.execute_async_script.side_effect = exec_async
        return driver

    controller = object.__new__(CloudGameController)
    controller._webkit_session = None
    controller.cfg = SimpleNamespace(browser_type="integrated", auto_battle_detect_enable=True)
    controller.logger = MagicMock()

    # 1. 登录前 fetch_uid=False：不触发异步请求，不输出“下次启动时自动配置”提示
    controller.driver = make_driver(["100000001"])
    controller.change_auto_battle(True, fetch_uid=False)
    assert async_calls == []
    saved = json.loads(json.loads(storage["cg_hkrpg_cn_cloudData"])["value"]["RPGCloudSave"])
    assert saved["IntDicts"]["OtherSettings_AutoBattleOpen"] == 1
    assert saved["IntDicts"]["OtherSettings_IsSaveBattleSpeed"] == 1
    assert "User_100000001_SpeedUpOpen" not in saved["IntDicts"]
    controller.logger.info.assert_not_called()

    # 2. 登录后 fetch_uid=True：首次无 App_LastUserID，应补全 UID 写入二倍速，且日志不泄露明文 UID
    controller.driver = make_driver(["100000001", "0", "bad", "100000001"])
    controller.change_auto_battle(True, fetch_uid=True)
    assert len(async_calls) == 1
    assert async_calls[0][1][0] == CloudGameController.GAME_ROLES_API_URL
    saved = json.loads(json.loads(storage["cg_hkrpg_cn_cloudData"])["value"]["RPGCloudSave"])
    assert saved["IntDicts"]["User_100000001_SpeedUpOpen"] == 1
    assert "User_0_SpeedUpOpen" not in saved["IntDicts"]
    assert "App_LastUserID" not in saved["IntDicts"]
    for call_args in controller.logger.debug.call_args_list + controller.logger.info.call_args_list:
        assert "100000001" not in str(call_args)

    # 3. 切号场景：保留已有 App_LastUserID 同时为新账号写入二倍速
    saved["IntDicts"]["App_LastUserID"] = 100000001
    storage["cg_hkrpg_cn_cloudData"] = json.dumps({"value": {"RPGCloudSave": json.dumps(saved)}})
    controller.driver = make_driver(["100000002"])
    controller.change_auto_battle(True, fetch_uid=True)
    saved = json.loads(json.loads(storage["cg_hkrpg_cn_cloudData"])["value"]["RPGCloudSave"])
    assert saved["IntDicts"]["App_LastUserID"] == 100000001
    assert saved["IntDicts"]["User_100000001_SpeedUpOpen"] == 1
    assert saved["IntDicts"]["User_100000002_SpeedUpOpen"] == 1

    # 4. 首次无 UID 且异步请求抛错：静默降级不抛错，并给出提示
    storage.clear()
    controller.logger.reset_mock()
    controller.driver = make_driver(RuntimeError("network error"))
    controller.change_auto_battle(True, fetch_uid=True)
    saved = json.loads(json.loads(storage["cg_hkrpg_cn_cloudData"])["value"]["RPGCloudSave"])
    assert saved["IntDicts"]["OtherSettings_AutoBattleOpen"] == 1
    assert controller.logger.info.called


def test_pc_fetch_game_uids_js_executes_cleanly_in_node():
    """在真实 Node.js 引擎里校验 PC 端 _FETCH_GAME_UIDS_SCRIPT 的解析、过滤、去重与超时降级。"""
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js 不可用")

    runner = r"""
const scriptBody = process.argv[1];
const fn = new Function(scriptBody);

function runCase(fetchImpl, timeoutMs) {
  return new Promise((resolve) => {
    global.fetch = fetchImpl;
    fn('https://api-takumi.mihoyo.com/binding/api/getUserGameRolesByCookie?game_biz=hkrpg_cn', timeoutMs, resolve);
  });
}

(async () => {
  const ok = await runCase(async (url, opts) => {
    if (opts.credentials !== 'include') throw new Error('missing credentials');
    return {
      ok: true,
      async json() {
        return {
          retcode: 0,
          data: {
            list: [
              { game_biz: 'hkrpg_cn', game_uid: '100000001' },
              { game_biz: 'hk4e_cn', game_uid: '100000099' },
              { game_biz: 'hkrpg_cn', game_uid: '100000002' },
              { game_biz: 'hkrpg_cn', game_uid: '100000001' },
              { game_biz: 'hkrpg_cn', game_uid: '0' },
              { game_biz: 'hkrpg_cn', game_uid: 'not_a_uid' },
            ],
          },
        };
      },
    };
  }, 1000);

  const notLoggedIn = await runCase(async () => ({
    ok: true,
    async json() { return { retcode: -100, data: null }; },
  }), 1000);

  let aborted = false;
  const timedOut = await runCase((_url, opts) => new Promise((_resolve, reject) => {
    if (opts && opts.signal) {
      opts.signal.addEventListener('abort', () => { aborted = true; reject(new Error('aborted')); });
    }
  }), 40);

  process.stdout.write(JSON.stringify({ ok, notLoggedIn, timedOut, aborted }));
})();
"""
    proc = subprocess.run(
        [node, "-e", runner, CloudGameController._FETCH_GAME_UIDS_SCRIPT],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=15,
    )
    out = json.loads(proc.stdout)
    assert out["ok"] == ["100000001", "100000002"]
    assert out["notLoggedIn"] == []
    assert out["timedOut"] == []
    assert out["aborted"] is True


def test_pc_enter_cloud_game_syncs_auto_battle_with_fetch_uid_before_click():
    """enter_cloud_game 确认登录且时长充足后，应在点击进入游戏前以 fetch_uid=True 同步二倍速配置。"""
    order: list[str] = []
    controller = object.__new__(CloudGameController)
    controller._webkit_session = None
    controller._preserve_browser_on_exit = False
    controller.driver = MagicMock()
    controller.logger = MagicMock()
    controller.cfg = SimpleNamespace(
        browser_type="integrated",
        browser_dump_cookies_enable=False,
        cloud_game_use_paid_time=False,
        cloud_game_max_queue_time=10,
        game_optimization_enable=True,
        auto_battle_detect_enable=True,
    )
    controller._read_entry_state = MagicMock(return_value="signed_in_lobby")
    controller._check_login = MagicMock(return_value=True)
    controller._get_remaining_playtime = MagicMock(return_value=(0, 60))
    controller.change_auto_battle = MagicMock(side_effect=lambda status, *, fetch_uid=False: order.append(f"sync:{status}:{fetch_uid}"))
    controller._click_enter_game = MagicMock(side_effect=lambda **_kw: order.append("click") or True)
    controller._finish_cloud_entry = MagicMock(return_value=True)

    assert controller.enter_cloud_game() is True
    assert order == ["sync:True:True", "click"]


def test_pc_keep_playing_throttles_forwards_degrades_and_runs_in_take_screenshot(monkeypatch):
    """PC 云游戏：抓帧期应节流发送保活信号（含免费时长模式），支持 force/重置/WebKit 转发与异常降级。"""
    from module.game import cloud as cloud_module
    from utils.pause import RunStopRequested

    now = [100.0]
    monkeypatch.setattr(cloud_module.time, "monotonic", lambda: now[0])

    controller = object.__new__(CloudGameController)
    controller._webkit_session = None
    controller.logger = MagicMock()
    controller.cfg = SimpleNamespace(browser_type="integrated", cloud_game_use_paid_time=False)

    driver = MagicMock()
    driver.command_executor._client_config.timeout = 120
    observed_timeouts: list[float] = []

    def exec_script(script, *_args):
        assert script is CloudGameController._KEEP_PLAYING_SCRIPT
        observed_timeouts.append(driver.command_executor._client_config.timeout)
        return {"ok": True, "sent": True, "via": "pinia.onAnyAction"}

    driver.execute_script.side_effect = exec_script
    controller.driver = driver
    controller._take_browser_screenshot = MagicMock(return_value=b"frame")

    # 1. 免费时长模式（cloud_game_use_paid_time=False）抓帧同样触发保活，并临时收紧超时后恢复
    assert controller.take_screenshot() == b"frame"
    assert driver.execute_script.call_count == 1
    assert observed_timeouts == [3.0]
    assert driver.command_executor._client_config.timeout == 120

    # 2. 节流窗口内不重复发送
    now[0] += 30.0
    assert controller.take_screenshot() == b"frame"
    assert driver.execute_script.call_count == 1

    # 3. 到达 60 秒后再次发送
    now[0] += 30.0
    assert controller.take_screenshot() == b"frame"
    assert driver.execute_script.call_count == 2

    # 4. force=True 与 reset_queue_wait() 均可突破/重置节流
    assert controller.keep_playing(force=True) is True
    assert driver.execute_script.call_count == 3
    controller.reset_queue_wait()
    assert controller.keep_playing() is True
    assert driver.execute_script.call_count == 4

    # 5. 普通异常静默降级不中断截图，RunStopRequested 正常上抛
    driver.execute_script.side_effect = RuntimeError("transient webdriver error")
    assert controller.keep_playing(force=True) is False
    assert driver.command_executor._client_config.timeout == 120

    driver.execute_script.side_effect = RunStopRequested()
    with pytest.raises(RunStopRequested):
        controller.keep_playing(force=True)

    # 6. WebKit 模式直接转发给 WebKitCloudSession
    webkit_session = MagicMock()
    webkit_session.is_connected.return_value = True
    webkit_session.keep_playing.return_value = True
    controller._webkit_session = webkit_session
    assert controller.keep_playing(force=True) is True
    webkit_session.keep_playing.assert_called_once_with(force=True)


def test_pc_keep_playing_js_executes_cleanly_in_node():
    """在真实 Node.js 引擎里验证 PC 端 _KEEP_PLAYING_SCRIPT 的 Pinia、断连保护与 SDK 回退路径。"""
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js 不可用")

    runner = r"""
const vm = require('vm');
const scriptBody = process.argv[1];

function runCase(opts) {
  const piniaCalls = [];
  const sdkCalls = [];
  const sdkObj = opts.withSdk ? {
    mouseMove() {},
    keepPlaying() { sdkCalls.push('keepPlaying'); },
  } : null;

  const stores = new Map();
  if (opts.clientStore) {
    stores.set('client', opts.clientStore(piniaCalls));
  }
  const appEl = opts.noApp ? null : {
    __vue_app__: { config: { globalProperties: { $pinia: { _s: stores } } } },
  };
  const chunks = [];
  if (sdkObj) {
    chunks.push = function (chunk) {
      const cb = chunk[2];
      cb({ c: { 101: { exports: { default: { sdk: sdkObj } } } } });
      return 1;
    };
  }
  const sandbox = {
    window: { webpackChunkcloudgame_web_app: sdkObj ? chunks : undefined },
    document: { querySelector: (sel) => (sel === '#app' ? appEl : null) },
    Symbol, Object, Array, Number, String, Boolean, Math, Date, Error, Map,
  };
  sandbox.window.window = sandbox.window;
  sandbox.window.document = sandbox.document;
  const fn = vm.runInNewContext('(function(){\n' + scriptBody + '\n})', sandbox);
  const res = fn();
  return { res, piniaCalls, sdkCalls };
}

// 1. 已连接：走 Pinia client.onAnyAction(true, false, true)
const c1 = runCase({
  withSdk: true,
  clientStore: (calls) => ({
    isConnect: true,
    onAnyAction(a, b, c) { calls.push([a, b, c]); },
  }),
});

// 2. 未连接（大厅/排队/断连）：直接返回 not_connected，绝不回退 SDK
const c2 = runCase({
  withSdk: true,
  clientStore: (calls) => ({
    isConnect: false,
    onAnyAction(a, b, c) { calls.push([a, b, c]); },
  }),
});

// 3. Pinia 缺少 onAnyAction：回退 webpack 缓存中的 SDK.keepPlaying()
const c3 = runCase({
  withSdk: true,
  clientStore: () => ({ isConnect: true }),
});

// 4. Pinia onAnyAction 抛错：回退 SDK.keepPlaying()
const c4 = runCase({
  withSdk: true,
  clientStore: () => ({
    isConnect: true,
    onAnyAction() { throw new Error('boom'); },
  }),
});

// 5. 均不可用：安全返回 unavailable
const c5 = runCase({ withSdk: false, noApp: true });

process.stdout.write(JSON.stringify({ c1, c2, c3, c4, c5 }));
"""
    proc = subprocess.run(
        [node, "-e", runner, CloudGameController._KEEP_PLAYING_SCRIPT],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=15,
    )
    out = json.loads(proc.stdout)
    assert out["c1"]["res"] == {"ok": True, "sent": True, "via": "pinia.onAnyAction"}
    assert out["c1"]["piniaCalls"] == [[True, False, True]]
    assert out["c1"]["sdkCalls"] == []

    assert out["c2"]["res"] == {"ok": True, "sent": False, "via": "not_connected"}
    assert out["c2"]["piniaCalls"] == []
    assert out["c2"]["sdkCalls"] == []

    assert out["c3"]["res"] == {"ok": True, "sent": True, "via": "sdk.keepPlaying"}
    assert out["c3"]["sdkCalls"] == ["keepPlaying"]

    assert out["c4"]["res"] == {"ok": True, "sent": True, "via": "sdk.keepPlaying"}
    assert out["c4"]["sdkCalls"] == ["keepPlaying"]

    assert out["c5"]["res"] == {"ok": True, "sent": False, "via": "unavailable"}





