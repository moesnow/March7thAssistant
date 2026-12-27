# coding:utf-8
"""macOS Apple Silicon (arm64) 正式打包脚本：图标生成、PyInstaller 打包、资源裁剪、Ad-hoc 签名与 DMG 制作。

既可在 GitHub Actions (macos-15) 中运行，也可在本地 Apple Silicon Mac 直接调用：
    uv run --python 3.14.8 --group build python tools/macos/build_macos.py
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path
from typing import Iterable, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
SPEC_PATH = Path(__file__).resolve().parent / "March7th Assistant.spec"
VERSION_FILE = REPO_ROOT / "assets" / "config" / "version.txt"
DEFAULT_ICO_PATH = REPO_ROOT / "assets" / "logo" / "March7th.ico"
DEFAULT_EVERNIGHT_ICO_PATH = REPO_ROOT / "assets" / "logo" / "evernight" / "icon.ico"
DEFAULT_MACOS_ICNS_PATH = Path(__file__).resolve().parent / "March7th.icns"
DEFAULT_EVERNIGHT_ICNS_PATH = Path(__file__).resolve().parent / "Evernight.icns"
DEFAULT_WORK_DIR = REPO_ROOT / "build" / "macos"
DEFAULT_DIST_DIR = REPO_ROOT / "dist" / "macos"
DEFAULT_ADB_JAR_CANDIDATES = (
    REPO_ROOT / "Android" / "device-service" / "build" / "outputs" / "m7a-device-service.jar",
    REPO_ROOT / "assets" / "binary" / "m7a-device-service.jar",
)

APP_NAME = "March7th Assistant"
APP_ZH_DISPLAY_NAME = "三月七小助手"
APP_BUNDLE_NAME = "March7th Assistant.app"
CLI_EXECUTABLE_NAME = "m7a"
WEBKIT_HOST_EXECUTABLE_NAME = "m7a-webview-host"
WEBKIT_HOST_SOURCE = Path(__file__).resolve().parent / "webview_host" / "main.swift"
WEBKIT_BRIDGE_REL = "assets/cloud/webkit_bridge.js"
BUNDLE_IDENTIFIER = "top.m7a.March7thAssistant"
BUNDLE_DEVELOPMENT_REGION = "en"
# 仅简体/繁体中文在 macOS 系统中显示中文应用名，其余系统语言统一回退至英文。
BUNDLE_LOCALIZED_DISPLAY_NAMES: tuple[tuple[str, str], ...] = (
    ("en", APP_NAME),
    ("zh-Hans", APP_ZH_DISPLAY_NAME),
    ("zh-Hant", APP_ZH_DISPLAY_NAME),
)
MIN_MACOS_VERSION = "15.0"
MAX_ALLOWED_MINOS = (15, 0)
ICON_FILENAME = "March7th.icns"
EVERNIGHT_ICON_FILENAME = "Evernight.icns"
MACOS_ICON_REFERENCE_SIZE = 1024
MACOS_ICON_BODY_RATIO = 824 / 1024
MACOS_ICON_CORNER_RATIO = 0.225
MACOS_ICON_SUPERSAMPLE = 4
MACOS_ICON_SHADOW_OPACITY = 0.22
MACOS_ICON_SHADOW_BLUR = 18.0
MACOS_ICON_SHADOW_X = 0.0
MACOS_ICON_SHADOW_Y = 12.0
MACOS_ICON_SHADOW_COLOR = "#263047"
DMG_FILENAME = "March7thAssistant_full_macos_arm64.dmg"
DMG_VOLUME_NAME = "March7th Assistant"
# DMG 打开后的窗口。背景图 tools/macos/dmg/background.png 是 1 倍图，同目录的 background@2x.png 是 2 倍图，
# dmgbuild 会把两张合成一个多分辨率 TIFF。尺寸和坐标的单位是点，图标坐标指图标中心；换背景图时一起改。
DMG_BACKGROUND_PATH = Path(__file__).resolve().parent / "dmg" / "background.png"
DMG_BACKGROUND_SIZE = (760, 424)
# Finder 把 .DS_Store 里的窗口大小当作含标题栏的整个窗口。窗口高度按 macOS 15 的 28 点标题栏算，内容区正好是整张背景图；
# macOS 27 实测标题栏高 32 点，内容区少 4 点，背景图最下面 4 点只有渐变，被挡住也不影响。
DMG_TITLEBAR_HEIGHT = 28
DMG_WINDOW_RECT = ((200, 120), (DMG_BACKGROUND_SIZE[0], DMG_BACKGROUND_SIZE[1] + DMG_TITLEBAR_HEIGHT))
DMG_ICON_SIZE = 128
DMG_TEXT_SIZE = 14
DMG_ICON_LOCATIONS = {
    APP_BUNDLE_NAME: (382, 200),
    "Applications": (650, 200),
}
RECOMMENDED_PYTHON_VERSION = "3.14.8"

REQUIRED_LOCALES = ("zh_CN", "zh_TW", "en_US", "ja_JP", "ko_KR")

# 运行时代码实际引用了 assets/screenshot/March7th.png（main.py 测试通知图片），其余截图仅用于文档展示。
RETAINED_SCREENSHOT_FILES = frozenset({"March7th.png"})

EXCLUDED_ASSET_FILES = frozenset(
    {
        "binary/7za.exe",
        "binary/aria2c.exe",
        "logo/Terminal.ico",
        "logo/Updater.ico",
    }
)
EXCLUDED_ASSET_DIR_PREFIXES = ("docsify/",)
EXCLUDED_ASSET_SUFFIXES = (".exe", ".dll", ".lib")

# 未使用的重型 Qt 模块与可选子包；保留 QtCore/QtGui/QtWidgets/QtNetwork/QtSvg/QtSvgWidgets/QtXml/QtDBus 等实际依赖。
EXCLUDED_QT_MODULES = (
    "PySide6.QtWebEngine",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2",
    "PySide6.QtQuickTest",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQml",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DRender",
    "PySide6.QtDesigner",
    "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtSql",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtLocation",
    "PySide6.QtPositioning",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSerialBus",
    "PySide6.QtSpatialAudio",
    "PySide6.QtTextToSpeech",
    "PySide6.QtWebSockets",
    "PySide6.QtWebChannel",
    "PySide6.QtWebView",
    "PySide6.QtScxml",
    "PySide6.QtRemoteObjects",
    "PySide6.QtHttpServer",
    "PySide6.QtHelp",
    "PySide6.QtTest",
    "PySide6.QtUiTools",
    "qframelesswindow.webengine",
    "qfluentwidgets.multimedia",
)

FORBIDDEN_QT_BINARY_MARKERS = (
    "qtwebenginecore",
    "qtwebenginewidgets",
    "qtwebenginequick",
    "qtpdf",
    "qtquick",
    "qtqml",
    "qtvirtualkeyboard",
    "qt3d",
    "qtdesigner",
    "qtgraphs",
    "qtmultimedia",
    "qtsql",
)

_EXCLUDED_QT_PLUGIN_FILES = frozenset(
    {
        "libqpdf.dylib",
        "libqtvirtualkeyboardplugin.dylib",
        "libqlottievectorimage.dylib",
    }
)

_OPENVINO_EXCLUDED_LIB_PREFIXES = (
    "libopenvino_tensorflow_frontend",
    "libopenvino_tensorflow_lite_frontend",
    "libopenvino_pytorch_frontend",
    "libopenvino_paddle_frontend",
    "libopenvino_jax_frontend",
    "libopenvino_ir_frontend",
    "libopenvino_auto_plugin",
    "libopenvino_auto_batch_plugin",
    "libopenvino_hetero_plugin",
    "libopenvino_intel_",
    "libhwloc",
    "libtbbbind",
)

_OPENVINO_EXCLUDED_PREFIXES = (
    "openvino/include/",
    "openvino/cmake/",
    "openvino/frontend/tensorflow/",
    "openvino/frontend/pytorch/",
    "openvino/frontend/paddle/",
    "openvino/frontend/jax/",
)

_OPENCC_EXCLUDED_PREFIXES = (
    "opencc/clib/bin/",
    "opencc/clib/lib/",
    "opencc/clib/include/",
)

_SELENIUM_EXCLUDED_PREFIXES = (
    "selenium/webdriver/common/windows/",
    "selenium/webdriver/common/linux/",
)

SELENIUM_MACOS_MANAGER_REL = "selenium/webdriver/common/macos/selenium-manager"

_MACHO_THIN_MAGICS = frozenset(
    {
        b"\xfe\xed\xfa\xce",  # MH_MAGIC
        b"\xce\xfa\xed\xfe",  # MH_CIGAM
        b"\xfe\xed\xfa\xcf",  # MH_MAGIC_64
        b"\xcf\xfa\xed\xfe",  # MH_CIGAM_64
    }
)
_MACHO_FAT_MAGICS = frozenset(
    {
        b"\xca\xfe\xba\xbe",  # FAT_MAGIC (big-endian; collides with Java .class)
        b"\xbe\xba\xfe\xca",  # FAT_CIGAM
        b"\xca\xfe\xba\xbf",  # FAT_MAGIC_64
        b"\xbf\xba\xfe\xca",  # FAT_CIGAM_64
    }
)

ICONSET_ENTRIES = (
    ("icon_16x16.png", 16),
    ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32),
    ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128),
    ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256),
    ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512),
    ("icon_512x512@2x.png", 1024),
)


# ---------- 版本与 Info.plist ----------

def read_repo_version(repo_root: Path | str = REPO_ROOT) -> str:
    """读取仓库 assets/config/version.txt 中的原始版本号。"""
    version_path = Path(repo_root) / "assets" / "config" / "version.txt"
    return version_path.read_text(encoding="utf-8").strip()


_PRERELEASE_STAGE_CODES = {
    "dev": 0,
    "alpha": 1,
    "a": 1,
    "beta": 2,
    "b": 2,
    "rc": 3,
    "pre": 4,
}


def parse_bundle_versions(raw_version: str) -> tuple[str, str]:
    """将 version.txt 版本字符串转为符合 Apple CoreFoundationKeys 规范的
    ``(CFBundleShortVersionString, CFBundleVersion)``（均仅含 1~3 段非负整数与小数点）。

    单调递增编码规则（以常见 3 段 CalVer ``vYYYY.M.D`` 为例）：
        "v2026.12.12"         -> ("2026.12.12", "20261212.9.0")
        "v2026.12.12-alpha.2" -> ("2026.12.12", "20261212.1.2")
        "v2026.12.12-beta.1"  -> ("2026.12.12", "20261212.2.1")
        "v2026.12.12-rc.3"    -> ("2026.12.12", "20261212.3.3")
        "v2026.12.12+build.9" -> ("2026.12.12", "20261212.9.9")
    """
    cleaned = raw_version.strip()
    if not cleaned:
        raise ValueError("版本号为空，无法生成 Info.plist 版本字段")

    stripped = cleaned[1:] if cleaned.startswith(("v", "V")) else cleaned
    stripped = stripped.strip()
    if not stripped:
        raise ValueError(f"版本号无效：{raw_version!r}")

    match = re.match(r"^(\d+(?:\.\d+)*)(?:([+-])(.*))?$", stripped)
    if not match:
        raise ValueError(f"无法从版本号提取数字短版本：{raw_version!r}")

    numeric_parts = [int(part) for part in match.group(1).split(".")]
    short_parts = numeric_parts[:3]
    short_version = ".".join(str(part) for part in short_parts)

    sep = match.group(2)
    suffix = (match.group(3) or "").strip()

    # 将基础版本编码为首段整数：CalVer YYYY.M.D -> YYYYMMDD，其余按 3 段定宽打包。
    if len(short_parts) == 3 and 2000 <= short_parts[0] <= 9999 and 1 <= short_parts[1] <= 12 and 1 <= short_parts[2] <= 31:
        base_code = short_parts[0] * 10000 + short_parts[1] * 100 + short_parts[2]
    elif len(short_parts) == 3:
        base_code = short_parts[0] * 1000000 + short_parts[1] * 1000 + short_parts[2]
    elif len(short_parts) == 2:
        base_code = short_parts[0] * 1000 + short_parts[1]
    else:
        base_code = short_parts[0]

    if sep == "-":
        lower_suffix = suffix.lower()
        stage_match = re.match(r"^([a-z]+)", lower_suffix)
        stage_code = _PRERELEASE_STAGE_CODES.get(stage_match.group(1), 5) if stage_match else 5
        num_match = re.search(r"(\d+)", lower_suffix)
        build_num = int(num_match.group(1)) if num_match else 0
    elif sep == "+":
        stage_code = 9
        num_match = re.search(r"(\d+)", suffix)
        build_num = int(num_match.group(1)) if num_match else 0
    else:
        stage_code = 9
        build_num = numeric_parts[3] if len(numeric_parts) > 3 else 0

    bundle_version = f"{base_code}.{stage_code}.{build_num}"
    return short_version, bundle_version


def build_info_plist(raw_version: str, *, icon_filename: str = ICON_FILENAME) -> dict[str, object]:
    """构建 macOS .app 的 Info.plist 字典。"""
    short_version, bundle_version = parse_bundle_versions(raw_version)
    return {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleDevelopmentRegion": BUNDLE_DEVELOPMENT_REGION,
        "CFBundleIdentifier": BUNDLE_IDENTIFIER,
        "CFBundleExecutable": APP_NAME,
        "CFBundleIconFile": icon_filename,
        "CFBundleShortVersionString": short_version,
        "CFBundleVersion": bundle_version,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundlePackageType": "APPL",
        "LSHasLocalizedDisplayName": True,
        "LSMinimumSystemVersion": MIN_MACOS_VERSION,
        "NSDesktopFolderUsageDescription": "Sync the icon or name of this app’s existing Desktop aliases according to your appearance settings.",
        "NSHighResolutionCapable": True,
    }


def format_infoplist_strings(display_name: str, bundle_name: str | None = None) -> str:
    """生成符合 Apple InfoPlist.strings 规范的 UTF-8 文本内容。"""
    name = bundle_name if bundle_name is not None else display_name

    def _escape(value: str) -> str:
        return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

    return (
        f'"CFBundleDisplayName" = "{_escape(display_name)}";\n'
        f'"CFBundleName" = "{_escape(name)}";\n'
    )


def stage_bundle_localizations(app_path: Path) -> int:
    """向 .app/Contents/Resources/ 写入本地化 InfoPlist.strings（须在 codesign 之前调用）。"""
    resources_dir = app_path / "Contents" / "Resources"
    resources_dir.mkdir(parents=True, exist_ok=True)
    expected_lproj = {f"{lang}.lproj" for lang, _ in BUNDLE_LOCALIZED_DISPLAY_NAMES}

    # 清理可能残留的其他 .lproj，确保非中文系统稳定回退至英文显示名。
    for existing in list(resources_dir.glob("*.lproj")):
        if existing.name not in expected_lproj:
            if existing.is_dir() and not existing.is_symlink():
                shutil.rmtree(existing)
            else:
                existing.unlink()

    written = 0
    for lang, localized_name in BUNDLE_LOCALIZED_DISPLAY_NAMES:
        lproj_dir = resources_dir / f"{lang}.lproj"
        lproj_dir.mkdir(parents=True, exist_ok=True)
        strings_path = lproj_dir / "InfoPlist.strings"
        strings = format_infoplist_strings(localized_name)
        if lang == "zh-Hans":
            strings += '"NSDesktopFolderUsageDescription" = "按你的外观设置，同步桌面上已有的小助手替身图标或名称。";\n'
        elif lang == "zh-Hant":
            strings += '"NSDesktopFolderUsageDescription" = "依照你的外觀設定，同步桌面上已有的小助手替身圖示或名稱。";\n'
        strings_path.write_text(strings, encoding="utf-8")
        written += 1
    return written


# ---------- PyInstaller Spec 裁剪与校验规则（供 .spec 与测试共用） ----------

def normalize_toc_dest(dest_name: str) -> str:
    """规范化 PyInstaller TOC 目标相对路径为 POSIX 风格。"""
    normalized = dest_name.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def is_excluded_spec_entry(dest_name: str) -> bool:
    """判断 PyInstaller 收集到的 binary/data 条目是否应在 macOS 打包时裁剪。

    重要红线：严禁删除 cv2/.dylibs/*（macOS cv2.abi3.so 硬链接 ffmpeg 与 libavif）
    以及 OpenVINO arm64 核心插件（libopenvino_arm_cpu_plugin.so、libopenvino_onnx_frontend*.dylib）。
    """
    dest = normalize_toc_dest(dest_name)
    low = dest.lower()
    base = low.rsplit("/", 1)[-1]

    if not base or base == ".ds_store":
        return True

    # 显式保护 cv2/.dylibs 与 PIL/.dylibs，避免破坏 Mach-O 动态库链接。
    if low.startswith(("cv2/.dylibs/", "pil/.dylibs/")):
        return False

    if base.endswith((".lib", ".a", ".dll", ".exe", ".pc")):
        return True

    if low.startswith("rapidocr/") and base.endswith("_infer.onnx"):
        return True

    if low.startswith(_SELENIUM_EXCLUDED_PREFIXES):
        return True

    if low.startswith(_OPENCC_EXCLUDED_PREFIXES):
        return True

    if low.startswith(_OPENVINO_EXCLUDED_PREFIXES):
        return True

    if base.startswith(_OPENVINO_EXCLUDED_LIB_PREFIXES):
        return True

    if low.startswith((
        "pyside6/qt/plugins/sqldrivers/",
        "pyside6/qt/plugins/qmltooling/",
        "pyside6/qt/plugins/webview/",
        "pyside6/qt/plugins/geoservices/",
    )):
        return True

    if base in _EXCLUDED_QT_PLUGIN_FILES:
        return True

    # PyInstaller 在 macOS 上既可能把 Qt 框架放在 pyside6/ 下，也可能把 .framework 或顶层二进制展开到根目录。
    for marker in FORBIDDEN_QT_BINARY_MARKERS:
        if marker in low:
            return True

    return False


def reclassify_selenium_manager(
    binaries: Iterable[tuple[str, str, str]],
    datas: Iterable[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    """将 hook-selenium.py 误归类为 DATA 的 macOS selenium-manager 移入 binaries。

    PyInstaller 6 的 BUNDLE 仅把 BINARY 放入 Contents/Frameworks/ 并按 target_arch 瘦身和参与签名；
    若留在 DATA，会被放进 Contents/Resources/ 成为未瘦身/错位的可执行文件。
    """
    out_binaries = list(binaries)
    out_datas = []
    seen_binary_dests = {normalize_toc_dest(item[0]).lower() for item in out_binaries}

    for entry in datas:
        dest_norm = normalize_toc_dest(entry[0])
        if dest_norm.lower() == SELENIUM_MACOS_MANAGER_REL:
            if dest_norm.lower() not in seen_binary_dests:
                out_binaries.append((entry[0], entry[1], "BINARY"))
                seen_binary_dests.add(dest_norm.lower())
        else:
            out_datas.append(entry)

    return out_binaries, out_datas


_TOC_TYPE_PRIORITIES = {
    "DEPENDENCY": 3,
    "SYMLINK": 2,
    "BINARY": 1,
    "EXTENSION": 1,
}


def deduplicate_toc(entries: Iterable[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """按目标路径（大小写不敏感，匹配 APFS 默认行为）去重 TOC，按 PyInstaller 规则保留高优先级类型。"""
    order: list[str] = []
    chosen: dict[str, tuple[str, str, str]] = {}
    for entry in entries:
        key = normalize_toc_dest(entry[0]).lower()
        if key not in chosen:
            order.append(key)
            chosen[key] = entry
            continue
        prev = chosen[key]
        prev_prio = _TOC_TYPE_PRIORITIES.get(prev[2], 0)
        new_prio = _TOC_TYPE_PRIORITIES.get(entry[2], 0)
        if new_prio > prev_prio:
            chosen[key] = entry
    return [chosen[key] for key in order]


_MH_MAGIC_64 = 0xFEEDFACF
_LC_SEGMENT_64 = 0x19
_LC_CODE_SIGNATURE = 0x1D
_ARM64_PAGE_SIZE = 0x4000


def sanitize_macho_code_signature(src_path: Path, output_dir: Path) -> Path:
    """修复上游 wheel 中 __LINKEDIT 尾部与 LC_CODE_SIGNATURE 不对齐的 64 位 Mach-O。

    实测 Intel OpenVINO 2026.2.0 macOS wheel 中的 libtbb.12.dylib / libtbbmalloc.2.dylib
    的 __LINKEDIT 末尾比 LC_CODE_SIGNATURE (dataoff + datasize) 多出 16 字节填充，导致
    macOS codesign（含 --remove-signature）直接报 internal error in Code Signing subsystem。

    若检测到该畸形布局，将副本剥离坏签名并截断到 cs_dataoff 写入 output_dir（不修改原
    site-packages），供 PyInstaller COLLECT 正常完成 rpath 修正与 Ad-hoc 重签。
    """
    if not src_path.is_file() or src_path.is_symlink():
        return src_path

    try:
        raw = src_path.read_bytes()
    except OSError:
        return src_path

    if len(raw) < 32:
        return src_path

    magic, _cputype, _cpusubtype, _filetype, ncmds, sizeofcmds, _flags, _reserved = struct.unpack_from("<8I", raw, 0)
    if magic != _MH_MAGIC_64 or 32 + sizeofcmds > len(raw):
        return src_path

    offset = 32
    linkedit_off: int | None = None
    cs_off: int | None = None
    cs_cmdsize = 0
    cs_dataoff = 0
    cs_datasize = 0
    for _ in range(ncmds):
        if offset + 8 > 32 + sizeofcmds:
            return src_path
        cmd, cmdsize = struct.unpack_from("<2I", raw, offset)
        if cmdsize < 8 or offset + cmdsize > 32 + sizeofcmds:
            return src_path
        if cmd == _LC_SEGMENT_64 and cmdsize >= 56:
            segname = raw[offset + 8 : offset + 24].split(b"\x00", 1)[0]
            if segname == b"__LINKEDIT":
                linkedit_off = offset
        elif cmd == _LC_CODE_SIGNATURE and cmdsize >= 16:
            cs_off = offset
            cs_cmdsize = cmdsize
            cs_dataoff, cs_datasize = struct.unpack_from("<2I", raw, offset + 8)
        offset += cmdsize

    if linkedit_off is None or cs_off is None:
        return src_path

    le_fileoff, le_filesize = struct.unpack_from("<2Q", raw, linkedit_off + 40)
    le_end = le_fileoff + le_filesize
    cs_end = cs_dataoff + cs_datasize

    # 正常签名应与 __LINKEDIT 末尾对齐；仅在末尾错位且 LC_CODE_SIGNATURE 为最后一条命令时修复。
    if cs_end == le_end or cs_off + cs_cmdsize != 32 + sizeofcmds:
        return src_path
    if cs_dataoff < le_fileoff or cs_dataoff > len(raw):
        return src_path

    data = bytearray(raw[:cs_dataoff])
    data[cs_off : cs_off + cs_cmdsize] = b"\x00" * cs_cmdsize
    struct.pack_into("<2I", data, 16, ncmds - 1, sizeofcmds - cs_cmdsize)
    new_filesize = cs_dataoff - le_fileoff
    new_vmsize = ((new_filesize + _ARM64_PAGE_SIZE - 1) // _ARM64_PAGE_SIZE) * _ARM64_PAGE_SIZE
    struct.pack_into("<Q", data, linkedit_off + 32, new_vmsize)
    struct.pack_into("<Q", data, linkedit_off + 48, new_filesize)

    digest = hashlib.sha256(str(src_path).encode("utf-8")).hexdigest()[:12]
    sanitized_dir = output_dir / digest
    sanitized_dir.mkdir(parents=True, exist_ok=True)
    dst_path = sanitized_dir / src_path.name
    dst_path.write_bytes(data)
    os.chmod(dst_path, src_path.stat().st_mode & 0o777)
    return dst_path


def sanitize_macho_binaries(
    binaries: Iterable[tuple[str, str, str]],
    output_dir: Path,
) -> list[tuple[str, str, str]]:
    """对 TOC 中的二进制列表执行畸形签名检测与按需副本修复。"""
    result: list[tuple[str, str, str]] = []
    for dest, src, typecode in binaries:
        if typecode == "SYMLINK" or not src:
            result.append((dest, src, typecode))
            continue
        cleaned = sanitize_macho_code_signature(Path(src), output_dir)
        result.append((dest, str(cleaned), typecode))
    return result


def validate_spec_toc(
    binaries: Sequence[tuple[str, str, str]],
    datas: Sequence[tuple[str, str, str]],
) -> None:
    """构建期防回归断言：确认关键运行时组件齐全且不含重型冗余 Qt 库。"""
    bin_dests = [normalize_toc_dest(item[0]).lower() for item in binaries]
    data_dests = [normalize_toc_dest(item[0]).lower() for item in datas]
    all_dests = bin_dests + data_dests

    missing: list[str] = []

    if not any(d == "openvino/libs/libopenvino_arm_cpu_plugin.so" for d in bin_dests):
        missing.append("openvino/libs/libopenvino_arm_cpu_plugin.so")
    if not any(
        d.startswith("openvino/libs/libopenvino_onnx_frontend") and d.endswith(".dylib")
        for d in bin_dests
    ):
        missing.append("openvino/libs/libopenvino_onnx_frontend*.dylib")
    if not any(
        re.fullmatch(r"openvino/libs/libopenvino(?:\.\d+)?\.dylib", d)
        for d in bin_dests
    ):
        missing.append("openvino/libs/libopenvino*.dylib")
    if not any(
        d.startswith("openvino/libs/libtbb") and d.endswith(".dylib")
        for d in bin_dests
    ):
        missing.append("openvino/libs/libtbb*.dylib")

    for required_rapidocr in (
        "rapidocr/models/ch_pp-ocrv4_det_mobile.onnx",
        "rapidocr/models/ch_pp-ocrv4_rec_mobile.onnx",
        "rapidocr/models/ppocr_keys_v1.txt",
    ):
        if required_rapidocr not in all_dests:
            missing.append(required_rapidocr)

    if not any(d.startswith("opencc/clib/share/opencc/") and d.endswith(".ocd2") for d in all_dests):
        missing.append("opencc/clib/share/opencc/*.ocd2")
    if not any(d.startswith("opencc/clib/share/opencc/") and d.endswith(".json") for d in all_dests):
        missing.append("opencc/clib/share/opencc/*.json")

    if SELENIUM_MACOS_MANAGER_REL not in bin_dests:
        missing.append(f"{SELENIUM_MACOS_MANAGER_REL} (in binaries)")

    if missing:
        raise RuntimeError(
            "macOS PyInstaller TOC 缺少必需组件，中止构建：\n  - " + "\n  - ".join(missing)
        )

    forbidden_hits = [
        dest
        for dest in all_dests
        if any(marker in dest for marker in FORBIDDEN_QT_BINARY_MARKERS)
    ]
    if forbidden_hits:
        sample = ", ".join(forbidden_hits[:10])
        raise RuntimeError(f"检测到不应打入 macOS 包的重型 Qt 组件：{sample}")

    infer_models = [d for d in all_dests if d.startswith("rapidocr/") and d.endswith("_infer.onnx")]
    if infer_models:
        raise RuntimeError(f"RapidOCR _infer 模型未被裁剪：{', '.join(infer_models)}")


# ---------- 只读 assets 资源裁剪规则 ----------

def should_include_asset(rel_path: str | Path) -> bool:
    """判断 repo/assets 下的相对路径文件是否应复制到 Contents/Resources/assets/。"""
    posix = Path(rel_path).as_posix().lstrip("/")
    if not posix:
        return False

    parts = posix.split("/")
    if any(part == ".DS_Store" for part in parts):
        return False

    low = posix.lower()
    if low in {p.lower() for p in EXCLUDED_ASSET_FILES}:
        return False

    if low.startswith(EXCLUDED_ASSET_DIR_PREFIXES):
        return False

    if low.endswith(EXCLUDED_ASSET_SUFFIXES):
        return False

    if parts[0].lower() == "screenshot":
        return len(parts) == 2 and parts[1] in RETAINED_SCREENSHOT_FILES

    return True


def stage_bundle_resources(
    app_path: Path,
    repo_root: Path = REPO_ROOT,
    *,
    adb_jar_path: Path | None = None,
) -> dict[str, int]:
    """将裁剪后的只读程序资源复制到 .app/Contents/Resources/ 并核验目录规范。"""
    contents_dir = app_path / "Contents"
    resources_dir = contents_dir / "Resources"
    frameworks_dir = contents_dir / "Frameworks"
    macos_dir = contents_dir / "MacOS"

    assets_src = repo_root / "assets"
    assets_dst = resources_dir / "assets"
    if assets_dst.exists():
        shutil.rmtree(assets_dst)
    assets_dst.mkdir(parents=True, exist_ok=True)

    copied = 0
    skipped = 0
    for src_file in sorted(assets_src.rglob("*")):
        if src_file.is_dir():
            continue
        rel = src_file.relative_to(assets_src)
        if not should_include_asset(rel):
            skipped += 1
            continue
        dst_file = assets_dst / rel
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dst_file)
        copied += 1

    if adb_jar_path is not None:
        if not adb_jar_path.is_file():
            raise FileNotFoundError(f"指定的 ADB 设备端 JAR 不存在：{adb_jar_path}")
        jar_dst = assets_dst / "binary" / "m7a-device-service.jar"
        jar_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(adb_jar_path, jar_dst)
        copied += 1

    for src_path, dst_name in (
        (repo_root / "README.md", "README.md"),
        (repo_root / "assets" / "agent" / "AGENTS.md", "AGENTS.md"),
    ):
        if not src_path.is_file():
            raise FileNotFoundError(f"缺少必需随包文档：{src_path}")
        shutil.copy2(src_path, resources_dir / dst_name)
        copied += 1

    # 写入 macOS 原生应用名本地化资源（en / zh-Hans / zh-Hant）。
    copied += stage_bundle_localizations(app_path)

    # 随包放置「长夜月」彩蛋主题专用 macOS 规范 .icns，切换主题时 Dock 图标与默认图标保持同等清晰度与尺寸。
    if DEFAULT_EVERNIGHT_ICNS_PATH.is_file():
        shutil.copy2(DEFAULT_EVERNIGHT_ICNS_PATH, resources_dir / EVERNIGHT_ICON_FILENAME)
        copied += 1

    # 兼容通过 sys._MEIPASS / "assets" 查找资源的路径：在 Contents/Frameworks/assets 创建相对符号链接。
    frameworks_assets = frameworks_dir / "assets"
    if not frameworks_assets.exists() and not frameworks_assets.is_symlink():
        frameworks_dir.mkdir(parents=True, exist_ok=True)
        os.symlink("../Resources/assets", frameworks_assets)

    # 清理任何残留 .DS_Store，避免破坏签名或引入脏文件。
    for ds_store in app_path.rglob(".DS_Store"):
        if ds_store.is_file() or ds_store.is_symlink():
            ds_store.unlink()

    if macos_dir.is_dir():
        for entry in macos_dir.iterdir():
            if entry.name == ".DS_Store":
                entry.unlink()

    return {"copied": copied, "skipped": skipped}


# ---------- Mach-O 检测、minos 解析与工具函数 ----------

def is_macho_file(path: Path) -> bool:
    """按文件魔数判断普通文件是否为 Mach-O（排除 Java .class 与符号链接）。"""
    if path.is_symlink() or not path.is_file():
        return False
    if path.suffix.lower() in {".class", ".jar", ".zip", ".pyc", ".png", ".jpg", ".ico", ".icns", ".onnx", ".mo"}:
        return False
    try:
        with path.open("rb") as fh:
            header = fh.read(8)
    except OSError:
        return False
    if len(header) < 4:
        return False
    magic = header[:4]
    if magic in _MACHO_THIN_MAGICS:
        return True
    if magic in _MACHO_FAT_MAGICS and len(header) == 8:
        # 0xCAFEBABE 同时也是 Java .class 魔数；Mach-O FAT 头紧随其后的 nfat_arch 数量很小（通常 1~8），
        # 而 Java .class 的 bytes[4:8] 是 (minor_version, major_version >= 45)，大端整数远大于 32。
        fmt = ">I" if magic in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf") else "<I"
        nfat_arch = struct.unpack(fmt, header[4:8])[0]
        return 1 <= nfat_arch <= 32
    return False


def parse_version_tuple(version_str: str) -> tuple[int, ...]:
    """将 '15.0' / '27.0.1' 等版本字符串解析为整型元组。"""
    parts = [int(p) for p in re.findall(r"\d+", version_str)]
    if not parts:
        raise ValueError(f"无法解析版本号：{version_str!r}")
    return tuple(parts)


def compare_versions_le(version: tuple[int, ...], maximum: tuple[int, ...]) -> bool:
    """比较版本元组 version <= maximum（自动右侧补 0 对齐位数）。"""
    length = max(len(version), len(maximum))
    lhs = version + (0,) * (length - len(version))
    rhs = maximum + (0,) * (length - len(maximum))
    return lhs <= rhs


def parse_macho_minos(otool_l_output: str) -> tuple[int, ...] | None:
    """从 `otool -l` 输出中提取 macOS 最低支持系统版本（minos）。"""
    versions: list[tuple[int, ...]] = []
    current_cmd: str | None = None
    in_macos_platform = False

    for raw_line in otool_l_output.splitlines():
        line = raw_line.strip()
        if line.startswith("cmd "):
            current_cmd = line.split(None, 1)[1].strip()
            in_macos_platform = current_cmd == "LC_VERSION_MIN_MACOSX"
            continue

        if current_cmd == "LC_BUILD_VERSION":
            if line.startswith("platform "):
                plat = line.split(None, 1)[1].strip().upper()
                in_macos_platform = plat in {"1", "MACOS"}
            elif in_macos_platform and line.startswith("minos "):
                ver_text = line.split(None, 1)[1].strip()
                if re.match(r"^\d+(?:\.\d+)*$", ver_text):
                    versions.append(parse_version_tuple(ver_text))
        elif current_cmd == "LC_VERSION_MIN_MACOSX":
            if line.startswith("version "):
                ver_text = line.split(None, 1)[1].strip()
                if re.match(r"^\d+(?:\.\d+)*$", ver_text):
                    versions.append(parse_version_tuple(ver_text))

    if not versions:
        return None
    # 若存在多个段（例如多架构输出），取最高 minos 作为保守下限。
    return max(versions, key=lambda v: v + (0,) * max(0, 3 - len(v)))


def run_cmd(
    cmd: Sequence[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    capture: bool = False,
) -> subprocess.CompletedProcess[str]:
    """统一子进程调用（显式 UTF-8 编码，兼容 PYTHONWARNDEFAULTENCODING=1）。"""
    return subprocess.run(
        list(cmd),
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        check=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=capture,
    )


def query_macho_minos(binary_path: Path) -> tuple[int, ...] | None:
    """调用 otool -l 获取二进制文件的 arm64 minos 版本。"""
    proc = subprocess.run(
        ["/usr/bin/otool", "-arch", "arm64", "-l", str(binary_path)],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
    )
    output = proc.stdout if proc.returncode == 0 and proc.stdout.strip() else ""
    if not output:
        proc = subprocess.run(
            ["/usr/bin/otool", "-l", str(binary_path)],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
        )
        if proc.returncode != 0:
            return None
        output = proc.stdout
    return parse_macho_minos(output)


def _python_runtime_binaries() -> list[Path]:
    """返回当前 Python 解释器及其关联的 libpython/Python.framework 主二进制路径。"""
    candidates: list[Path] = []
    exe = Path(sys.executable).resolve()
    if exe.is_file():
        candidates.append(exe)

    libdir = sysconfig.get_config_var("LIBDIR")
    ldlibrary = sysconfig.get_config_var("LDLIBRARY")
    if libdir and ldlibrary:
        lib_path = (Path(libdir) / ldlibrary).resolve()
        if lib_path.is_file() and lib_path not in candidates:
            candidates.append(lib_path)

    # 通过 otool -L 追加直接链接的 Python 库（如 Homebrew Python.framework）
    if sys.platform == "darwin" and exe.is_file():
        proc = subprocess.run(
            ["/usr/bin/otool", "-L", str(exe)],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines()[1:]:
                dep = line.strip().split(" (", 1)[0]
                if "python" in dep.lower() and dep.startswith("/"):
                    dep_path = Path(dep).resolve()
                    if dep_path.is_file() and dep_path not in candidates:
                        candidates.append(dep_path)
    return candidates


def check_build_environment(*, allow_host_python: bool = False) -> None:
    """检查构建宿主机为 Apple Silicon macOS 且 Python minos <= 15.0。"""
    if sys.platform != "darwin":
        raise RuntimeError(f"macOS 打包脚本只能在 macOS 上运行，当前平台为 {sys.platform}")

    machine = platform.machine().lower()
    if machine != "arm64":
        raise RuntimeError(f"当前构建目标仅支持 Apple Silicon (arm64)，当前架构为 {machine}")

    for binary in _python_runtime_binaries():
        minos = query_macho_minos(binary)
        if minos is not None and not compare_versions_le(minos, MAX_ALLOWED_MINOS):
            minos_text = ".".join(str(x) for x in minos)
            msg = (
                f"检测到当前 Python 二进制 ({binary}) 的 Mach-O minos = {minos_text} > {MIN_MACOS_VERSION}，"
                f"产物将无法在 macOS {MIN_MACOS_VERSION}+ 上运行。\n"
                f"请改用 uv 托管的 Python {RECOMMENDED_PYTHON_VERSION} 执行构建：\n"
                f"  uv python install {RECOMMENDED_PYTHON_VERSION}\n"
                f"  uv run --python {RECOMMENDED_PYTHON_VERSION} --group build python tools/macos/build_macos.py\n"
                f"如仅用于本机临时调试，可附加 --allow-host-python 跳过此检查。"
            )
            if allow_host_python:
                print(f"[警告] {msg}", file=sys.stderr)
            else:
                raise RuntimeError(msg)


# ---------- 图标生成（遵循 macOS 824/1024 安全边距 + 平滑超椭圆圆角 + 柔光阴影规范） ----------

def resize_premultiplied(master, size: tuple[int, int]):
    """在预乘 Alpha (RGBa) 空间独立缩放图像，避免透明边缘发黑/发白。"""
    from PIL import Image

    width, height = size
    side = min(width, height)
    if master.size == (side, side):
        scaled = master.copy()
    else:
        scaled = master.convert("RGBa").resize((side, side), resample=Image.Resampling.LANCZOS).convert("RGBA")
    if width == height:
        return scaled
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    canvas.alpha_composite(scaled, ((width - side) // 2, (height - side) // 2))
    return canvas


def make_apple_squircle_mask(
    side: int,
    body_px: int,
    *,
    corner_ratio: float = MACOS_ICON_CORNER_RATIO,
    supersample: int = MACOS_ICON_SUPERSAMPLE,
):
    """生成符合 Apple macOS 连续圆角（kCACornerCurveContinuous）规范的三次贝塞尔超椭圆蒙版。

    与简单 |x|^5+|y|^5=1 近似不同，精确的连续圆角曲线在四条边保持平直并在圆角处平滑过渡，
    既满足 macOS 15 的 824/1024 安全边距规范，也能被 macOS 26/27 IconServices 识别为原生圆角图标，
    避免被系统自动套上灰色外框（squircle jail）。
    """
    from PIL import Image, ImageDraw

    hi = side * supersample
    mask = Image.new("L", (hi, hi), 0)
    draw = ImageDraw.Draw(mask)
    s = body_px * supersample
    inset = (hi - s) / 2.0
    r = s * corner_ratio

    # Apple 连续圆角三次贝塞尔控制点常量（以单角圆角半径 r 归一化）
    a = min(1.52866483 * r, s / 2.0)
    b = 1.08849323 * r
    c = 0.86840689 * r
    d = 0.63149399 * r
    e = 0.37282392 * r
    f = 0.16906013 * r
    g = 0.07491176 * r

    def _cubic(
        p0: tuple[float, float],
        p1: tuple[float, float],
        p2: tuple[float, float],
        p3: tuple[float, float],
        steps: int = 40,
    ) -> list[tuple[float, float]]:
        pts: list[tuple[float, float]] = []
        for i in range(steps + 1):
            t = i / steps
            mt = 1.0 - t
            x = mt**3 * p0[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0]
            y = mt**3 * p0[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1]
            pts.append((x, y))
        return pts

    corner = (
        _cubic((a, 0.0), (b, 0.0), (c, 0.0), (d, g))
        + _cubic((d, g), (e, f), (f, e), (g, d))[1:]
        + _cubic((g, d), (0.0, c), (0.0, b), (0.0, a))[1:]
    )

    x0, y0 = inset, inset
    x1, y1 = inset + s, inset + s
    polygon: list[tuple[float, float]] = []
    polygon.extend((x1 - u, y0 + v) for u, v in corner)
    polygon.extend((x1 - v, y1 - u) for u, v in corner)
    polygon.extend((x0 + u, y1 - v) for u, v in corner)
    polygon.extend((x0 + v, y0 + u) for u, v in corner)

    draw.polygon(polygon, fill=255)
    return mask.resize((side, side), resample=Image.Resampling.LANCZOS)


def _compose_macos_shadow(
    body,
    mask,
    *,
    shadow_opacity: float = MACOS_ICON_SHADOW_OPACITY,
    shadow_blur: float = MACOS_ICON_SHADOW_BLUR,
    shadow_x: float = MACOS_ICON_SHADOW_X,
    shadow_y: float = MACOS_ICON_SHADOW_Y,
    shadow_color: str = MACOS_ICON_SHADOW_COLOR,
):
    """在图标主体下方合成按画布比例缩放的柔和阴影。"""
    from PIL import Image, ImageColor, ImageFilter

    if shadow_opacity <= 0:
        return body

    side = body.width
    scale = side / float(MACOS_ICON_REFERENCE_SIZE)
    dx = round(shadow_x * scale)
    dy = round(shadow_y * scale)
    shadow_mask = Image.new("L", (side, side), 0)
    shadow_mask.paste(mask, (dx, dy))
    blur = shadow_blur * scale
    if blur > 0:
        shadow_mask = shadow_mask.filter(ImageFilter.GaussianBlur(radius=blur))
    shadow_alpha = shadow_mask.point([round(value * shadow_opacity) for value in range(256)])
    rgb = ImageColor.getrgb(shadow_color)
    shadow = Image.new("RGBA", (side, side), (*rgb, 0))
    shadow.putalpha(shadow_alpha)
    return Image.alpha_composite(shadow, body)


def render_macos_icon_master(
    source_image,
    *,
    target_size: int = MACOS_ICON_REFERENCE_SIZE,
    body_ratio: float = MACOS_ICON_BODY_RATIO,
    corner_ratio: float = MACOS_ICON_CORNER_RATIO,
    supersample: int = MACOS_ICON_SUPERSAMPLE,
    shadow_opacity: float = MACOS_ICON_SHADOW_OPACITY,
    shadow_blur: float = MACOS_ICON_SHADOW_BLUR,
    shadow_x: float = MACOS_ICON_SHADOW_X,
    shadow_y: float = MACOS_ICON_SHADOW_Y,
    shadow_color: str = MACOS_ICON_SHADOW_COLOR,
):
    """将高清方图或 Windows 满格图标规范化为 1024x1024 macOS 标准图标母图。

    - 未裁圆角的满幅原画（四角不透明）：按 824/1024 主体比例裁切 Apple 连续圆角并叠加柔光阴影。
    - 已带圆角但主体占满画布（> 85%）的 Windows ICO：按主体包围盒居中缩放至 824/1024、套用连续圆角并叠加阴影。
    - 已带 macOS 安全留白（<= 85%）的图标：直接预乘 Alpha 缩放，不重复缩小。
    """
    from PIL import Image, ImageChops, ImageOps

    image = ImageOps.exif_transpose(source_image).convert("RGBA")
    if image.width != image.height:
        side = max(image.size)
        square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        square.alpha_composite(image, ((side - image.width) // 2, (side - image.height) // 2))
        image = square

    alpha = image.getchannel("A")
    corners_opaque = all(
        alpha.getpixel(pt) >= 250
        for pt in ((0, 0), (image.width - 1, 0), (0, image.height - 1), (image.width - 1, image.height - 1))
    )

    body_px = round(target_size * body_ratio)
    inset = (target_size - body_px) // 2
    effective_ss = max(1, min(supersample, 12000 // target_size))

    if corners_opaque:
        mask = make_apple_squircle_mask(
            target_size,
            body_px,
            corner_ratio=corner_ratio,
            supersample=effective_ss,
        )
        artwork = resize_premultiplied(image, (body_px, body_px))
        body = Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
        body.alpha_composite(artwork, (inset, inset))
        body.putalpha(ImageChops.multiply(body.getchannel("A"), mask))
        return _compose_macos_shadow(
            body,
            mask,
            shadow_opacity=shadow_opacity,
            shadow_blur=shadow_blur,
            shadow_x=shadow_x,
            shadow_y=shadow_y,
            shadow_color=shadow_color,
        )

    # 已有透明角：检查主体占画布比例；超过 85% 视为 Windows 满格图标，需缩放到 macOS 824/1024 安全边距。
    opaque_bbox = alpha.point(lambda a: 255 if a >= 128 else 0).getbbox()
    if opaque_bbox is None:
        return resize_premultiplied(image, (target_size, target_size))

    bw = opaque_bbox[2] - opaque_bbox[0]
    bh = opaque_bbox[3] - opaque_bbox[1]
    if max(bw, bh) / float(image.width) <= 0.85:
        return resize_premultiplied(image, (target_size, target_size))

    cropped = image.crop(opaque_bbox)
    crop_side = max(cropped.width, cropped.height)
    if cropped.width != cropped.height:
        normalized = Image.new("RGBA", (crop_side, crop_side), (0, 0, 0, 0))
        normalized.alpha_composite(
            cropped,
            ((crop_side - cropped.width) // 2, (crop_side - cropped.height) // 2),
        )
        cropped = normalized

    mask = make_apple_squircle_mask(
        target_size,
        body_px,
        corner_ratio=corner_ratio,
        supersample=effective_ss,
    )
    artwork = resize_premultiplied(cropped, (body_px, body_px))
    body = Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
    body.alpha_composite(artwork, (inset, inset))
    body.putalpha(ImageChops.multiply(body.getchannel("A"), mask))
    return _compose_macos_shadow(
        body,
        body.getchannel("A"),
        shadow_opacity=shadow_opacity,
        shadow_blur=shadow_blur,
        shadow_x=shadow_x,
        shadow_y=shadow_y,
        shadow_color=shadow_color,
    )


def generate_icns(source_path: Path, output_icns: Path) -> Path:
    """从高清原画 PNG 或 ICO 生成符合 macOS 规范的多尺寸 .icns 图标文件。"""
    from PIL import Image

    if not source_path.is_file():
        raise FileNotFoundError(f"找不到源图标文件：{source_path}")

    output_icns.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="m7a-iconset-") as tmp_dir:
        iconset_dir = Path(tmp_dir) / "March7th.iconset"
        iconset_dir.mkdir(parents=True, exist_ok=True)

        with Image.open(source_path) as src:
            available_sizes = set(src.info.get("sizes") or ())
            if hasattr(src, "ico") and available_sizes:
                largest_size = max(available_sizes, key=lambda s: s[0] * s[1])
                raw_image = src.ico.getimage(largest_size).convert("RGBA")
            else:
                src.load()
                raw_image = src.copy()

        master = render_macos_icon_master(raw_image)
        for filename, dim in ICONSET_ENTRIES:
            frame = resize_premultiplied(master, (dim, dim))
            frame.save(iconset_dir / filename, format="PNG", optimize=True)

        run_cmd(["/usr/bin/iconutil", "-c", "icns", str(iconset_dir), "-o", str(output_icns)])

    if not output_icns.is_file() or output_icns.stat().st_size == 0:
        raise RuntimeError(f"生成 .icns 失败：{output_icns}")
    return output_icns


def prepare_macos_icns(work_dir: Path, *, icon_source: Path | None = None) -> Path:
    """准备打包使用的 macOS .icns：优先使用显式原图生成，其次复用预生成的规范 .icns，最后回退 ICO。"""
    target_icns = work_dir / ICON_FILENAME
    target_icns.parent.mkdir(parents=True, exist_ok=True)

    if icon_source is not None:
        return generate_icns(icon_source, target_icns)

    if DEFAULT_MACOS_ICNS_PATH.is_file():
        with DEFAULT_MACOS_ICNS_PATH.open("rb") as fh:
            if fh.read(4) == b"icns":
                shutil.copy2(DEFAULT_MACOS_ICNS_PATH, target_icns)
                return target_icns

    return generate_icns(DEFAULT_ICO_PATH, target_icns)


# ---------- 前置资源检查 / 准备 ----------

def resolve_adb_jar(explicit_path: Path | None, *, allow_missing: bool = False) -> Path | None:
    """解析 m7a-device-service.jar 路径。"""
    if explicit_path is not None:
        resolved = explicit_path.resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"找不到 --adb-jar 指定的文件：{resolved}")
        return resolved

    for candidate in DEFAULT_ADB_JAR_CANDIDATES:
        if candidate.is_file():
            return candidate

    if allow_missing:
        print("[警告] 未找到 m7a-device-service.jar（已启用 --allow-missing-adb-jar，将继续构建）", file=sys.stderr)
        return None

    raise FileNotFoundError(
        "未找到 ADB 设备端服务 JAR（Android/device-service/build/outputs/m7a-device-service.jar）。\n"
        "请先运行 ./.github/scripts/stage-adb-service.sh，或通过 --adb-jar 指定路径；"
        "若仅做本地无 Android SDK 调试，可附加 --allow-missing-adb-jar。"
    )


def ensure_prerequisites(
    repo_root: Path = REPO_ROOT,
    *,
    prepare_resources: bool = False,
) -> None:
    """检查翻译 .mo 与 RapidOCR MOBILE 模型是否就绪，必要时按选项自动准备。"""
    missing_mo = [
        lang
        for lang in REQUIRED_LOCALES
        if not (repo_root / "assets" / "locales" / lang / "LC_MESSAGES" / "march7th.mo").is_file()
    ]
    if missing_mo:
        if prepare_resources:
            print(f"[*] 编译翻译目录（缺失：{', '.join(missing_mo)}）...")
            run_cmd([sys.executable, "-m", "tools.i18n", "compile"], cwd=repo_root)
        else:
            raise FileNotFoundError(
                f"缺少已编译的翻译目录 .mo（{', '.join(missing_mo)}），请先运行：python -m tools.i18n compile"
            )

    import rapidocr

    rapidocr_models = Path(rapidocr.__file__).resolve().parent / "models"
    required_models = (
        "ch_PP-OCRv4_det_mobile.onnx",
        "ch_PP-OCRv4_rec_mobile.onnx",
        "ppocr_keys_v1.txt",
    )
    missing_models = [name for name in required_models if not (rapidocr_models / name).is_file()]
    if missing_models:
        if prepare_resources:
            print(f"[*] 准备 RapidOCR MOBILE 模型（缺失：{', '.join(missing_models)}）...")
            run_cmd([sys.executable, str(repo_root / "build.py"), "--task", "ocr"], cwd=repo_root)
        else:
            raise FileNotFoundError(
                f"缺少 RapidOCR MOBILE 模型（{', '.join(missing_models)}），请先运行：python build.py --task ocr"
            )


# ---------- 编译 macOS 系统内置 WebKit 云游戏宿主 ----------

def compile_webkit_host(
    output_path: Path,
    *,
    source_path: Path = WEBKIT_HOST_SOURCE,
    min_macos_version: str = MIN_MACOS_VERSION,
) -> Path:
    """编译纯系统框架 Swift 辅助进程 m7a-webview-host（纯 arm64，minos <= 15.0）。"""
    if not source_path.is_file():
        raise FileNotFoundError(f"缺少 macOS WebKit 宿主源码：{source_path}")
    swiftc = Path("/usr/bin/swiftc")
    if not swiftc.is_file() or not os.access(swiftc, os.X_OK):
        raise RuntimeError("未找到 /usr/bin/swiftc，请安装 Xcode Command Line Tools 后再构建 macOS 安装包")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    run_cmd(
        [
            str(swiftc),
            "-O",
            "-target",
            f"arm64-apple-macos{min_macos_version}",
            "-framework",
            "AppKit",
            "-framework",
            "WebKit",
            "-framework",
            "Foundation",
            "-framework",
            "Security",
            str(source_path),
            "-o",
            str(output_path),
        ]
    )
    output_path.chmod(0o755)

    archs = run_cmd(["/usr/bin/lipo", "-archs", str(output_path)], capture=True).stdout.strip().split()
    if archs != ["arm64"]:
        raise RuntimeError(f"{output_path.name} 架构异常，期望纯 arm64，实际：{archs}")
    minos = query_macho_minos(output_path)
    if minos is not None and not compare_versions_le(minos, MAX_ALLOWED_MINOS):
        raise RuntimeError(
            f"{output_path.name} minos={'.'.join(str(x) for x in minos)} 超过 {MIN_MACOS_VERSION}"
        )
    return output_path


# ---------- 包内原生二进制收尾：selenium-manager 瘦身 & OpenVINO hwloc rpath 修复 ----------

def fixup_bundle_binaries(app_path: Path) -> None:
    """对 .app 内个别第三方 Mach-O 做 arm64 瘦身与可移植动态库路径修复。"""
    frameworks_dir = app_path / "Contents" / "Frameworks"

    # 1. 确保 selenium-manager 具有可执行权限并瘦身为纯 arm64。
    selenium_manager = frameworks_dir / SELENIUM_MACOS_MANAGER_REL
    if selenium_manager.is_file() and not selenium_manager.is_symlink():
        selenium_manager.chmod(0o755)
        archs_proc = run_cmd(["/usr/bin/lipo", "-archs", str(selenium_manager)], capture=True)
        archs = archs_proc.stdout.strip().split()
        if "arm64" not in archs:
            raise RuntimeError(f"selenium-manager 不包含 arm64 架构：{archs}")
        if len(archs) > 1:
            thinned = selenium_manager.with_suffix(".arm64.tmp")
            try:
                run_cmd(["/usr/bin/lipo", "-thin", "arm64", str(selenium_manager), "-output", str(thinned)])
                thinned.chmod(0o755)
                thinned.replace(selenium_manager)
            finally:
                if thinned.exists():
                    thinned.unlink()

    # 2. 修复 OpenVINO wheel 中 libhwloc.dylib 与 libtbbbind_2_5.3.dylib 硬编码的 /usr/local/lib/libhwloc.15.dylib。
    openvino_libs = frameworks_dir / "openvino" / "libs"
    hwloc = openvino_libs / "libhwloc.dylib"
    tbbbind = openvino_libs / "libtbbbind_2_5.3.dylib"
    if hwloc.is_file() and not hwloc.is_symlink():
        run_cmd(["/usr/bin/install_name_tool", "-id", "@loader_path/libhwloc.dylib", str(hwloc)])
    if tbbbind.is_file() and not tbbbind.is_symlink() and hwloc.is_file():
        otool_out = run_cmd(["/usr/bin/otool", "-L", str(tbbbind)], capture=True).stdout
        for line in otool_out.splitlines()[1:]:
            dep = line.strip().split(" (", 1)[0]
            if dep.startswith("/usr/local/") and "libhwloc" in dep:
                run_cmd(
                    [
                        "/usr/bin/install_name_tool",
                        "-change",
                        dep,
                        "@loader_path/libhwloc.dylib",
                        str(tbbbind),
                    ]
                )

    # 3. 校验 Contents/MacOS/ 下仅包含 Mach-O 可执行文件。
    macos_dir = app_path / "Contents" / "MacOS"
    if not macos_dir.is_dir():
        raise RuntimeError(f"缺少 Contents/MacOS 目录：{macos_dir}")
    non_macho = [p.name for p in macos_dir.iterdir() if not is_macho_file(p)]
    if non_macho:
        raise RuntimeError(f"Contents/MacOS/ 包含非 Mach-O 文件，将破坏代码签名：{non_macho}")


# ---------- 自底向上 Ad-hoc 签名 ----------

def sign_app_bundle(app_path: Path) -> None:
    """清除扩展属性并自底向上对整个 .app 执行免费 Ad-hoc 签名，随后严格校验。"""
    run_cmd(["/usr/bin/xattr", "-cr", str(app_path)])

    macos_dir = app_path / "Contents" / "MacOS"
    main_exe = macos_dir / APP_NAME

    inner_machos: list[Path] = []
    helper_exes: list[Path] = []
    frameworks: list[Path] = []

    for root, dirs, files in os.walk(app_path):
        root_path = Path(root)
        for dname in dirs:
            dpath = root_path / dname
            if dname.endswith(".framework") and not dpath.is_symlink():
                frameworks.append(dpath)
        for fname in files:
            fpath = root_path / fname
            if not is_macho_file(fpath):
                continue
            if fpath.parent == macos_dir:
                if fpath != main_exe:
                    helper_exes.append(fpath)
            else:
                inner_machos.append(fpath)

    # 1. 最深层原生 Mach-O 优先签名（dylib / so / selenium-manager / framework 内部二进制）
    for target in sorted(inner_machos, key=lambda p: (len(p.parts), str(p)), reverse=True):
        run_cmd(["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(target)])

    # 2. 嵌套 .framework 从深到浅签名
    for fw in sorted(frameworks, key=lambda p: (len(p.parts), str(p)), reverse=True):
        run_cmd(["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(fw)])

    # 3. 辅助 CLI 入口（m7a）
    for helper in sorted(helper_exes):
        run_cmd(["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(helper)])

    # 4. 主 GUI 入口（March7th Assistant）
    if not main_exe.is_file():
        raise FileNotFoundError(f"缺少主入口可执行文件：{main_exe}")
    run_cmd(["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(main_exe)])

    # 5. 外层 .app 包整体签名与深度严格校验
    run_cmd(["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(app_path)])
    run_cmd(["/usr/bin/codesign", "--verify", "--deep", "--strict", "--verbose=2", str(app_path)])


# ---------- DMG 制作与哈希 ----------

def directory_size_bytes(path: Path) -> int:
    """计算目录真实占用字节数（不重复追踪符号链接目标）。"""
    total = 0
    for root, _, files in os.walk(path):
        root_path = Path(root)
        for fname in files:
            fpath = root_path / fname
            if not fpath.is_symlink():
                try:
                    total += fpath.stat().st_size
                except OSError:
                    pass
    return total


def sha256_file(path: Path) -> str:
    """计算文件 SHA-256 十六进制摘要。"""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_dmg_settings(app_path: Path, *, volume_icon: Path | None = None) -> dict[str, object]:
    """生成 dmgbuild 的设置：.app 与 /Applications 替身、背景图、窗口大小和图标位置。"""
    settings: dict[str, object] = {
        "format": "UDZO",
        "filesystem": "HFS+",
        # 镜像里的名字固定为 March7th Assistant.app，和图标位置的键对应
        "files": [(str(app_path), APP_BUNDLE_NAME)],
        "symlinks": {"Applications": "/Applications"},
        # 不要设置 hide_extensions：dmgbuild 会调用 SetFile -a E 写入 com.apple.FinderInfo，
        # 导致 codesign --verify --deep --strict 报 Finder information detritus 错误；
        # macOS Finder 原生就会隐藏 .app 扩展名并显示本地化名称。
        "background": str(DMG_BACKGROUND_PATH),
        "window_rect": DMG_WINDOW_RECT,
        "default_view": "icon-view",
        "show_status_bar": False,
        "show_tab_view": False,
        "show_toolbar": False,
        "show_pathbar": False,
        "show_sidebar": False,
        "show_icon_preview": False,
        "arrange_by": None,
        "icon_size": DMG_ICON_SIZE,
        "text_size": DMG_TEXT_SIZE,
        "icon_locations": dict(DMG_ICON_LOCATIONS),
    }
    if volume_icon is not None:
        settings["icon"] = str(volume_icon)
    return settings


def create_dmg(
    app_path: Path,
    output_dmg: Path,
    *,
    volume_name: str = DMG_VOLUME_NAME,
    volume_icon: Path | None = None,
) -> tuple[Path, str]:
    """用 dmgbuild 创建 UDZO DMG（.app、/Applications 替身、背景图与窗口布局），并写出 .sha256 文件。"""
    try:
        import dmgbuild
    except ImportError as exc:
        raise RuntimeError("缺少 dmgbuild，请先执行 uv sync --group build") from exc

    output_dmg.parent.mkdir(parents=True, exist_ok=True)
    if output_dmg.exists():
        output_dmg.unlink()

    dmgbuild.build_dmg(str(output_dmg), volume_name, settings=build_dmg_settings(app_path, volume_icon=volume_icon))

    if not output_dmg.is_file() or output_dmg.stat().st_size == 0:
        raise RuntimeError(f"生成 DMG 失败：{output_dmg}")

    digest = sha256_file(output_dmg)
    sha_file = output_dmg.with_name(f"{output_dmg.name}.sha256")
    sha_file.write_text(f"{digest}  {output_dmg.name}\n", encoding="utf-8")
    return output_dmg, digest


# ---------- 主构建流程 ----------

def run_pyinstaller(
    *,
    spec_path: Path,
    work_dir: Path,
    dist_dir: Path,
    icon_path: Path,
    clean: bool = True,
) -> Path:
    """运行 PyInstaller 构建 March7th Assistant.app 并清理冗余中间 COLLECT 目录。"""
    work_dir.mkdir(parents=True, exist_ok=True)
    dist_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["M7A_MACOS_ICON"] = str(icon_path.resolve())
    env["M7A_MACOS_WORK_DIR"] = str(work_dir.resolve())
    env.setdefault("PYTHONIOENCODING", "utf-8")

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--workpath",
        str(work_dir / "pyinstaller"),
        "--distpath",
        str(dist_dir),
    ]
    if clean:
        cmd.append("--clean")
    cmd.append(str(spec_path))

    run_cmd(cmd, cwd=REPO_ROOT, env=env)

    app_path = dist_dir / APP_BUNDLE_NAME
    if not app_path.is_dir():
        raise RuntimeError(f"PyInstaller 未生成预期的 .app 包：{app_path}")

    # 删除 COLLECT 生成的同名中间目录，避免 dist/macos 下保存双份约 500MB 文件。
    intermediate_dir = dist_dir / APP_NAME
    if intermediate_dir.is_dir():
        shutil.rmtree(intermediate_dir)

    return app_path


def build_macos(args: argparse.Namespace) -> int:
    """执行完整 macOS 打包流程。"""
    work_dir = Path(args.work_dir).resolve()
    dist_dir = Path(args.dist_dir).resolve()
    output_dmg = Path(args.output_dmg).resolve() if args.output_dmg else (dist_dir / DMG_FILENAME)

    print("[1/7] 检查 macOS 构建环境与 Python minos...")
    check_build_environment(allow_host_python=args.allow_host_python)

    print("[2/7] 检查/准备前置资源（翻译 .mo、RapidOCR 模型、ADB 设备端 JAR）...")
    ensure_prerequisites(REPO_ROOT, prepare_resources=args.prepare_resources)
    adb_jar = resolve_adb_jar(
        Path(args.adb_jar) if args.adb_jar else None,
        allow_missing=args.allow_missing_adb_jar,
    )

    print("[3/7] 准备 macOS 应用图标 (.icns)...")
    icon_source = Path(args.icon_source).resolve() if args.icon_source else None
    icon_path = prepare_macos_icns(work_dir, icon_source=icon_source)
    print(f"      已就绪图标：{icon_path}")

    print("[4/7] 运行 PyInstaller 构建单 .app 双入口应用...")
    app_path = run_pyinstaller(
        spec_path=SPEC_PATH,
        work_dir=work_dir,
        dist_dir=dist_dir,
        icon_path=icon_path,
        clean=not args.no_clean,
    )

    print("[5/7] 复制并裁剪只读资源、编译内置 WebKit 宿主并修复原生二进制...")
    stats = stage_bundle_resources(app_path, REPO_ROOT, adb_jar_path=adb_jar)
    webkit_host_path = compile_webkit_host(app_path / "Contents" / "MacOS" / WEBKIT_HOST_EXECUTABLE_NAME)
    fixup_bundle_binaries(app_path)
    print(f"      资源已放置：复制 {stats['copied']} 项，排除 {stats['skipped']} 项")
    print(f"      内置 WebKit 宿主：{webkit_host_path.name} ({webkit_host_path.stat().st_size / 1024:.0f} KiB)")

    print("[6/7] 自底向上执行 Ad-hoc 代码签名并校验...")
    sign_app_bundle(app_path)

    app_size_mb = directory_size_bytes(app_path) / (1024 * 1024)
    print(f"      .app 体积：{app_size_mb:.1f} MiB ({app_path})")

    if args.skip_dmg:
        print("[7/7] 已按参数跳过 DMG 生成。")
        return 0

    print("[7/7] 生成可拖拽安装 DMG 镜像...")
    dmg_path, digest = create_dmg(app_path, output_dmg, volume_icon=icon_path)
    dmg_size_mb = dmg_path.stat().st_size / (1024 * 1024)
    print(f"      .dmg 体积：{dmg_size_mb:.1f} MiB ({dmg_path})")
    print(f"      SHA-256  ：{digest}")
    return 0


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="构建 March7th Assistant macOS arm64 应用包与 DMG 镜像",
    )
    parser.add_argument("--work-dir", default=str(DEFAULT_WORK_DIR), help="构建临时目录（默认 build/macos）")
    parser.add_argument("--dist-dir", default=str(DEFAULT_DIST_DIR), help="产物输出目录（默认 dist/macos）")
    parser.add_argument("--output-dmg", default=None, help="自定义输出 DMG 路径（默认 dist/macos/March7thAssistant_full_macos_arm64.dmg）")
    parser.add_argument("--adb-jar", default=None, help="指定 m7a-device-service.jar 路径")
    parser.add_argument("--icon-source", default=None, help="从指定高清 PNG/ICO 重新生成 macOS .icns 图标")
    parser.add_argument("--allow-missing-adb-jar", action="store_true", help="缺少 ADB 设备端 JAR 时仅警告（仅供本地无 SDK 调试）")
    parser.add_argument("--allow-host-python", action="store_true", help="允许使用 minos > 15.0 的本机 Python（仅供本地临时调试）")
    parser.add_argument("--prepare-resources", action="store_true", help="若缺少 .mo 或 RapidOCR 模型则自动调用工具生成")
    parser.add_argument("--skip-dmg", action="store_true", help="仅生成并签名 .app，不创建 DMG")
    parser.add_argument("--no-clean", action="store_true", help="跳过 PyInstaller --clean")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return build_macos(args)
    except Exception as exc:
        print(f"[错误] macOS 打包失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
