"""Screenshot 线程局部 mss 复用与窗口句柄缓存测试。"""

from concurrent.futures import ThreadPoolExecutor
import gc
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import mss
import pytest

from module.automation import screenshot as screenshot_mod
from module.automation.screenshot import Screenshot


class _FakeShot:
    def __init__(self, width=2, height=2, color=(10, 20, 30)):
        self.size = (width, height)
        self.rgb = bytes(color) * (width * height)


class _FakeMSS:
    def __init__(self, grab_fn=None):
        self.grab_fn = grab_fn
        self.grab_calls = []
        self.closed = False
        self.close_count = 0

    def grab(self, region):
        self.grab_calls.append(region)
        if self.grab_fn is not None:
            return self.grab_fn(region)
        return _FakeShot()

    def close(self):
        self.closed = True
        self.close_count += 1


@pytest.fixture(autouse=True)
def _clean_caches(monkeypatch):
    Screenshot._close_thread_mss()
    Screenshot._clear_window_cache()
    monkeypatch.setattr(screenshot_mod, "get_control_backend", lambda _cfg: "local")
    yield
    Screenshot._close_thread_mss()
    Screenshot._clear_window_cache()


def test_capture_screen_with_mss_reuses_instance_per_thread(monkeypatch):
    created = []

    def factory():
        inst = _FakeMSS()
        created.append(inst)
        return inst

    monkeypatch.setattr(mss, "MSS", factory)
    region = {"left": 0, "top": 0, "width": 2, "height": 2}

    img1 = Screenshot.capture_screen_with_mss(region)
    img2 = Screenshot.capture_screen_with_mss(region)

    assert len(created) == 1
    assert len(created[0].grab_calls) == 2
    assert img1.mode == "RGB" and img1.size == (2, 2)
    assert img2.getpixel((0, 0)) == (10, 20, 30)


def test_capture_screen_with_mss_isolates_instances_across_threads(monkeypatch):
    created = []

    def factory():
        inst = _FakeMSS()
        created.append(inst)
        return inst

    monkeypatch.setattr(mss, "MSS", factory)
    region = {"left": 0, "top": 0, "width": 2, "height": 2}

    def worker(_):
        try:
            Screenshot.capture_screen_with_mss(region)
            return Screenshot._get_mss_instance()
        finally:
            Screenshot._close_thread_mss()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, range(2)))

    assert len(created) == 2
    assert results[0] is not results[1]
    assert all(inst.closed for inst in created)


def test_capture_screen_with_mss_closes_when_worker_thread_exits_naturally(monkeypatch):
    created = []

    def factory():
        inst = _FakeMSS()
        created.append(inst)
        return inst

    monkeypatch.setattr(mss, "MSS", factory)
    region = {"left": 0, "top": 0, "width": 2, "height": 2}

    def worker():
        Screenshot.capture_screen_with_mss(region)

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(timeout=5)
    assert not thread.is_alive()
    gc.collect()

    assert len(created) == 1
    assert created[0].closed is True
    assert created[0].close_count == 1


def test_close_thread_mss_closes_once_without_double_close(monkeypatch):
    created = []

    def factory():
        inst = _FakeMSS()
        created.append(inst)
        return inst

    monkeypatch.setattr(mss, "MSS", factory)
    region = {"left": 0, "top": 0, "width": 2, "height": 2}

    Screenshot.capture_screen_with_mss(region)
    Screenshot._close_thread_mss()
    gc.collect()

    assert len(created) == 1
    assert created[0].closed is True
    assert created[0].close_count == 1


def test_capture_screen_with_mss_recreates_stale_instance_and_retries_once(monkeypatch):
    created = []

    def factory():
        index = len(created)
        if index == 0:
            calls = 0

            def grab_fn(_region):
                nonlocal calls
                calls += 1
                if calls >= 2:
                    raise RuntimeError("stale DC")
                return _FakeShot(color=(1, 2, 3))

            inst = _FakeMSS(grab_fn=grab_fn)
        else:
            inst = _FakeMSS(grab_fn=lambda _region: _FakeShot(color=(4, 5, 6)))
        created.append(inst)
        return inst

    monkeypatch.setattr(mss, "MSS", factory)
    region = {"left": 0, "top": 0, "width": 2, "height": 2}

    assert Screenshot.capture_screen_with_mss(region).getpixel((0, 0)) == (1, 2, 3)
    assert Screenshot.capture_screen_with_mss(region).getpixel((0, 0)) == (4, 5, 6)
    assert len(created) == 2
    assert created[0].closed is True
    assert created[1].closed is False


