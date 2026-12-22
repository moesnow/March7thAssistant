import os
import pytest
from utils.console import is_gui_started, is_docker_started, should_skip_pause


class TestConsole:
    def test_is_gui_started_true(self, monkeypatch):
        monkeypatch.setenv("MARCH7TH_GUI_STARTED", "true")
        assert is_gui_started() is True

    def test_is_gui_started_false(self, monkeypatch):
        monkeypatch.delenv("MARCH7TH_GUI_STARTED", raising=False)
        assert is_gui_started() is False

    def test_is_gui_started_case_insensitive(self, monkeypatch):
        monkeypatch.setenv("MARCH7TH_GUI_STARTED", "TRUE")
        assert is_gui_started() is True

    def test_is_docker_started_true(self, monkeypatch):
        monkeypatch.setenv("MARCH7TH_DOCKER_STARTED", "true")
        assert is_docker_started() is True

    def test_is_docker_started_tolerant(self, monkeypatch):
        for value in ("true", "TRUE", "1"):
            monkeypatch.setenv("MARCH7TH_DOCKER_STARTED", value)
            assert is_docker_started() is True, f"{value!r} 应被认可"

    def test_is_docker_started_false(self, monkeypatch):
        monkeypatch.delenv("MARCH7TH_DOCKER_STARTED", raising=False)
        assert is_docker_started() is False

    def test_should_skip_pause_gui(self, monkeypatch):
        monkeypatch.setenv("MARCH7TH_GUI_STARTED", "true")
        monkeypatch.delenv("MARCH7TH_DOCKER_STARTED", raising=False)
        monkeypatch.delenv("MARCH7TH_NON_INTERACTIVE", raising=False)
        assert should_skip_pause() is True

    def test_should_skip_pause_docker(self, monkeypatch):
        monkeypatch.delenv("MARCH7TH_GUI_STARTED", raising=False)
        monkeypatch.setenv("MARCH7TH_DOCKER_STARTED", "true")
        monkeypatch.delenv("MARCH7TH_NON_INTERACTIVE", raising=False)
        assert should_skip_pause() is True

    def test_should_skip_pause_neither(self, monkeypatch):
        monkeypatch.delenv("MARCH7TH_GUI_STARTED", raising=False)
        monkeypatch.delenv("MARCH7TH_DOCKER_STARTED", raising=False)
        monkeypatch.delenv("MARCH7TH_NON_INTERACTIVE", raising=False)
        assert should_skip_pause() is False


class TestGuiStartedEnvContract:
    """读写契约：所有 MARCH7TH_GUI_STARTED 写入方的值必须被 is_gui_started 认可。

    一旦失配（如历史上的 "1" vs "true"），GUI 启动的子进程会被误判为终端程序，
    报错路径的 pause_on_error() 阻塞在 input() 上，GUI 侧表现为任务永不结束。
    读端现为宽容写法（"true"/"1" 均认可），写端统一写 "true"。
    """

    def test_all_written_values_are_recognized(self, monkeypatch):
        import re
        from pathlib import Path
        source = (Path(__file__).resolve().parents[2] / 'app' / 'content' / 'run_controller.py').read_text(encoding='utf-8')
        written = re.findall(r'env\.insert\("MARCH7TH_GUI_STARTED", "([^"]+)"\)', source)
        assert written, "app/run_controller.py 中应存在 MARCH7TH_GUI_STARTED 写入点"
        for value in written:
            monkeypatch.setenv("MARCH7TH_GUI_STARTED", value)
            assert is_gui_started() is True, f"写入值 {value!r} 未被 is_gui_started() 认可"

    def test_tolerant_reader_accepts_both_styles(self, monkeypatch):
        # 宽容写法："true"/"1" 两种风格都认可（覆盖历史写入方）
        for value in ("true", "TRUE", "1"):
            monkeypatch.setenv("MARCH7TH_GUI_STARTED", value)
            assert is_gui_started() is True, f"{value!r} 应被认可"

    def test_unrecognized_values_are_false(self, monkeypatch):
        for value in ("", "0", "false", "yes"):
            monkeypatch.setenv("MARCH7TH_GUI_STARTED", value)
            assert is_gui_started() is False, f"{value!r} 不应被认可"


