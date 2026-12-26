# -*- mode: python ; coding: utf-8 -*-
import sys

sys.path.append(SPECPATH)
from tools.pyinstaller_openssl import OPENSSL_RUNTIME_HOOKS, python_openssl_binaries

# 更新器只做版本检测、下载、解压、覆盖、清理和重启，界面为原生 Win32 窗口（module/update/helper_app.py）。
# 因为会导入 module.config / module.logger / module.localization，而这些模块包含主程序在运行期才会走到的
# 延迟导入（如 utils.runs -> utils.screenshot_util -> automation/ocr/game/notification、overview/docs、
# utils.game_key_templates -> cv2 等），PyInstaller 会静态追进去。这里显式切断这些分支并对重型第三方包兜底。
# 注意：utils.runs、module.accounts.runtime、utils.game_key_templates 在 module.config 导入期会被直接导入，
# 不能排除；Cryptodome（py7zr 依赖）、py7zr、requests、socks、psutil、ruamel、pylnk3 同样必须保留。
UPDATER_EXCLUDES = [
    # 更新器永不执行的项目内部模块 / 延迟导入边界
    'app',
    'tasks',
    'module.automation',
    'module.ocr',
    'module.game',
    'module.notification',
    'module.overview',
    'module.search',
    'module.docs',
    'module.update.update_window',
    'module.update.update_handler',
    'module.accounts.snapshots',
    'module.accounts.switching',
    'utils.screenshot_util',
    'utils.data_migration',
    'utils.data_backup',
    'utils.desktop_twin',
    'utils.desktop_twin_diagnostics',
    'utils.desktop_twin_shell',
    'utils.diagnostic_screenshot',
    'utils.image_utils',
    'utils.issue_report',
    'utils.cli_entry',
    'utils.agent_skill',
    'utils.privacy',
    'utils.schedule',
    'utils.temporary_graphics',
    'utils.uac_free',
    'utils.windows_session',
    'utils.windows_toast',
    'utils.console',
    'utils.admin',
    # 重型或更新器用不到的第三方包与标准库 GUI/数据库模块
    'numpy',
    'pandas',
    'opencc',
    'PySide6',
    'PySide6_Fluent_Widgets',
    'qfluentwidgets',
    'qframelesswindow',
    'cv2',
    'onnxruntime',
    'openvino',
    'rapidocr',
    'PIL',
    'shapely',
    'selenium',
    'websocket',
    'pyautogui',
    'pyscreeze',
    'mouseinfo',
    'pymsgbox',
    'pygetwindow',
    'mss',
    'keyboard',
    'playsound3',
    'tkinter',
    '_tkinter',
    'Crypto',
    'pygments',
    'markdown',
    'openpyxl',
    'qrcode',
    'polib',
    'aiohttp',
    'aiohttp_socks',
    'python_socks',
    'nio',
    'pypac',
    'dukpy',
    'jsonschema',
    'rpds',
    'filelock',
    'tldextract',
    'matplotlib',
    'scipy',
    'antlr4',
    'omegaconf',
    'yaml',
    'sqlite3',
    '_sqlite3',
    'win32com',
    'win32ui',
    'win32api',
    'win32gui',
    'win32con',
    'win32process',
    'win32security',
    'win32event',
    'win32file',
    'win32pipe',
    'win32clipboard',
    'win32cred',
    'win32ts',
    'pythoncom',
    'pywintypes',
    'pywin32_system32',
]

# 构建期防回归校验：阻止重型依赖或主程序后端再次经由新的导入链静默混入更新器。
_FORBIDDEN_PURE_PREFIXES = (
    'app',
    'tasks',
    'module.automation',
    'module.ocr',
    'module.game',
    'module.notification',
    'module.overview',
    'module.search',
    'module.docs',
    'PySide6',
    'qfluentwidgets',
    'cv2',
    'onnxruntime',
    'openvino',
    'rapidocr',
    'PIL',
    'shapely',
    'selenium',
    'pyautogui',
    'tkinter',
    '_tkinter',
    'Crypto',
    'pygments',
    'markdown',
    'aiohttp',
    'nio',
    'numpy',
    'pandas',
    'opencc',
    'polib',
    'win32com',
    'win32ui',
    'sqlite3',
)

_FORBIDDEN_BINARY_DIRS = frozenset({
    'pyside6',
    'cv2',
    'onnxruntime',
    'openvino',
    'rapidocr',
    'pil',
    'shapely',
    'shapely.libs',
    'selenium',
    'pythonwin',
    'win32',
    'win32com',
    'pywin32_system32',
    'crypto',
    'aiohttp',
    'numpy',
    'numpy.libs',
    'pandas',
    'opencc',
    '_tcl_data',
    '_tk_data',
})

_FORBIDDEN_BINARY_FILES = frozenset({
    'sqlite3.dll',
    'mfc140u.dll',
    'directml.dll',
    'onnxruntime.dll',
    'openvino.dll',
})

_REQUIRED_PURE_MODULES = (
    'module.update.helper_app',
    'module.update.update_engine',
    'module.update.downloader',
    'module.update.extractor',
    'module.update.version_check',
    'module.update.download_proxy',
    'requests',
    'urllib3.contrib.socks',
    'socks',
    'psutil',
    'ruamel.yaml',
    'py7zr',
    'Cryptodome',
    'pylnk3',
)


def _validate_updater_analysis(analysis) -> None:
    pure_names = {name for name, _, _ in analysis.pure}

    missing_required = [mod for mod in _REQUIRED_PURE_MODULES if mod not in pure_names]
    if missing_required:
        raise RuntimeError(f"更新器缺少必需运行模块: {', '.join(missing_required)}")

    leaked_pure = sorted(
        name for name in pure_names
        if any(name == prefix or name.startswith(prefix + '.') for prefix in _FORBIDDEN_PURE_PREFIXES)
    )

    leaked_bins = []
    for dest_name, _, _ in (*analysis.binaries, *analysis.datas):
        norm = dest_name.replace('\\', '/').lower()
        top = norm.split('/', 1)[0] if '/' in norm else ''
        base = norm.rsplit('/', 1)[-1]
        if (
            top in _FORBIDDEN_BINARY_DIRS
            or base in _FORBIDDEN_BINARY_FILES
            or base.startswith(('tcl', 'tk', 'opencv_', 'onnxruntime', 'openvino'))
        ):
            leaked_bins.append(dest_name)

    if leaked_pure or leaked_bins:
        details = []
        if leaked_pure:
            sample = ', '.join(leaked_pure[:15])
            suffix = f" 等共 {len(leaked_pure)} 项" if len(leaked_pure) > 15 else ""
            details.append(f"多余 Python 模块: {sample}{suffix}")
        if leaked_bins:
            leaked_bins = sorted(leaked_bins)
            sample = ', '.join(leaked_bins[:15])
            suffix = f" 等共 {len(leaked_bins)} 项" if len(leaked_bins) > 15 else ""
            details.append(f"多余二进制/数据文件: {sample}{suffix}")
        raise RuntimeError("March7th Updater 打包混入了非预期依赖：" + "；".join(details))


a = Analysis(
    ['updater.py'],
    pathex=[],
    binaries=python_openssl_binaries(),
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=OPENSSL_RUNTIME_HOOKS,
    excludes=UPDATER_EXCLUDES,
    noarchive=False,
    optimize=0,
)
_validate_updater_analysis(a)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='March7th Updater',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=True,
    icon=['assets\\logo\\Updater.ico'],
)
