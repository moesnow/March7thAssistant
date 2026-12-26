from app.common import application


def test_desktop_platform_arguments_use_gdi_for_fractional_windows_scaling(monkeypatch):
    monkeypatch.setattr(application.sys, "platform", "win32")
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.setattr(application, "is_fractional_scaling", lambda: True)
    argv = ["app.py", "main"]

    assert application.desktop_platform_arguments(argv) == [
        "app.py", "main", "-platform", "windows:fontengine=gdi",
    ]
    assert argv == ["app.py", "main"]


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
