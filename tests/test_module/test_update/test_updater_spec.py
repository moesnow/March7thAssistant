"""March7th Updater.spec 的排除清单与构建期防回归校验测试。"""
import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO / "March7th Updater.spec"


def _load_spec_guard():
    source = SPEC_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(SPEC_PATH))
    selected = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            names = {target.id for target in node.targets if isinstance(target, ast.Name)}
            if names & {
                "UPDATER_EXCLUDES",
                "_FORBIDDEN_PURE_PREFIXES",
                "_FORBIDDEN_BINARY_DIRS",
                "_FORBIDDEN_BINARY_FILES",
                "_REQUIRED_PURE_MODULES",
            }:
                selected.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name == "_validate_updater_analysis":
            selected.append(node)

    namespace: dict = {}
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(SPEC_PATH), "exec"), namespace)
    return namespace


def _minimal_valid_analysis(guard):
    pure = [(mod, f"{mod}.py", "PYMODULE") for mod in guard["_REQUIRED_PURE_MODULES"]]
    pure.extend([
        ("Cryptodome.Cipher.AES", "Cryptodome/Cipher/AES.py", "PYMODULE"),
        ("utils.logger.appendfilehandler", "utils/logger/appendfilehandler.py", "PYMODULE"),
        ("module.config.config", "module/config/config.py", "PYMODULE"),
    ])
    binaries = [
        ("libcrypto-3-x64.dll", "libcrypto-3-x64.dll", "BINARY"),
        ("libssl-3-x64.dll", "libssl-3-x64.dll", "BINARY"),
        ("Cryptodome\\Cipher\\_raw_aes.pyd", "_raw_aes.pyd", "BINARY"),
    ]
    datas = [
        ("certifi\\cacert.pem", "cacert.pem", "DATA"),
    ]
    return SimpleNamespace(pure=pure, binaries=binaries, datas=datas)


def test_updater_spec_wires_excludes_and_validator():
    text = SPEC_PATH.read_text(encoding="utf-8")
    assert "excludes=UPDATER_EXCLUDES" in text
    assert "_validate_updater_analysis(a)" in text


def test_updater_excludes_keep_runtime_required_modules():
    guard = _load_spec_guard()
    excludes = set(guard["UPDATER_EXCLUDES"])
    must_keep = {
        *guard["_REQUIRED_PURE_MODULES"],
        "Cryptodome",
        "ruamel",
        "urllib3",
        "utils.runs",
        "utils.game_key_templates",
        "module.accounts.runtime",
        "module.config",
        "module.logger",
        "module.localization",
    }
    conflicts = sorted(
        mod for mod in must_keep
        if any(mod == exc or mod.startswith(exc + ".") for exc in excludes)
    )
    assert not conflicts, f"UPDATER_EXCLUDES 误排除了运行期必需模块: {conflicts}"


def test_validator_accepts_minimal_clean_analysis():
    guard = _load_spec_guard()
    guard["_validate_updater_analysis"](_minimal_valid_analysis(guard))


@pytest.mark.parametrize("leaked_module", [
    "cv2",
    "onnxruntime.capi",
    "openvino.runtime",
    "PySide6.QtCore",
    "PIL.Image",
    "selenium.webdriver",
    "Crypto.Cipher.AES",
    "module.automation.automation",
    "module.game.cloud",
    "tasks.daily.fight",
    "app.main_window",
    "polib",
])
def test_validator_rejects_leaked_pure_module(leaked_module):
    guard = _load_spec_guard()
    analysis = _minimal_valid_analysis(guard)
    analysis.pure.append((leaked_module, "fake.py", "PYMODULE"))
    with pytest.raises(RuntimeError, match="多余 Python 模块"):
        guard["_validate_updater_analysis"](analysis)


@pytest.mark.parametrize("leaked_binary", [
    "cv2\\cv2.pyd",
    "onnxruntime\\capi\\DirectML.dll",
    "openvino\\libs\\openvino.dll",
    "PIL\\_avif.cp314-win_amd64.pyd",
    "selenium\\webdriver\\common\\windows\\selenium-manager.exe",
    "Pythonwin\\mfc140u.dll",
    "win32\\win32ts.pyd",
    "pywin32_system32\\pywintypes314.dll",
    "Crypto\\PublicKey\\_ec_ws.pyd",
    "tcl90.dll",
    "sqlite3.dll",
])
def test_validator_rejects_leaked_binary(leaked_binary):
    guard = _load_spec_guard()
    analysis = _minimal_valid_analysis(guard)
    analysis.binaries.append((leaked_binary, leaked_binary, "BINARY"))
    with pytest.raises(RuntimeError, match="多余二进制/数据文件"):
        guard["_validate_updater_analysis"](analysis)


@pytest.mark.parametrize("missing_module", [
    "requests",
    "socks",
    "urllib3.contrib.socks",
    "py7zr",
    "Cryptodome",
    "pylnk3",
])
def test_validator_rejects_missing_required_module(missing_module):
    guard = _load_spec_guard()
    analysis = _minimal_valid_analysis(guard)
    analysis.pure = [item for item in analysis.pure if item[0] != missing_module]
    with pytest.raises(RuntimeError, match="缺少必需运行模块"):
        guard["_validate_updater_analysis"](analysis)
