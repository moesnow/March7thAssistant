"""启动入口不能把更新器的 Windows 扩展路径传给所有后续程序。"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from module.update.extractor import to_windows_long_path


ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 扩展路径")


@pytest.mark.parametrize("entry", ["app.py", "main.py", "updater.py"])
@pytest.mark.parametrize("frozen", [False, True])
@pytest.mark.parametrize("extended", [False, True])
def test_entry_starts_children_from_plain_path(tmp_path, entry, frozen, extended):
    install = tmp_path / "星铁 安装"
    install_io = Path(to_windows_long_path(str(install)))
    install_io.mkdir(parents=True)
    target = install / entry
    (install_io / entry).write_bytes((ROOT / entry).read_bytes())
    resource = install_io / "resources" / "map.json"
    resource.parent.mkdir()
    resource.write_text('{"name": "测试资源"}', encoding="utf-8")
    (install_io / "child.py").write_text('''
import json
import os

with open(os.path.join(os.getcwd(), "resources/map.json"), encoding="utf-8") as stream:
    first = json.load(stream)
with open(os.path.dirname(__file__) + "/resources/map.json", encoding="utf-8") as stream:
    second = json.load(stream)
print(json.dumps({"cwd": os.getcwd(), "file": __file__, "resources": [first, second]}))
''', encoding="utf-8")
    script = '''
import builtins
import json
import os
import runpy
import subprocess
import sys

repository, entry, frozen, extended = sys.argv[1:]
sys.path.insert(0, repository)
python = sys.executable
if extended == "True":
    entry = "\\\\\\\\?\\\\" + entry
    sys.executable = "\\\\\\\\?\\\\" + python
os.chdir(os.path.dirname(entry))
if frozen == "True":
    sys.frozen = True
    sys.executable = os.path.join(os.path.dirname(entry), "March7th Launcher.exe")

original_import = builtins.__import__
def inspect_startup(name, *args, **kwargs):
    if name == "utils.console" or name == "module.update.helper_app":
        # 已经过真实目录初始化，停在加载配置、Qt、提权及游戏操作之前。
        from utils import desktop_twin, paths, uac_free, windows_toast
        result = {
            "cwd": os.getcwd(),
            "install": str(paths.layout().install),
            "executable": sys.executable,
            "argv0": sys.argv[0],
            "server_key": desktop_twin.launcher_server_key(),
            "uac_program": uac_free.task_action()[0],
            "toast_root": str(windows_toast._install_root()),
        }
        child = subprocess.run([python, os.path.abspath("child.py")], capture_output=True,
                               text=True, encoding="utf-8", check=True, timeout=10)
        result["child"] = json.loads(child.stdout)
        print(json.dumps(result))
        raise SystemExit(0)
    return original_import(name, *args, **kwargs)

builtins.__import__ = inspect_startup
runpy.run_path(entry, run_name="startup_probe")
'''
    env = os.environ.copy()
    env.pop("M7A_SESSION_LAYOUT", None)
    env.pop("M7A_DATA_DIR", None)
    result = subprocess.run([sys.executable, "-c", script, str(ROOT), str(target), str(frozen), str(extended)],
                            cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8", timeout=20)

    assert result.returncode == 0, result.stderr
    expected_executable = str(install / "March7th Launcher.exe") if frozen else sys.executable
    expected_launcher = expected_executable if frozen else str(install / "app.py")
    expected_server_key = "March7thAssistant_" + hashlib.sha1(expected_launcher.encode("utf-8")).hexdigest()
    expected = {
        "cwd": str(install),
        "install": str(install),
        "executable": expected_executable,
        "argv0": str(target),
        "server_key": expected_server_key,
        "uac_program": str(install / "March7th Assistant.exe") if frozen else sys.executable,
        "toast_root": str(install) if frozen else str(ROOT),
        "child": {
            "cwd": str(install),
            "file": str(install / "child.py"),
            "resources": [{"name": "测试资源"}, {"name": "测试资源"}],
        },
    }
    assert json.loads(result.stdout) == expected


@pytest.mark.parametrize("path", [r"C:\星铁", r"\\server\share\星铁"])
@pytest.mark.parametrize("deep", [False, True])
def test_runtime_path_keeps_prefix_only_when_required(path, deep):
    from utils.paths import runtime_path

    if deep:
        path += "\\" + "\\".join(["a" * 50 for _ in range(6)])
    prefixed = to_windows_long_path(path)
    expected = prefixed if deep else path
    assert runtime_path(path) == expected
    assert runtime_path(prefixed) == expected


def test_strip_windows_long_path_handles_lowercase_unc():
    from utils.paths import runtime_path, strip_windows_long_path

    assert strip_windows_long_path(r"\\?\unc\server\share\星铁") == r"\\server\share\星铁"
    assert runtime_path(r"\\?\unc\server\share\星铁") == r"\\server\share\星铁"
