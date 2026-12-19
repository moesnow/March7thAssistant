import os
import subprocess
import sys
from importlib import import_module
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from ruamel.yaml import YAML

telemetry_module = import_module("module.telemetry.telemetry")
Telemetry = telemetry_module.Telemetry
_CI_ENV_VARS = telemetry_module._CI_ENV_VARS
_TELEMETRY_DISABLE_ENV_VARS = telemetry_module._TELEMETRY_DISABLE_ENV_VARS
is_ci_environment = telemetry_module.is_ci_environment
is_telemetry_disabled_by_env = telemetry_module.is_telemetry_disabled_by_env

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def clean_telemetry_env(monkeypatch):
    """清除所有 CI 与显式遥测禁用环境变量，模拟普通用户环境。"""
    for name in (*_TELEMETRY_DISABLE_ENV_VARS, *_CI_ENV_VARS):
        monkeypatch.delenv(name, raising=False)


def _new_telemetry() -> Telemetry:
    instance = object.__new__(Telemetry)
    Telemetry.__init__(instance)
    return instance


def test_pytest_session_disables_telemetry_by_default():
    assert os.environ.get("M7A_DISABLE_TELEMETRY") == "1"
    assert is_telemetry_disabled_by_env() is True


class TestEnvDetection:
    def test_clean_env_allows_telemetry(self):
        assert is_ci_environment({}) is False
        assert is_telemetry_disabled_by_env({}) is False

    @pytest.mark.parametrize("var_name", _CI_ENV_VARS)
    @pytest.mark.parametrize("value", ["true", "True", "1", "yes", "on", "https://ci.example.com"])
    def test_ci_env_vars_disable_telemetry(self, var_name, value):
        env = {var_name: value}
        assert is_ci_environment(env) is True
        assert is_telemetry_disabled_by_env(env) is True

    @pytest.mark.parametrize("var_name", (*_CI_ENV_VARS, *_TELEMETRY_DISABLE_ENV_VARS))
    @pytest.mark.parametrize("value", ["", "   ", "0", "false", "False", "FALSE", "no", "off"])
    def test_falsy_env_values_do_not_disable_telemetry(self, var_name, value):
        env = {var_name: value}
        assert is_ci_environment(env) is False
        assert is_telemetry_disabled_by_env(env) is False

    @pytest.mark.parametrize("var_name", _TELEMETRY_DISABLE_ENV_VARS)
    @pytest.mark.parametrize("value", ["1", "true", "True", "yes", "on"])
    def test_explicit_disable_env_vars_disable_telemetry(self, var_name, value):
        env = {var_name: value}
        assert is_ci_environment(env) is False
        assert is_telemetry_disabled_by_env(env) is True

    def test_ci_still_disables_even_when_explicit_flag_is_zero(self):
        env = {"CI": "true", "M7A_DISABLE_TELEMETRY": "0"}
        assert is_ci_environment(env) is True
        assert is_telemetry_disabled_by_env(env) is True


