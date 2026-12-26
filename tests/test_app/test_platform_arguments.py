import argparse
import ast
import os
from pathlib import Path
import sys

import pytest

from app.common import application, fonts
from utils import paths


@pytest.fixture
def launcher_parser(monkeypatch):
    # The entry module would otherwise request elevation and activate a running instance.
    entry = Path(__file__).resolve().parents[2] / "app.py"
    tree = ast.parse(entry.read_text(encoding="utf-8"))
    tree.body = [node for node in tree.body if isinstance(node, (ast.ClassDef, ast.FunctionDef))
                 and node.name in {"LauncherArgumentParser", "filter_launcher_argv", "parse_args"}]
    ns = dict(argparse=argparse, sys=sys, os=os, AVAILABLE_TASKS={"main": None},
              is_macos_app_bundle=lambda: False, connect_launcher_console=lambda: None)
    exec(compile(tree, str(entry), "exec"), ns)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("MARCH7TH_CONFIG_READONLY", raising=False)
    return ns["parse_args"]


@pytest.mark.parametrize("option", ["windows", "windows:fontengine=directwrite", "windows:fontengine=gdi"])
@pytest.mark.parametrize("joined", [False, True])
def test_launcher_accepts_platform_and_passes_two_tokens_to_qt(launcher_parser, monkeypatch, option, joined):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    flags = [f"-platform={option}"] if joined else ["-platform", option]
    argv = ["app.py", *flags, "main", "--exit"]
    monkeypatch.setattr(sys, "argv", argv.copy())
    args = launcher_parser()
    assert args.task == "main" and args.exit
    assert application.desktop_platform_arguments(sys.argv) == ["app.py", "-platform", option, "main", "--exit"]
    assert sys.argv == argv  # original command line is used for UAC relaunch


@pytest.mark.parametrize("flags", [["-platform", "windows"], ["-platform=windows"]])
def test_launcher_platform_override_without_a_task(launcher_parser, flags):
    assert launcher_parser(flags).task is None
    assert application.desktop_platform_arguments(["app.py", *flags]) == ["app.py", "-platform", "windows"]


@pytest.mark.parametrize("argv", [
    ["-platform"], ["-platform=unknown"], ["-plat", "windows"], ["--unknown"],
    ["-platform", "windows", "-platform=windows:fontengine=gdi"],
])
def test_launcher_rejects_invalid_or_ambiguous_options(launcher_parser, argv):
    with pytest.raises(SystemExit) as error:
        launcher_parser(argv)
    assert error.value.code == 2


def test_desktop_platform_arguments_use_gdi_for_fractional_windows_scaling(monkeypatch, isolated_layout):
    monkeypatch.setattr(application.sys, "platform", "win32")
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.setattr(application, "is_fractional_scaling", lambda: True)
    argv = ["app.py", "main"]

    assert application.desktop_platform_arguments(argv) == [
        "app.py", "main", "-platform", "windows:fontengine=gdi",
    ]
    assert argv == ["app.py", "main"]
    assert not Path(paths.config_path()).exists()


@pytest.mark.parametrize(("yaml", "use_gdi"), [
    ("ui_font: auto\ncode_font: auto", True),
    ("ui_font: Microsoft YaHei\ncode_font: Google Sans Mono", True),
    ("ui_font: Segoe UI Variable\ncode_font: Google Sans Mono", False),
    ("ui_font: Microsoft YaHei\ncode_font: Google Sans 17pt Text", False),
    ("ui_font: [", False), ("[]", False),
])
def test_auto_engine_checks_both_saved_fonts_without_rewriting(monkeypatch, isolated_layout, yaml, use_gdi):
    path = Path(paths.config_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    original = yaml.encode("utf-8-sig")
    path.write_bytes(original)
    monkeypatch.setattr(application.sys, "platform", "win32")
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.setattr(application, "is_fractional_scaling", lambda: True)
    aliases = {"Microsoft YaHei": ("微软雅黑",), "Google Sans Mono": ("Google Sans Mono",)}
    monkeypatch.setattr(fonts, "_windows_font_names", lambda name: aliases.get(name, ()))

    extra = ["-platform", "windows:fontengine=gdi"] if use_gdi else []
    assert application.desktop_platform_arguments(["app.py"]) == ["app.py", *extra]
    assert path.read_bytes() == original


def test_desktop_platform_arguments_keep_directwrite_for_integer_windows_scaling(monkeypatch):
    monkeypatch.setattr(application.sys, "platform", "win32")
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.setattr(application, "is_fractional_scaling", lambda: False)

    assert application.desktop_platform_arguments(["app.py"]) == ["app.py"]


def test_desktop_platform_arguments_respect_explicit_platform_environment(monkeypatch):
    monkeypatch.setattr(application.sys, "platform", "win32")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(application, "is_fractional_scaling", lambda: True)

    assert application.desktop_platform_arguments(["app.py"]) == ["app.py"]


def test_desktop_platform_arguments_respect_existing_platform_argument(monkeypatch):
    monkeypatch.setattr(application.sys, "platform", "win32")
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.setattr(application, "is_fractional_scaling", lambda: True)
    argv = ["app.py", "-platform", "windows:fontengine=directwrite"]

    assert application.desktop_platform_arguments(argv) == argv


def test_desktop_platform_arguments_do_nothing_outside_windows(monkeypatch):
    monkeypatch.setattr(application.sys, "platform", "linux")
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.setattr(application, "is_fractional_scaling", lambda: True)

    assert application.desktop_platform_arguments(["app.py"]) == ["app.py"]
