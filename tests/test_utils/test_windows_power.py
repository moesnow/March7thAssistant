import os
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from utils import windows_power


@pytest.fixture
def power(monkeypatch):
    api = Mock()
    api.PowerCreateRequest.return_value = 123
    monkeypatch.setattr(windows_power, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(windows_power, "_kernel32", lambda: api)
    monkeypatch.setattr(windows_power.ctypes, "get_last_error", lambda: 5, raising=False)
    monkeypatch.setattr(windows_power.ctypes, "WinError", lambda code: OSError(code, "测试错误"), raising=False)
    return windows_power.WindowsSystemPowerRequest(), api, Mock()


def test_only_requests_system_power_and_releases_once(power):
    request, api, log = power
    request.acquire(log)
    request.acquire(log)
    context = api.PowerCreateRequest.call_args.args[0]._obj
    assert (context.version, context.flags) == (0, 1)
    assert context.reason.simple == "三月七助手正在执行游戏任务"

    request.release(log)
    request.release(log)
    assert api.mock_calls[1:] == [
        call.PowerSetRequest(123, 1),
        call.PowerClearRequest(123, 1),
        call.CloseHandle(123),
    ]
    log.warning.assert_not_called()


def test_failed_request_closes_handle_and_can_retry(power):
    request, api, log = power
    api.PowerSetRequest.return_value = False
    request.acquire(log)
    request.release(log)

    api.CloseHandle.assert_called_once_with(123)
    api.PowerClearRequest.assert_not_called()
    log.warning.assert_called_once()

    api.PowerSetRequest.return_value = True
    request.acquire(log)
    request.release(log)
    api.PowerClearRequest.assert_called_once_with(123, 1)


def test_clear_failure_still_closes_handle(power):
    request, api, log = power
    request.acquire(log)
    api.PowerClearRequest.return_value = False
    request.release(log)

    api.CloseHandle.assert_called_once_with(123)
    log.warning.assert_called_once()


def test_non_windows_leaves_native_api_unused(power, monkeypatch):
    request, api, log = power
    monkeypatch.setattr(windows_power.sys, "platform", "linux")
    request.acquire(log)
    request.release(log)

    assert not api.mock_calls


def test_macos_acquires_caffeinate_once_and_releases_once(monkeypatch):
    proc = Mock()
    proc.poll.return_value = None
    popen = Mock(return_value=proc)
    monkeypatch.setattr(windows_power.sys, "platform", "darwin")
    monkeypatch.setattr(windows_power.subprocess, "Popen", popen)

    request, log = windows_power.WindowsSystemPowerRequest(), Mock()
    request.acquire(log)
    request.acquire(log)

    popen.assert_called_once_with(
        ["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    request.release(log)
    request.release(log)
    proc.terminate.assert_called_once_with()
    proc.wait.assert_called_once_with(timeout=windows_power._CAFFEINATE_WAIT_TIMEOUT)
    proc.kill.assert_not_called()
    log.warning.assert_not_called()


def test_macos_reacquires_if_caffeinate_exited_early(monkeypatch):
    first, second = Mock(), Mock()
    first.poll.return_value = 1
    second.poll.return_value = None
    popen = Mock(side_effect=[first, second])
    monkeypatch.setattr(windows_power.sys, "platform", "darwin")
    monkeypatch.setattr(windows_power.subprocess, "Popen", popen)

    request, log = windows_power.WindowsSystemPowerRequest(), Mock()
    request.acquire(log)
    request.acquire(log)

    assert popen.call_count == 2
    request.release(log)
    first.terminate.assert_not_called()
    second.terminate.assert_called_once_with()


def test_macos_popen_failure_warns_and_can_retry(monkeypatch):
    proc = Mock()
    proc.poll.return_value = None
    popen = Mock(side_effect=[OSError("missing caffeinate"), proc])
    monkeypatch.setattr(windows_power.sys, "platform", "darwin")
    monkeypatch.setattr(windows_power.subprocess, "Popen", popen)

    request, log = windows_power.WindowsSystemPowerRequest(), Mock()
    request.acquire(log)
    request.release(log)

    log.warning.assert_called_once()
    proc.terminate.assert_not_called()

    request.acquire(log)
    request.release(log)
    proc.terminate.assert_called_once_with()


def test_macos_release_kills_on_terminate_timeout(monkeypatch):
    proc = Mock()
    proc.poll.return_value = None
    proc.wait.side_effect = [subprocess.TimeoutExpired("/usr/bin/caffeinate", 2), 0]
    monkeypatch.setattr(windows_power.sys, "platform", "darwin")
    monkeypatch.setattr(windows_power.subprocess, "Popen", Mock(return_value=proc))

    request, log = windows_power.WindowsSystemPowerRequest(), Mock()
    request.acquire(log)
    request.release(log)

    proc.terminate.assert_called_once_with()
    proc.kill.assert_called_once_with()
    assert proc.wait.call_count == 2
    log.warning.assert_not_called()


@pytest.mark.skipif(sys.platform != "darwin", reason="仅 macOS 有 /usr/bin/caffeinate")
def test_macos_real_caffeinate_lifecycle():
    request, log = windows_power.WindowsSystemPowerRequest(), Mock()
    request.acquire(log)
    try:
        assert request._request is not None
        kind, proc = request._request
        assert kind == "darwin"
        assert proc.poll() is None
    finally:
        request.release(log)

    assert request._request is None
    assert proc.poll() is not None
    log.warning.assert_not_called()