class TestNonInteractive:
    """非交互模式（--non-interactive / MARCH7TH_NON_INTERACTIVE）：脚本、计划任务与 AI Agent 运行时不等待回车。"""

    @pytest.fixture(autouse=True)
    def _clean_env(self, monkeypatch):
        for name in ("MARCH7TH_GUI_STARTED", "MARCH7TH_DOCKER_STARTED", "MARCH7TH_NON_INTERACTIVE"):
            monkeypatch.delenv(name, raising=False)

    def test_flag_values(self, monkeypatch):
        from utils.console import is_non_interactive
        assert is_non_interactive() is False
        for value in ("1", "true", "TRUE"):
            monkeypatch.setenv("MARCH7TH_NON_INTERACTIVE", value)
            assert is_non_interactive() is True
        monkeypatch.setenv("MARCH7TH_NON_INTERACTIVE", "0")
        assert is_non_interactive() is False

    def test_skips_every_pause(self, monkeypatch):
        import builtins
        from utils import console

        monkeypatch.setenv("MARCH7TH_NON_INTERACTIVE", "1")
        assert should_skip_pause() is True

        def fail_input(*args, **kwargs):
            raise AssertionError("非交互模式下不应等待输入")

        monkeypatch.setattr(builtins, "input", fail_input)
        console.pause_always()
        console.pause_and_continue()
        with pytest.raises(SystemExit) as exc:
            console.pause_and_retry()
        assert exc.value.code == 1


@pytest.mark.parametrize("parent,create,expected_allocate", [
    (True, False, False),
    (False, False, False),
    (False, True, True),
])
def test_launcher_connects_missing_output(monkeypatch, parent, create, expected_allocate):
    import ctypes
    from types import SimpleNamespace
    from unittest.mock import Mock
    from utils import console

    kernel32 = Mock()
    kernel32.GetConsoleWindow.return_value = 0
    kernel32.AttachConsole.return_value = parent
    kernel32.AllocConsole.return_value = True
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=kernel32), raising=False)
    redirected = object()
    streams = SimpleNamespace(platform="win32", stdout=redirected, stderr=None)
    monkeypatch.setattr(console, "sys", streams)
    open_output = Mock()
    monkeypatch.setattr(console, "open", open_output, raising=False)

    console.connect_launcher_console(create=create)

    assert streams.stdout is redirected
    kernel32.AttachConsole.assert_called_once_with(-1)
    assert kernel32.AllocConsole.called == expected_allocate
    if parent or expected_allocate:
        assert streams.stderr is open_output.return_value
    else:
        assert streams.stderr is None
        open_output.assert_not_called()


def test_redirected_launcher_leaves_pipes_intact(monkeypatch):
    import ctypes
    from types import SimpleNamespace
    from utils import console

    streams = SimpleNamespace(platform="win32", stdout=object(), stderr=object())
    monkeypatch.setattr(console, "sys", streams)
    monkeypatch.setattr(ctypes, "windll", None, raising=False)
    console.connect_launcher_console(create=True)


class TestMinimizeConsoleWindow:
    def test_minimizes_without_activation(self, monkeypatch):
        """免 UAC 计划任务启动的管理员进程：与 UAC 启动的窗口一致（SW_SHOWMINNOACTIVE）"""
        import ctypes
        import sys
        from types import SimpleNamespace
        from utils import console

        calls = []
        fake = SimpleNamespace(kernel32=SimpleNamespace(GetConsoleWindow=lambda: 1234),
                               user32=SimpleNamespace(ShowWindow=lambda hwnd, cmd: calls.append((hwnd, cmd))))
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(ctypes, "windll", fake, raising=False)
        console.minimize_console_window()
        assert calls == [(1234, 7)]

    def test_no_console_window(self, monkeypatch):
        import ctypes
        import sys
        from types import SimpleNamespace
        from utils import console

        fake = SimpleNamespace(kernel32=SimpleNamespace(GetConsoleWindow=lambda: 0),
                               user32=SimpleNamespace(ShowWindow=lambda hwnd, cmd: pytest.fail("没有控制台窗口时不应调用")))
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(ctypes, "windll", fake, raising=False)
        console.minimize_console_window()