def test_capture_screen_with_mss_discards_and_raises_on_fresh_or_double_failure(monkeypatch):
    created = []

    def fail_always(_region):
        raise RuntimeError("grab failed")

    def factory():
        inst = _FakeMSS(grab_fn=fail_always)
        created.append(inst)
        return inst

    monkeypatch.setattr(mss, "MSS", factory)
    region = {"left": 0, "top": 0, "width": 2, "height": 2}

    # 新建实例失败时不额外重试，直接销毁并上抛。
    with pytest.raises(RuntimeError, match="grab failed"):
        Screenshot.capture_screen_with_mss(region)
    assert len(created) == 1
    assert created[0].closed is True

    # 复用实例失败且重建后再次失败，销毁两代实例并上抛。
    created.clear()
    calls = {"n": 0}

    def factory2():
        calls["n"] += 1
        if calls["n"] == 1:
            count = 0

            def first_grab(_region):
                nonlocal count
                count += 1
                if count == 1:
                    return _FakeShot()
                raise RuntimeError("stale fail")

            inst = _FakeMSS(grab_fn=first_grab)
        else:
            inst = _FakeMSS(grab_fn=fail_always)
        created.append(inst)
        return inst

    monkeypatch.setattr(mss, "MSS", factory2)
    Screenshot.capture_screen_with_mss(region)
    with pytest.raises(RuntimeError, match="grab failed"):
        Screenshot.capture_screen_with_mss(region)
    assert len(created) == 2
    assert all(inst.closed for inst in created)


def test_get_window_caches_valid_handle_and_evicts_on_invalidation(monkeypatch):
    monkeypatch.setattr(screenshot_mod.sys, "platform", "win32")
    state = {
        "valid": True,
        "visible": True,
        "title": "崩坏：星穹铁道",
    }
    win = SimpleNamespace(_hWnd=12345, title="崩坏：星穹铁道")
    fake_win32gui = SimpleNamespace(
        IsWindow=lambda hwnd: hwnd == 12345 and state["valid"],
        IsWindowVisible=lambda hwnd: hwnd == 12345 and state["visible"],
        GetWindowText=lambda hwnd: state["title"] if hwnd == 12345 else "",
    )
    monkeypatch.setitem(sys.modules, "win32gui", fake_win32gui)

    enum_mock = Mock(return_value=[win])
    monkeypatch.setitem(sys.modules, "pyautogui", SimpleNamespace(getWindowsWithTitle=enum_mock))

    assert Screenshot.get_window("崩坏：星穹铁道") is win
    assert Screenshot.get_window("崩坏：星穹铁道") is win
    assert enum_mock.call_count == 1

    # 窗口关闭 → 缓存失效并重新枚举。
    state["valid"] = False
    enum_mock.return_value = []
    assert Screenshot.get_window("崩坏：星穹铁道") is False
    assert enum_mock.call_count == 2

    # 恢复后重新缓存。
    state["valid"] = True
    enum_mock.return_value = [win]
    assert Screenshot.get_window("崩坏：星穹铁道") is win
    assert enum_mock.call_count == 3

    # 窗口隐藏 → 缓存失效并重新枚举。
    state["visible"] = False
    enum_mock.return_value = []
    assert Screenshot.get_window("崩坏：星穹铁道") is False
    assert enum_mock.call_count == 4

    # 标题变更（句柄被复用）→ 缓存失效并重新枚举。
    state["visible"] = True
    enum_mock.return_value = [win]
    assert Screenshot.get_window("崩坏：星穹铁道") is win
    state["title"] = "其他窗口"
    enum_mock.return_value = []
    assert Screenshot.get_window("崩坏：星穹铁道") is False
    assert enum_mock.call_count == 6


def test_get_window_non_local_backend_returns_false(monkeypatch):
    monkeypatch.setattr(screenshot_mod, "get_control_backend", lambda _cfg: "cloud")
    enum_mock = Mock(side_effect=AssertionError("非 local 后端不应调用 pyautogui"))
    monkeypatch.setitem(sys.modules, "pyautogui", SimpleNamespace(getWindowsWithTitle=enum_mock))

    assert Screenshot.get_window("崩坏：星穹铁道") is False
    enum_mock.assert_not_called()
