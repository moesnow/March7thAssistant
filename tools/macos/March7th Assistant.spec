# -*- mode: python ; coding: utf-8 -*-
"""macOS Apple Silicon (arm64) 单 .app 双入口 PyInstaller Spec。

在同一个 March7th Assistant.app 中提供：
  - Contents/MacOS/March7th Assistant  （GUI 入口，app.py，console=False）
  - Contents/MacOS/m7a                 （CLI / 任务子进程 / AI Agent 入口，main.py，console=True）
两者共享同一份 Contents/Frameworks/ 与 Contents/Resources/，避免重复打包重型依赖。
"""

import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

REPO_ROOT = os.path.abspath(os.path.join(SPECPATH, "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from pathlib import Path

from tools.macos.build_macos import (  # noqa: E402
    APP_BUNDLE_NAME,
    APP_NAME,
    BUNDLE_IDENTIFIER,
    CLI_EXECUTABLE_NAME,
    EXCLUDED_QT_MODULES,
    build_info_plist,
    deduplicate_toc,
    is_excluded_spec_entry,
    read_repo_version,
    reclassify_selenium_manager,
    sanitize_macho_binaries,
    validate_spec_toc,
)

OPENSSL_RUNTIME_HOOKS = [os.path.join(REPO_ROOT, "tools", "pyi_rth_openssl_env.py")]

COMMON_HIDDEN_IMPORTS = [
    # Selenium 浏览器驱动与 macOS 系统内置 WebKit 云游戏适配器
    "module.game.cloud_errors",
    "module.game.cloud_webkit",
    "module.automation.webkit_input",
    "selenium.webdriver.chrome.webdriver",
    "selenium.webdriver.chrome.service",
    "selenium.webdriver.chrome.options",
    "selenium.webdriver.edge.webdriver",
    "selenium.webdriver.edge.service",
    "selenium.webdriver.edge.options",
    "selenium.webdriver.chromium.webdriver",
    "selenium.webdriver.chromium.service",
    "selenium.webdriver.chromium.options",
    "selenium.webdriver.remote.webdriver",
    "selenium.webdriver.remote.connection",
    "selenium.webdriver.common.service",
    "selenium.webdriver.common.selenium_manager",
    # macOS PyObjC（playsound3 / pyautogui / PlayCover / 托盘事件补丁）
    "AppKit",
    "Foundation",
    "Cocoa",
    "Quartz",
    "Quartz.CoreGraphics",
    "objc",
    # 动态加载的 OCR 与繁简转换引擎
    "opencc",
    "opencc.clib",
    "opencc.clib.opencc_clib",
    "rapidocr",
    "rapidocr.inference_engine.openvino",
    "rapidocr.inference_engine.openvino.main",
    "rapidocr.inference_engine.openvino.device_config",
    "rapidocr.inference_engine.onnxruntime",
    "rapidocr.inference_engine.onnxruntime.main",
    "rapidocr.inference_engine.onnxruntime.provider_config",
    "openvino",
    "openvino.runtime",
    "onnxruntime",
]

# OpenVINO (macOS arm64)：收集 ARM CPU 插件、ONNX 前端、核心 runtime 与 TBB。
# 排除 libhwloc.dylib 与 libtbbbind*：实测 Intel OpenVINO wheel 中 libhwloc.dylib 的 __LINKEDIT
# 布局会导致 PyInstaller install_name_tool 报错，且仅可选 NUMA 绑定库 libtbbbind 引用它；
# Apple Silicon 为统一内存架构，libopenvino / libopenvino_arm_cpu_plugin / libtbb 均不依赖两者。
shared_binaries = collect_dynamic_libs(
    "openvino",
    search_patterns=[
        "libopenvino_arm_cpu_plugin.so",
        "libopenvino_onnx_frontend*.dylib",
        "libopenvino.[0-9]*.dylib",
        "libopenvino.dylib",
        "libopenvino_c*.dylib",
        "libtbb.[0-9]*.dylib",
        "libtbb.dylib",
        "libtbbmalloc*.dylib",
    ],
)

# 显式收集 macOS selenium-manager 作为 BINARY（确保 BUNDLE 放入 Contents/Frameworks 并瘦身至 arm64）。
for _src, _dst in collect_data_files(
    "selenium",
    includes=["webdriver/common/macos/selenium-manager"],
):
    shared_binaries.append((_src, _dst))

# RapidOCR 模型与配置、OpenCC 词库数据（*_infer.onnx 与 opencc/clib/{bin,lib,include} 在下方统一裁剪）。
shared_datas = []
shared_datas += collect_data_files("rapidocr")
shared_datas += collect_data_files("opencc", includes=["clib/share/opencc/*"])

COMMON_EXCLUDES = [*EXCLUDED_QT_MODULES, "tkinter", "_tkinter"]

gui_a = Analysis(
    [os.path.join(REPO_ROOT, "app.py")],
    pathex=[REPO_ROOT],
    binaries=list(shared_binaries),
    datas=list(shared_datas),
    hiddenimports=list(COMMON_HIDDEN_IMPORTS),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=OPENSSL_RUNTIME_HOOKS,
    excludes=list(COMMON_EXCLUDES),
    noarchive=False,
    optimize=0,
)

cli_a = Analysis(
    [os.path.join(REPO_ROOT, "main.py")],
    pathex=[REPO_ROOT],
    binaries=list(shared_binaries),
    datas=list(shared_datas),
    hiddenimports=list(COMMON_HIDDEN_IMPORTS),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=OPENSSL_RUNTIME_HOOKS,
    excludes=list(COMMON_EXCLUDES),
    noarchive=False,
    optimize=0,
)

# 合并双入口依赖、过滤冗余项、将 selenium-manager 归类为 BINARY 并执行构建期完整性断言。
merged_binaries = [
    item for item in (list(gui_a.binaries) + list(cli_a.binaries)) if not is_excluded_spec_entry(item[0])
]
merged_datas = [
    item for item in (list(gui_a.datas) + list(cli_a.datas)) if not is_excluded_spec_entry(item[0])
]
merged_binaries, merged_datas = reclassify_selenium_manager(merged_binaries, merged_datas)
merged_binaries = deduplicate_toc(merged_binaries)
merged_datas = deduplicate_toc(merged_datas)

_work_dir = Path(os.environ.get("M7A_MACOS_WORK_DIR") or os.path.join(REPO_ROOT, "build", "macos"))
merged_binaries = sanitize_macho_binaries(merged_binaries, _work_dir / "sanitized_binaries")

validate_spec_toc(merged_binaries, merged_datas)

gui_pyz = PYZ(gui_a.pure)
cli_pyz = PYZ(cli_a.pure)

gui_exe = EXE(
    gui_pyz,
    gui_a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch="arm64",
    codesign_identity=None,
    entitlements_file=None,
)

cli_exe = EXE(
    cli_pyz,
    cli_a.scripts,
    [],
    exclude_binaries=True,
    name=CLI_EXECUTABLE_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch="arm64",
    codesign_identity=None,
    entitlements_file=None,
)

# 注意顺序：PyInstaller 6 的 COLLECT 会继承最后一个 EXE 的 console 属性，
# 必须将 console=False 的 gui_exe 放在 cli_exe 之后，避免 BUNDLE 错误写入 LSBackgroundOnly=True。
coll = COLLECT(
    cli_exe,
    gui_exe,
    merged_binaries,
    merged_datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)

raw_version = read_repo_version(REPO_ROOT)
info_plist = build_info_plist(raw_version)

icon_path = os.environ.get("M7A_MACOS_ICON")
if not icon_path:
    for _candidate in (
        os.path.join(REPO_ROOT, "build", "macos", "March7th.icns"),
        os.path.join(REPO_ROOT, "tools", "macos", "March7th.icns"),
        os.path.join(REPO_ROOT, "assets", "logo", "March7th.ico"),
    ):
        if os.path.isfile(_candidate):
            icon_path = _candidate
            break

app = BUNDLE(
    coll,
    name=APP_BUNDLE_NAME,
    icon=icon_path,
    bundle_identifier=BUNDLE_IDENTIFIER,
    version=str(info_plist["CFBundleShortVersionString"]),
    info_plist=info_plist,
)