class TestTelemetryGuards:
    @pytest.mark.parametrize(
        "env_var, env_val",
        [
            ("CI", "true"),
            ("GITHUB_ACTIONS", "true"),
            ("M7A_DISABLE_TELEMETRY", "1"),
            ("DO_NOT_TRACK", "1"),
        ],
    )
    def test_init_skips_setup_persistence_and_network_when_disabled_by_env(
        self, clean_telemetry_env, monkeypatch, env_var, env_val
    ):
        monkeypatch.setenv(env_var, env_val)
        session_ctor = MagicMock(side_effect=AssertionError("禁用遥测时不应创建 requests.Session"))
        thread_ctor = MagicMock(side_effect=AssertionError("禁用遥测时不应启动遥测后台线程"))
        atexit_register = MagicMock(side_effect=AssertionError("禁用遥测时不应注册 atexit"))
        ocr_resolver = MagicMock(side_effect=AssertionError("禁用遥测时 track_startup 不应解析 OCR 模式"))
        monkeypatch.setattr(telemetry_module.requests, "Session", session_ctor)
        monkeypatch.setattr(telemetry_module.threading, "Thread", thread_ctor)
        monkeypatch.setattr(telemetry_module.atexit, "register", atexit_register)
        monkeypatch.setattr(telemetry_module, "_resolve_effective_ocr_mode", ocr_resolver)

        client = _new_telemetry()
        persist_mock = MagicMock(side_effect=AssertionError("禁用遥测时不应生成或写入遥测 ID"))
        monkeypatch.setattr(client, "_persist_ids", persist_mock)

        client.init(enabled=True, telemetry_id="", telemetry_secret="", version="v2026.12.16")

        assert client._enabled is False
        assert client._uuid == ""
        assert client._secret == ""
        assert client._session is None
        assert client._worker_thread is None

        client.track_feature("run_invoker", "cli")
        client.track_startup("local")
        client.track_task_start("notify")
        client.track_task_complete("notify", True, 0.5)
        client.track_error("RuntimeError", "boom")
        client.shutdown()

        assert list(client._queue) == []
        session_ctor.assert_not_called()
        thread_ctor.assert_not_called()
        atexit_register.assert_not_called()
        persist_mock.assert_not_called()
        ocr_resolver.assert_not_called()

    def test_init_enables_normally_in_clean_env(self, clean_telemetry_env, monkeypatch):
        fake_session = MagicMock()
        fake_session.headers = {}
        fake_session.proxies = {}
        fake_thread = MagicMock()
        monkeypatch.setattr(telemetry_module.requests, "Session", MagicMock(return_value=fake_session))
        monkeypatch.setattr(telemetry_module.threading, "Thread", MagicMock(return_value=fake_thread))
        monkeypatch.setattr(telemetry_module.atexit, "register", MagicMock())

        client = _new_telemetry()
        persist_mock = MagicMock()
        monkeypatch.setattr(client, "_persist_ids", persist_mock)

        client.init(enabled=True, telemetry_id="", telemetry_secret="", version="v2026.12.16")

        assert client._enabled is True
        assert len(client._uuid) == 32
        assert len(client._secret) == 64
        assert client._session is fake_session
        fake_thread.start.assert_called_once()
        persist_mock.assert_called_once()

    def test_send_and_register_are_blocked_in_ci_even_if_forced(self, clean_telemetry_env, monkeypatch):
        monkeypatch.setenv("CI", "true")
        fake_session = MagicMock()
        client = _new_telemetry()
        client._enabled = True
        client._uuid = "a" * 32
        client._secret = "b" * 64
        client._version = "v2026.12.16"
        client._session = fake_session
        client.track("task_start", {"task_id": "notify"})

        assert len(client._queue) == 1
        assert client._register() is False
        assert client._send_batch(list(client._queue)) is False
        client._drain_queue()
        fake_session.post.assert_not_called()

    def test_register_and_send_work_in_clean_env(self, clean_telemetry_env):
        fake_session = MagicMock()
        fake_session.post.side_effect = [
            MagicMock(status_code=201),
            MagicMock(status_code=204),
        ]
        client = _new_telemetry()
        client._enabled = True
        client._uuid = "a" * 32
        client._secret = "b" * 64
        client._version = "v2026.12.16"
        client._session = fake_session
        client.track("task_start", {"task_id": "notify"})

        client._drain_queue()

        assert fake_session.post.call_count == 2
        assert list(client._queue) == []


@pytest.mark.parametrize(
    "extra_env",
    [
        {"CI": "true"},
        {"M7A_DISABLE_TELEMETRY": "1"},
    ],
)
def test_main_notify_does_not_initialize_or_send_telemetry_in_ci(tmp_path, extra_env):
    data_dir = tmp_path / "userdata"
    data_dir.mkdir(parents=True)
    config_file = data_dir / "config.yaml"
    config_file.write_text(
        "auto_update: true\ntelemetry_enable: true\nnotification_enable: false\n",
        encoding="utf-8",
    )
    program_data = tmp_path / "programdata"
    disclaimer_file = program_data / "March7thAssistant" / "disclaimer"
    disclaimer_file.parent.mkdir(parents=True)
    disclaimer_file.write_text("", encoding="utf-8")

    script = """
import runpy, sys
import requests
from utils import admin

admin.is_user_admin = lambda: True

def forbid_telemetry_post(self, url, *args, **kwargs):
    if "api.m7a.top/telemetry" in str(url):
        raise AssertionError(f"CI 环境下禁止访问遥测接口: {url}")
    raise AssertionError(f"测试期间不应发起外部 POST 请求: {url}")

requests.Session.post = forbid_telemetry_post
sys.argv = ["main.py", "notify", "--non-interactive"]
runpy.run_path("main.py", run_name="__main__")
"""
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in (*_TELEMETRY_DISABLE_ENV_VARS, *_CI_ENV_VARS)
        and k.upper() != "PROGRAMDATA"
    }
    env.update(
        {
            "M7A_DATA_DIR": str(data_dir),
            "M7A_SESSION_LAYOUT": "",
            "ProgramData": str(program_data),
            **extra_env,
        }
    )

    result = subprocess.run(
        [sys.executable, "-B", "-c", script],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"

    saved = YAML(typ="safe").load(config_file.read_text(encoding="utf-8")) or {}
    assert not saved.get("telemetry_id")
    assert not saved.get("telemetry_secret")
