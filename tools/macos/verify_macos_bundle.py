# coding:utf-8
"""macOS 打包产物自动化离线验收脚本（本机与 CI 共用）。

验证流程：
1. 挂载 DMG（校验 /Applications 替身、背景图与窗口布局），将 March7th Assistant.app 复制到含空格与中文的独立临时目录并卸载 DMG；
2. 静态检查：双入口纯 arm64、全部 Mach-O 无 Homebrew/本机绝对路径依赖且 minos <= 15.0、无 Windows 垃圾与重型冗余 Qt 库、
   必需资源与 Info.plist 完整、codesign --verify --deep --strict 通过；
3. 脱离源码与 Python 环境的动态验收：在临时 HOME、最小 Finder PATH、cwd=/ 下校验 m7a --version / --status / --list --json；
4. 只读 .app（chmod -R a-w）验收：用户数据读写、日志记录、zh_TW/OpenCC 与 RapidOCR（OpenVINO + ONNX Runtime）离线推理、签名完好；
5. 覆盖升级模拟：重新从 DMG 覆盖复制 .app 后验证用户配置不丢失；
6. GUI 冒烟验证（检测到图形会话或显式 --gui-smoke 时）：启动、单实例 IPC 与优雅退出。
"""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.macos.build_macos import (  # noqa: E402
    APP_BUNDLE_NAME,
    APP_NAME,
    BUNDLE_DEVELOPMENT_REGION,
    BUNDLE_IDENTIFIER,
    BUNDLE_LOCALIZED_DISPLAY_NAMES,
    CLI_EXECUTABLE_NAME,
    DEFAULT_DIST_DIR,
    DMG_BACKGROUND_SIZE,
    DMG_FILENAME,
    DMG_ICON_LOCATIONS,
    DMG_ICON_SIZE,
    DMG_TEXT_SIZE,
    DMG_WINDOW_RECT,
    EVERNIGHT_ICON_FILENAME,
    FORBIDDEN_QT_BINARY_MARKERS,
    ICON_FILENAME,
    MAX_ALLOWED_MINOS,
    MIN_MACOS_VERSION,
    REQUIRED_LOCALES,
    SELENIUM_MACOS_MANAGER_REL,
    WEBKIT_BRIDGE_REL,
    WEBKIT_HOST_EXECUTABLE_NAME,
    compare_versions_le,
    is_macho_file,
    parse_bundle_versions,
    query_macho_minos,
    read_repo_version,
)

FORBIDDEN_DYLIB_PREFIXES = ("/opt/homebrew/", "/usr/local/", "/Users/")
FORBIDDEN_ASSET_REL_PATHS = (
    "assets/binary/7za.exe",
    "assets/binary/aria2c.exe",
    "assets/logo/Terminal.ico",
    "assets/logo/Updater.ico",
    "assets/screenshot/README.png",
    "assets/screenshot/README_Android.png",
    "assets/screenshot/sponsor.jpg",
    "assets/screenshot/star.gif",
)
FORBIDDEN_SUFFIXES = (".exe", ".dll", ".lib")

CJK_FONT_CANDIDATES = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
)


# ---------- 可单元测试的纯逻辑辅助 ----------

def find_forbidden_dylib_refs(otool_l_output: str) -> list[str]:
    """从 `otool -L` 输出中筛出指向 Homebrew / /usr/local / /Users 的非法绝对动态库引用。"""
    hits: list[str] = []
    lines = otool_l_output.splitlines()
    for line in lines[1:]:
        stripped = line.strip()
        if not stripped or stripped.endswith(":"):
            continue
        dep = stripped.split(" (", 1)[0].strip()
        if dep.startswith(FORBIDDEN_DYLIB_PREFIXES):
            hits.append(dep)
    return hits


def build_isolated_env(temp_home: Path) -> dict[str, str]:
    """构造脱离源码仓库与 Python 虚拟环境的最小 Finder 风格环境变量。"""
    tmp_dir = temp_home / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env = {
        "HOME": str(temp_home),
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "LANG": "en_US.UTF-8",
        "LC_ALL": "en_US.UTF-8",
        "TMPDIR": str(tmp_dir),
        # 隔离环境会剥离宿主 CI/GITHUB_ACTIONS 变量，必须显式关闭遥测避免验收污染生产统计。
        "M7A_DISABLE_TELEMETRY": "1",
    }
    for key in ("USER", "LOGNAME", "SHELL", "DISPLAY"):
        val = os.environ.get(key)
        if val:
            env[key] = val
    return env


def has_aqua_gui_session() -> bool:
    """检测当前进程是否位于可启动 GUI 的 macOS Aqua 图形会话中。"""
    if sys.platform != "darwin":
        return False
    proc = subprocess.run(
        ["/bin/launchctl", "managername"],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "Aqua"


def _run_checked(
    cmd: Sequence[str],
    *,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
    timeout: float = 120.0,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        list(cmd),
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"命令执行失败（退出码 {proc.returncode}）：{' '.join(cmd)}\n"
            f"stdout:\n{proc.stdout.strip()}\nstderr:\n{proc.stderr.strip()}"
        )
    return proc


def _chmod_tree_writable(root: Path) -> None:
    """恢复目录树的用户写权限，便于后续清理或覆盖。"""
    if not root.exists():
        return
    try:
        os.chmod(root, root.stat().st_mode | 0o700)
    except OSError:
        pass
    for dirpath, dirnames, filenames in os.walk(root):
        base = Path(dirpath)
        for name in dirnames:
            p = base / name
            if not p.is_symlink():
                try:
                    os.chmod(p, p.stat().st_mode | 0o700)
                except OSError:
                    pass
        for name in filenames:
            p = base / name
            if not p.is_symlink():
                try:
                    os.chmod(p, p.stat().st_mode | 0o200)
                except OSError:
                    pass


def _chmod_tree_readonly(root: Path) -> None:
    """将目录树全部递归设为只读（模拟只读 /Applications 或受限卷）。"""
    # 自底向上移除写权限，确保先修改子项再锁父目录。
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        base = Path(dirpath)
        for name in filenames:
            p = base / name
            if not p.is_symlink():
                os.chmod(p, p.stat().st_mode & ~0o222)
        for name in dirnames:
            p = base / name
            if not p.is_symlink():
                os.chmod(p, p.stat().st_mode & ~0o222)
    os.chmod(root, root.stat().st_mode & ~0o222)


# ---------- 1. DMG 挂载与复制 ----------

def verify_dmg_layout(mount_point: Path) -> None:
    """校验 DMG 打开后的窗口：背景图含 1 倍和 2 倍两张、有磁盘图标，.DS_Store 里的窗口大小和图标位置与打包设置一致。"""
    from PIL import Image

    background = mount_point / ".background.tiff"
    if not background.is_file():
        raise RuntimeError(f"DMG 内缺少窗口背景图：{background}")
    width, height = DMG_BACKGROUND_SIZE
    with Image.open(background) as image:
        sizes = set()
        for index in range(getattr(image, "n_frames", 1)):
            image.seek(index)
            sizes.add(image.size)
    if sizes != {(width, height), (width * 2, height * 2)}:
        raise RuntimeError(f"DMG 背景图应包含 {width}×{height} 和它的 2 倍图，实际为 {sorted(sizes)}")

    volume_icon = mount_point / ".VolumeIcon.icns"
    if not volume_icon.is_file():
        raise RuntimeError(f"DMG 内缺少磁盘图标：{volume_icon}")

    try:
        from ds_store import DSStore
    except ImportError as exc:
        raise RuntimeError("缺少 ds_store（随 dmgbuild 安装），请先执行 uv sync --group build") from exc

    with DSStore.open(str(mount_point / ".DS_Store"), "r") as store:
        try:
            window = store["."]["bwsp"]
            icon_view = store["."]["icvp"]
            positions = {name: tuple(store[name]["Iloc"]) for name in DMG_ICON_LOCATIONS}
        except KeyError as exc:
            raise RuntimeError(f"DMG 的 .DS_Store 缺少窗口或图标位置记录：{exc}") from exc

    (x, y), (window_width, window_height) = DMG_WINDOW_RECT
    expected_bounds = f"{{{{{x}, {y}}}, {{{window_width}, {window_height}}}}}"
    if window.get("WindowBounds") != expected_bounds:
        raise RuntimeError(f"DMG 窗口大小应为 {expected_bounds}，实际为 {window.get('WindowBounds')}")
    shown = [key for key in ("ShowToolbar", "ShowSidebar", "ShowPathbar", "ShowStatusBar", "ShowTabView") if window.get(key)]
    if shown:
        raise RuntimeError(f"DMG 窗口不应显示 {shown}")
    view = {key: icon_view.get(key) for key in ("backgroundType", "iconSize", "textSize")}
    if view != {"backgroundType": 2, "iconSize": DMG_ICON_SIZE, "textSize": DMG_TEXT_SIZE}:
        raise RuntimeError(f"DMG 图标视图设置不符：{view}")
    expected_positions = {name: tuple(point) for name, point in DMG_ICON_LOCATIONS.items()}
    if positions != expected_positions:
        raise RuntimeError(f"DMG 图标位置应为 {expected_positions}，实际为 {positions}")


def mount_dmg_and_copy(dmg_path: Path, install_parent: Path) -> Path:
    """以只读不浏览方式挂载 DMG，校验 /Applications 替身、背景图与窗口布局，并将 .app 复制到目标目录。"""
    if not dmg_path.is_file():
        raise FileNotFoundError(f"找不到待验收的 DMG：{dmg_path}")

    attach_proc = subprocess.run(
        ["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-plist", str(dmg_path)],
        capture_output=True,
        check=True,
    )
    plist_data = plistlib.loads(attach_proc.stdout)
    mount_points = [
        Path(entity["mount-point"])
        for entity in plist_data.get("system-entities", [])
        if entity.get("mount-point")
    ]
    if not mount_points:
        raise RuntimeError(f"挂载 DMG 后未找到 mount-point：{dmg_path}")
    mount_point = mount_points[0]

    try:
        src_app = mount_point / APP_BUNDLE_NAME
        if not src_app.is_dir():
            raise RuntimeError(f"DMG 内缺少 {APP_BUNDLE_NAME}：{mount_point}")

        apps_link = mount_point / "Applications"
        if not apps_link.is_symlink() or os.readlink(apps_link) != "/Applications":
            raise RuntimeError(f"DMG 内缺少指向 /Applications 的替身链接：{apps_link}")
        verify_dmg_layout(mount_point)

        install_parent.mkdir(parents=True, exist_ok=True)
        dst_app = install_parent / APP_BUNDLE_NAME
        if dst_app.exists():
            _chmod_tree_writable(dst_app)
            shutil.rmtree(dst_app)
        # 使用 ditto 保留扩展属性与符号链接，真实还原 Finder 拖拽与自动更新提取行为，
        # 确保 DMG 内若残留 com.apple.FinderInfo 等非法 detritus 能在静态 codesign 阶段立即暴露。
        _run_checked(["/usr/bin/ditto", str(src_app), str(dst_app)], timeout=180.0)
        return dst_app
    finally:
        detach = subprocess.run(
            ["/usr/bin/hdiutil", "detach", str(mount_point)],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
        )
        if detach.returncode != 0:
            subprocess.run(
                ["/usr/bin/hdiutil", "detach", "-force", str(mount_point)],
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
            )


# ---------- 2. 静态完整性检查 ----------

def verify_codesign(app_path: Path) -> None:
    """校验整个 .app 的深度严格代码签名。"""
    _run_checked(["/usr/bin/codesign", "--verify", "--deep", "--strict", "--verbose=2", str(app_path)])


def verify_static(
    app_path: Path,
    expected_raw_version: str,
    *,
    allow_missing_adb_jar: bool = False,
) -> dict[str, int]:
    """对 .app 执行完整静态检查。"""
    contents = app_path / "Contents"
    macos_dir = contents / "MacOS"
    frameworks_dir = contents / "Frameworks"
    resources_dir = contents / "Resources"

    # 2.1 三入口与 Contents/MacOS 洁净性（GUI + CLI + macOS 内置 WebKit 宿主）
    gui_exe = macos_dir / APP_NAME
    cli_exe = macos_dir / CLI_EXECUTABLE_NAME
    webkit_host_exe = macos_dir / WEBKIT_HOST_EXECUTABLE_NAME
    for exe in (gui_exe, cli_exe, webkit_host_exe):
        if not exe.is_file() or not os.access(exe, os.X_OK):
            raise RuntimeError(f"缺少可执行入口：{exe}")
        archs = _run_checked(["/usr/bin/lipo", "-archs", str(exe)]).stdout.strip().split()
        if archs != ["arm64"]:
            raise RuntimeError(f"入口二进制必须为纯 arm64，实际 {exe.name}: {archs}")

    extra_macos_entries = [
        p.name
        for p in macos_dir.iterdir()
        if p.name not in {APP_NAME, CLI_EXECUTABLE_NAME, WEBKIT_HOST_EXECUTABLE_NAME}
    ]
    if extra_macos_entries:
        raise RuntimeError(f"Contents/MacOS 包含预期之外的文件：{extra_macos_entries}")

    # 2.2 Info.plist 元信息核对
    plist_path = contents / "Info.plist"
    if not plist_path.is_file():
        raise RuntimeError(f"缺少 Info.plist：{plist_path}")
    with plist_path.open("rb") as fh:
        info = plistlib.load(fh)

    expected_short, expected_bundle = parse_bundle_versions(expected_raw_version)
    if not re.fullmatch(r"\d+(?:\.\d+){0,2}", expected_bundle):
        raise RuntimeError(f"CFBundleVersion 不符合 Apple 1~3 段纯数字格式：{expected_bundle!r}")
    expected_fields = {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleDevelopmentRegion": BUNDLE_DEVELOPMENT_REGION,
        "CFBundleIdentifier": BUNDLE_IDENTIFIER,
        "CFBundleExecutable": APP_NAME,
        "CFBundleIconFile": ICON_FILENAME,
        "CFBundleShortVersionString": expected_short,
        "CFBundleVersion": expected_bundle,
        "LSHasLocalizedDisplayName": True,
        "LSMinimumSystemVersion": MIN_MACOS_VERSION,
        "NSHighResolutionCapable": True,
    }
    for key, expected_val in expected_fields.items():
        actual_val = info.get(key)
        if actual_val != expected_val:
            raise RuntimeError(f"Info.plist 字段 {key} 不匹配：期望 {expected_val!r}，实际 {actual_val!r}")
    if info.get("LSBackgroundOnly"):
        raise RuntimeError("Info.plist 不应设置 LSBackgroundOnly=True（会导致 GUI 无法在 Dock 显示）")

    # 2.2.1 应用名本地化资源校验（仅简/繁中文显示中文名，其余语言统一英文）
    actual_lproj = sorted(p.name for p in resources_dir.glob("*.lproj"))
    expected_lproj = sorted(f"{lang}.lproj" for lang, _ in BUNDLE_LOCALIZED_DISPLAY_NAMES)
    if actual_lproj != expected_lproj:
        raise RuntimeError(f"Contents/Resources/*.lproj 不匹配：期望 {expected_lproj}，实际 {actual_lproj}")
    for lang, expected_display_name in BUNDLE_LOCALIZED_DISPLAY_NAMES:
        strings_path = resources_dir / f"{lang}.lproj" / "InfoPlist.strings"
        if not strings_path.is_file():
            raise RuntimeError(f"缺少应用名本地化文件：{strings_path.relative_to(app_path)}")
        parsed = json.loads(_run_checked(["/usr/bin/plutil", "-convert", "json", "-o", "-", str(strings_path)]).stdout)
        for key in ("CFBundleDisplayName", "CFBundleName"):
            if parsed.get(key) != expected_display_name:
                raise RuntimeError(
                    f"{strings_path.relative_to(app_path)} 字段 {key} 不匹配："
                    f"期望 {expected_display_name!r}，实际 {parsed.get(key)!r}"
                )

    # 2.3 图标文件校验（确认主图标与长夜月彩蛋图标的 .icns 均合法且符合 macOS 824/1024 安全边距）
    from PIL import Image

    for icon_filename, label in (
        (ICON_FILENAME, "应用主图标"),
        (EVERNIGHT_ICON_FILENAME, "长夜月彩蛋图标"),
    ):
        icns_path = resources_dir / icon_filename
        if not icns_path.is_file():
            raise RuntimeError(f"缺少{label}：{icns_path}")
        with icns_path.open("rb") as fh:
            if fh.read(4) != b"icns":
                raise RuntimeError(f"无效的 .icns 文件（{label}）：{icns_path}")
        with tempfile.TemporaryDirectory(prefix="m7a-icns-check-") as icns_tmp:
            extracted_png = Path(icns_tmp) / "icon.png"
            _run_checked(["/usr/bin/sips", "-s", "format", "png", str(icns_path), "--out", str(extracted_png)])
            with Image.open(extracted_png) as icon_img:
                rgba = icon_img.convert("RGBA")
                w, h = rgba.size
                if w < 512 or w != h:
                    raise RuntimeError(f"{label}分辨率异常：{w}x{h}（期望 >=512 的正方形）")
                alpha = rgba.getchannel("A")
                if alpha.getpixel((0, 0)) != 0:
                    raise RuntimeError(f"{label}四角应为透明（缺少 macOS 安全边距）")
                body_bbox = alpha.point(lambda v: 255 if v >= 200 else 0).getbbox()
                if body_bbox is None:
                    raise RuntimeError(f"{label}内容为空")
                body_ratio = max(body_bbox[2] - body_bbox[0], body_bbox[3] - body_bbox[1]) / float(w)
                if not (0.76 <= body_ratio <= 0.85):
                    raise RuntimeError(
                        f"{label}主体占画布比例 {body_ratio:.3f} 不符合 macOS 824/1024 规范（期望 0.76~0.85）"
                    )

    # 2.4 必需资源与关键原生组件校验
    required_resources = [
        resources_dir / "README.md",
        resources_dir / "AGENTS.md",
        resources_dir / "assets" / "config" / "version.txt",
        resources_dir / "assets" / "config" / "config.example.yaml",
        resources_dir / "assets" / "logo" / "March7th.ico",
        resources_dir / "assets" / "logo" / "evernight" / "icon.ico",
        resources_dir / "assets" / "screenshot" / "March7th.png",
        resources_dir / WEBKIT_BRIDGE_REL,
        resources_dir / "assets" / "agent" / "skills" / "march7th-assistant" / "SKILL.md",
    ]
    for lang in REQUIRED_LOCALES:
        required_resources.append(resources_dir / "assets" / "locales" / lang / "LC_MESSAGES" / "march7th.mo")
    if not allow_missing_adb_jar:
        required_resources.append(resources_dir / "assets" / "binary" / "m7a-device-service.jar")

    for req in required_resources:
        if not req.is_file():
            raise RuntimeError(f"缺少必需随包资源：{req.relative_to(app_path)}")

    for forbidden_rel in FORBIDDEN_ASSET_REL_PATHS:
        p = resources_dir / forbidden_rel
        if p.exists():
            raise RuntimeError(f"检测到应被裁剪的资源文件：{p.relative_to(app_path)}")
    if (resources_dir / "assets" / "docsify").exists():
        raise RuntimeError("检测到应被裁剪的目录：Contents/Resources/assets/docsify")

    # RapidOCR MOBILE 模型
    rapidocr_models = resources_dir / "rapidocr" / "models"
    if not rapidocr_models.is_dir():
        rapidocr_models = frameworks_dir / "rapidocr" / "models"
    for model_name in ("ch_PP-OCRv4_det_mobile.onnx", "ch_PP-OCRv4_rec_mobile.onnx", "ppocr_keys_v1.txt"):
        if not (rapidocr_models / model_name).is_file():
            raise RuntimeError(f"缺少 RapidOCR MOBILE 模型/字典：{model_name}")

    # OpenCC 词库
    opencc_share = resources_dir / "opencc" / "clib" / "share" / "opencc"
    if not opencc_share.is_dir():
        opencc_share = frameworks_dir / "opencc" / "clib" / "share" / "opencc"
    for dict_file in ("t2s.json", "s2twp.json", "TSCharacters.ocd2", "STCharacters.ocd2"):
        if not (opencc_share / dict_file).is_file():
            raise RuntimeError(f"缺少 OpenCC 词库文件：{dict_file}")

    # OpenVINO arm64 核心库
    openvino_libs = frameworks_dir / "openvino" / "libs"
    if not (openvino_libs / "libopenvino_arm_cpu_plugin.so").is_file():
        raise RuntimeError("缺少 OpenVINO arm64 CPU 插件：libopenvino_arm_cpu_plugin.so")
    if not list(openvino_libs.glob("libopenvino_onnx_frontend*.dylib")):
        raise RuntimeError("缺少 OpenVINO ONNX 前端：libopenvino_onnx_frontend*.dylib")
    if not list(openvino_libs.glob("libtbb*.dylib")):
        raise RuntimeError("缺少 OpenVINO TBB 库：libtbb*.dylib")

    # Selenium macOS manager
    selenium_manager = frameworks_dir / SELENIUM_MACOS_MANAGER_REL
    if not selenium_manager.is_file() or not os.access(selenium_manager, os.X_OK):
        raise RuntimeError(f"缺少可执行 selenium-manager：{selenium_manager}")
    sm_archs = _run_checked(["/usr/bin/lipo", "-archs", str(selenium_manager)]).stdout.strip().split()
    if sm_archs != ["arm64"]:
        raise RuntimeError(f"selenium-manager 应已瘦身为纯 arm64，实际：{sm_archs}")

    # 2.5 遍历全包：禁止垃圾文件、禁止重型冗余 Qt 库、校验所有 Mach-O 依赖与 minos
    macho_count = 0
    bad_dylib_refs: list[str] = []
    bad_minos: list[str] = []
    bad_arch: list[str] = []

    for root, dirs, files in os.walk(app_path):
        root_path = Path(root)
        for dname in dirs:
            drel = (root_path / dname).relative_to(app_path).as_posix().lower()
            if any(marker in drel for marker in FORBIDDEN_QT_BINARY_MARKERS):
                raise RuntimeError(f"包内包含应排除的重型 Qt 目录：{drel}")

        for fname in files:
            fpath = root_path / fname
            rel = fpath.relative_to(app_path).as_posix()
            low = rel.lower()

            if fname == ".DS_Store":
                raise RuntimeError(f"包内残留 .DS_Store：{rel}")
            if fname.lower().endswith(FORBIDDEN_SUFFIXES):
                raise RuntimeError(f"包内残留 Windows/无效文件：{rel}")
            if "rapidocr/" in low and fname.lower().endswith("_infer.onnx"):
                raise RuntimeError(f"包内残留 RapidOCR _infer 模型：{rel}")
            if any(marker in low for marker in FORBIDDEN_QT_BINARY_MARKERS):
                raise RuntimeError(f"包内包含应排除的重型 Qt 文件：{rel}")

            if not is_macho_file(fpath):
                continue

            macho_count += 1
            archs = _run_checked(["/usr/bin/lipo", "-archs", str(fpath)]).stdout.strip().split()
            if "arm64" not in archs:
                bad_arch.append(f"{rel}: {archs}")

            otool_l = _run_checked(["/usr/bin/otool", "-L", str(fpath)]).stdout
            forbidden_refs = find_forbidden_dylib_refs(otool_l)
            if forbidden_refs:
                bad_dylib_refs.append(f"{rel} -> {', '.join(forbidden_refs)}")

            minos = query_macho_minos(fpath)
            if minos is not None and not compare_versions_le(minos, MAX_ALLOWED_MINOS):
                bad_minos.append(f"{rel}: minos={'.'.join(str(x) for x in minos)} > {MIN_MACOS_VERSION}")

    if bad_arch:
        raise RuntimeError("以下 Mach-O 不包含 arm64 架构：\n  - " + "\n  - ".join(bad_arch[:20]))
    if bad_dylib_refs:
        raise RuntimeError("以下 Mach-O 存在非可移植绝对路径动态库依赖：\n  - " + "\n  - ".join(bad_dylib_refs[:20]))
    if bad_minos:
        raise RuntimeError(f"以下 Mach-O minos 超过 {MIN_MACOS_VERSION}：\n  - " + "\n  - ".join(bad_minos[:20]))

    # 2.6 代码签名严格校验
    verify_codesign(app_path)
    return {"macho_count": macho_count}


# ---------- 3. 动态 CLI 验收 ----------

def verify_dynamic_cli(app_path: Path, expected_raw_version: str, temp_home: Path) -> None:
    """在脱离源码与 Python 环境的最小环境中验收 m7a CLI。"""
    env = build_isolated_env(temp_home)
    m7a = app_path / "Contents" / "MacOS" / CLI_EXECUTABLE_NAME
    gui = app_path / "Contents" / "MacOS" / APP_NAME
    expected_data_dir = (temp_home / "Library" / "Application Support" / "March7thAssistant" / "userdata").resolve()

    # 3.1 --version
    ver_proc = _run_checked([str(m7a), "--version"], cwd="/", env=env)
    actual_ver = ver_proc.stdout.strip()
    if actual_ver != expected_raw_version:
        raise RuntimeError(f"m7a --version 输出不匹配：期望 {expected_raw_version!r}，实际 {actual_ver!r}")

    # 3.2 --status
    status_proc = _run_checked([str(m7a), "--status"], cwd="/", env=env)
    status = json.loads(status_proc.stdout)
    if status.get("frozen") is not True:
        raise RuntimeError(f"m7a --status frozen 应为 True，实际：{status.get('frozen')!r}")
    if status.get("platform") != "darwin":
        raise RuntimeError(f"m7a --status platform 应为 'darwin'，实际：{status.get('platform')!r}")
    actual_data_dir = Path(status["data_dir"]).resolve()
    if actual_data_dir != expected_data_dir:
        raise RuntimeError(f"data_dir 不在隔离 HOME 下：期望 {expected_data_dir}，实际 {actual_data_dir}")
    if status.get("config_writable") is not True:
        raise RuntimeError(f"config_writable 应为 True，实际：{status.get('config_writable')!r}")

    entrypoints = status.get("entrypoints") or {}
    gui_entry = entrypoints.get("gui")
    cli_entry = entrypoints.get("cli") or entrypoints.get("agent_cli")
    if not gui_entry or Path(gui_entry).resolve() != gui.resolve():
        raise RuntimeError(f"entrypoints.gui 未指向包内 GUI 入口：{entrypoints}")
    if not cli_entry or Path(cli_entry).resolve() != m7a.resolve():
        raise RuntimeError(f"entrypoints.cli 未指向包内 m7a 入口：{entrypoints}")

    # 3.3 --list --json
    list_proc = _run_checked([str(m7a), "--list", "--json"], cwd="/", env=env)
    tasks = json.loads(list_proc.stdout)
    if not isinstance(tasks, list) or not tasks:
        raise RuntimeError(f"m7a --list --json 返回异常：{tasks!r}")
    task_ids = {item["id"] for item in tasks if isinstance(item, dict) and "id" in item}
    if "main" not in task_ids or "daily" not in task_ids:
        raise RuntimeError(f"m7a --list --json 缺少核心任务：{sorted(task_ids)}")
    if "app_update" not in task_ids:
        raise RuntimeError(f"macOS 打包版 m7a --list --json 应包含 app_update：{sorted(task_ids)}")

    # 3.4 macOS 内置 WebKit 云游戏宿主离线自检
    webkit_host = app_path / "Contents" / "MacOS" / WEBKIT_HOST_EXECUTABLE_NAME
    host_ver = _run_checked([str(webkit_host), "--version"], cwd="/", env=env).stdout.strip()
    if not host_ver.startswith(WEBKIT_HOST_EXECUTABLE_NAME):
        raise RuntimeError(f"{WEBKIT_HOST_EXECUTABLE_NAME} --version 输出异常：{host_ver!r}")
    self_check = json.loads(_run_checked([str(webkit_host), "--self-check"], cwd="/", env=env).stdout)
    if self_check.get("ok") is not True or self_check.get("arch") != "arm64" or self_check.get("webkitAvailable") is not True:
        raise RuntimeError(f"{WEBKIT_HOST_EXECUTABLE_NAME} --self-check 输出异常：{self_check!r}")


# ---------- 4. 只读 .app 与离线 RapidOCR（OpenVINO + ONNX Runtime）验收 ----------

def _render_chinese_test_image(output_png: Path) -> Path:
    """生成含清晰中文字符的测试图片用于离线 OCR 验收。"""
    from PIL import Image, ImageDraw, ImageFont

    font = None
    for font_path in CJK_FONT_CANDIDATES:
        if Path(font_path).is_file():
            try:
                font = ImageFont.truetype(font_path, 48)
                break
            except OSError:
                continue
    if font is None:
        raise RuntimeError("未找到可用的 macOS 中文字体，无法生成中文 OCR 测试图")

    img = Image.new("RGB", (680, 220), "white")
    draw = ImageDraw.Draw(img)
    draw.text((40, 75), "三月七小助手 星穹铁道", fill="black", font=font)
    img.save(output_png, format="PNG")
    return output_png


def validate_ocr_self_check_payload(payload: dict) -> dict[str, dict]:
    """校验冻结版 m7a --self-check-ocr 输出：OpenCC 正常，且默认 OpenVINO 与回退 ONNX 均真实命中。"""
    if not isinstance(payload, dict):
        raise RuntimeError(f"冻结版 OCR 自检输出格式异常：{payload!r}")
    if payload.get("opencc") != "崩坏：星穹铁道":
        raise RuntimeError(f"冻结版 OpenCC 自检输出异常：{payload!r}")

    engines = payload.get("engines") or []
    by_label = {entry.get("label"): entry for entry in engines if isinstance(entry, dict)}
    expected_specs = (
        ("default", "openvino_cpu", True),
        ("onnx_cpu", "onnx_cpu", False),
    )
    for required_label, expected_mode, expected_using_ov in expected_specs:
        entry = by_label.get(required_label)
        if not entry:
            raise RuntimeError(f"冻结版 OCR 自检缺少 {required_label} 引擎结果：{payload!r}")
        texts = str(entry.get("text") or "")
        mode = entry.get("resolved_mode")
        using_ov = entry.get("using_openvino")
        if not isinstance(using_ov, bool):
            raise RuntimeError(f"冻结版 OCR[{required_label}] using_openvino 字段类型异常：{entry!r}")
        if (mode == "openvino_cpu") != using_ov:
            raise RuntimeError(
                f"冻结版 OCR[{required_label}] 状态不一致（疑似 OpenVINO 初始化失败后自动回退 ONNX）："
                f"resolved_mode={mode!r}, using_openvino={using_ov!r}, entry={entry!r}"
            )
        if mode != expected_mode or using_ov is not expected_using_ov:
            raise RuntimeError(
                f"冻结版 OCR[{required_label}] 实际引擎与预期不符："
                f"期望 ({expected_mode!r}, using_openvino={expected_using_ov!r})，"
                f"实际 ({mode!r}, using_openvino={using_ov!r})，entry={entry!r}"
            )
        if not any(token in texts for token in ("三月", "助手", "星穹", "铁道")):
            raise RuntimeError(f"冻结版 OCR[{required_label}] 未识别出预期中文文本：{entry!r}")
    return by_label


def _verify_bundled_ocr_and_native_libs(app_path: Path, temp_home: Path) -> None:
    """在完全断网（代理指向无效回环）与只读 .app 条件下，由冻结版 m7a 自身执行 OCR 与 OpenCC 自检。"""
    test_img = _render_chinese_test_image(temp_home / "ocr_test_zh.png")
    m7a = app_path / "Contents" / "MacOS" / CLI_EXECUTABLE_NAME

    offline_env = build_isolated_env(temp_home)
    offline_env["HTTP_PROXY"] = "http://127.0.0.1:1"
    offline_env["HTTPS_PROXY"] = "http://127.0.0.1:1"
    offline_env["ALL_PROXY"] = "http://127.0.0.1:1"
    offline_env["NO_PROXY"] = ""
    offline_env["PYTHONIOENCODING"] = "utf-8"

    proc = _run_checked(
        [str(m7a), "--self-check-ocr", str(test_img)],
        cwd="/",
        env=offline_env,
        timeout=120.0,
    )
    json_lines = [line.strip() for line in proc.stdout.splitlines() if line.strip().startswith("{")]
    if not json_lines:
        raise RuntimeError(f"冻结版 m7a --self-check-ocr 未输出 JSON 结果：\n{proc.stdout}\n{proc.stderr}")
    payload = json.loads(json_lines[-1])
    print(f"      FrozenCheck[opencc] => {payload.get('opencc')!r}")
    for entry in payload.get("engines") or []:
        if isinstance(entry, dict):
            print(
                f"      FrozenOCR[{entry.get('label')}/{entry.get('resolved_mode')}"
                f"/openvino={entry.get('using_openvino')}] => {entry.get('text') or ''}"
            )
    validate_ocr_self_check_payload(payload)


def verify_readonly_and_ocr(
    app_path: Path,
    temp_home: Path,
    *,
    skip_ocr: bool = False,
) -> None:
    """将 .app 设为只读后验证用户数据读写、日志写入、OpenCC/翻译、离线 OCR 与签名完好。"""
    env = build_isolated_env(temp_home)
    m7a = app_path / "Contents" / "MacOS" / CLI_EXECUTABLE_NAME
    data_dir = temp_home / "Library" / "Application Support" / "March7thAssistant" / "userdata"
    data_dir.mkdir(parents=True, exist_ok=True)
    config_file = data_dir / "config.yaml"

    _chmod_tree_readonly(app_path)
    try:
        # 4.1 写入隔离用户配置（跳过首次弹窗确认并切换 zh_TW 触发包内翻译与 OpenCC）
        config_file.write_text(
            "auto_update: true\nui_language: zh_TW\n",
            encoding="utf-8",
        )

        status = json.loads(_run_checked([str(m7a), "--status"], cwd="/", env=env).stdout)
        if status.get("config_writable") is not True:
            raise RuntimeError("只读 .app 模式下 userdata 仍应保持可写")

        zh_tw_tasks = json.loads(_run_checked([str(m7a), "--list", "--json"], cwd="/", env=env).stdout)
        if not zh_tw_tasks:
            raise RuntimeError("只读 .app 下 zh_TW --list --json 返回为空")

        # 4.2 触发一次真实 CLI 任务（notify）：验证读取只读包内 assets/screenshot/March7th.png 并写入 userdata/logs/
        _run_checked([str(m7a), "notify", "--non-interactive"], cwd="/", env=env, timeout=60.0)
        _assert_telemetry_not_initialized(config_file)
        logs_dir = data_dir / "logs"
        log_files = list(logs_dir.rglob("*.log")) if logs_dir.is_dir() else []
        if not log_files:
            raise RuntimeError(f"运行 m7a notify 后未在 {logs_dir} 生成日志文件")

        # 4.3 离线 RapidOCR（OpenVINO + ONNX Runtime）与原生库加载验证
        if not skip_ocr:
            _verify_bundled_ocr_and_native_libs(app_path, temp_home)

        # 4.4 只读运行后再次确认包签名未受任何破坏
        verify_codesign(app_path)
    finally:
        _chmod_tree_writable(app_path)


# ---------- 5. 覆盖升级与离线自动更新模拟 ----------

def _verify_offline_in_app_auto_update(
    dmg_path: Path,
    app_path: Path,
    data_dir: Path,
    expected_version: str,
) -> None:
    """使用本地回环 HTTP 服务托管真实 DMG，离线验收 MacOSUpdateEngine 下载、校验、挂载、签名检查与原子换包全流程。"""
    import functools
    import hashlib
    import http.server
    import threading
    from module.update import downloader as updater_downloader
    from module.update.macos_updater import MacOSUpdateEngine, launch_macos_finalize_helper

    # 1. 计算真实 DMG 的 SHA-256
    digest = hashlib.sha256()
    with dmg_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    dmg_sha256 = digest.hexdigest()

    # 2. 将当前已安装副本的 version.txt 降为旧版本，模拟从旧版原地自动升级
    ver_file = app_path / "Contents" / "Resources" / "assets" / "config" / "version.txt"
    ver_file.write_text("v2025.1.1\n", encoding="utf-8")

    # 3. 通过本地回环 HTTP 托管真实 DMG（绕过本机系统代理）
    class _QuietHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format, *args):
            return

    handler = functools.partial(_QuietHandler, directory=str(dmg_path.parent))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    orig_get_proxies = updater_downloader.get_update_download_requests_proxies
    orig_get_proxy_desc = updater_downloader.get_update_requests_proxy_description
    updater_downloader.get_update_download_requests_proxies = lambda: None
    updater_downloader.get_update_requests_proxy_description = lambda: None
    try:
        cache_root = data_dir / "cache" / "macos_update"
        engine = MacOSUpdateEngine(
            expected_version=expected_version,
            target_app_path=app_path,
            cache_root=cache_root,
            interactive=False,
            verify_codesign=True,
        )
        engine.set_package(
            f"http://127.0.0.1:{port}/{dmg_path.name}",
            dmg_path.name,
            dmg_sha256,
            expected_version=expected_version,
        )
        if not engine.prepare_update() or not engine.extract_folder_path:
            raise RuntimeError("离线自动更新 prepare_update() 未生成暂存应用包")

        staged_app = Path(engine.extract_folder_path)
        session_dir = staged_app.parent.parent
        updater_log = data_dir / "logs" / "macos_updater.log"

        waiter = subprocess.Popen(["/bin/sleep", "0.3"])
        helper = launch_macos_finalize_helper(
            staged_app,
            target_app_path=app_path,
            wait_pid=waiter.pid,
            start_minimized_to_tray=False,
            interactive=False,
            relaunch_app=False,
            custom_data_dir="",
            log_file_path=updater_log,
        )
        waiter.wait(timeout=5.0)
        rc = helper.wait(timeout=30.0)
        log_text = updater_log.read_text(encoding="utf-8", errors="replace") if updater_log.is_file() else ""
        if rc != 0 or "bundle replacement succeeded" not in log_text:
            raise RuntimeError(f"macOS 自动更新原子换包失败（rc={rc}）：\n{log_text}")
        if session_dir.exists():
            raise RuntimeError(f"自动更新完成后暂存目录未清理：{session_dir}")
    finally:
        updater_downloader.get_update_download_requests_proxies = orig_get_proxies
        updater_downloader.get_update_requests_proxy_description = orig_get_proxy_desc
        server.shutdown()
        server.server_close()

    actual_ver = ver_file.read_text(encoding="utf-8").strip()
    if actual_ver != expected_version:
        raise RuntimeError(f"自动更新后 version.txt 异常：期望 {expected_version!r}，实际 {actual_ver!r}")
    verify_codesign(app_path)


def verify_overwrite_upgrade(
    dmg_path: Path,
    install_parent: Path,
    temp_home: Path,
    expected_version: str,
) -> Path:
    """模拟手动 DMG 覆盖升级与内置自动更新，验证用户数据零丢失且新包签名完好。"""
    data_dir = temp_home / "Library" / "Application Support" / "March7thAssistant" / "userdata"
    config_file = data_dir / "config.yaml"
    sentinel = "verify_upgrade_sentinel: keep-macos-user-data"
    existing = config_file.read_text(encoding="utf-8") if config_file.is_file() else ""
    if sentinel not in existing:
        config_file.write_text(existing.rstrip() + "\n" + sentinel + "\n", encoding="utf-8")

    # 5.1 手动 DMG 覆盖拖入升级
    upgraded_app = mount_dmg_and_copy(dmg_path, install_parent)
    after_text = config_file.read_text(encoding="utf-8")
    if sentinel not in after_text:
        raise RuntimeError("模拟覆盖升级后用户配置被意外清空或覆盖")

    # 5.2 应用内自动更新全流程离线验收（HTTP 下载 -> SHA-256 -> DMG 挂载 -> ditto -> codesign -> 原子换包）
    _verify_offline_in_app_auto_update(dmg_path, upgraded_app, data_dir, expected_version)
    if sentinel not in config_file.read_text(encoding="utf-8"):
        raise RuntimeError("模拟自动更新后用户配置被意外清空或覆盖")

    env = build_isolated_env(temp_home)
    m7a = upgraded_app / "Contents" / "MacOS" / CLI_EXECUTABLE_NAME
    ver_out = _run_checked([str(m7a), "--version"], cwd="/", env=env).stdout.strip()
    if expected_version not in ver_out:
        raise RuntimeError(f"自动更新后 m7a --version 异常：期望包含 {expected_version!r}，实际 {ver_out!r}")
    status = json.loads(_run_checked([str(m7a), "--status"], cwd="/", env=env).stdout)
    if Path(status["data_dir"]).resolve() != data_dir.resolve():
        raise RuntimeError("模拟升级后 data_dir 指向发生变化")
    return upgraded_app


# ---------- 6. GUI 冒烟验证 ----------

_CRASH_MARKERS = ("Traceback", "Qt Fatal", "Fatal Python error", "未捕获", "Exception", "Segmentation fault")


def _assert_no_crash_entries(crash_log: Path) -> None:
    if not crash_log.is_file():
        return
    text = crash_log.read_text(encoding="utf-8", errors="replace")
    for marker in _CRASH_MARKERS:
        if marker in text:
            raise RuntimeError(f"GUI 冒烟期间检测到崩溃日志（命中 {marker!r}）：\n{text}")


def _assert_telemetry_not_initialized(config_file: Path) -> None:
    """确认验收运行未初始化遥测身份（防止 CI 或本机验收向生产统计上报脏数据）。"""
    if not config_file.is_file():
        return
    from ruamel.yaml import YAML

    data = YAML(typ="safe").load(config_file.read_text(encoding="utf-8"))
    if isinstance(data, dict) and (data.get("telemetry_id") or data.get("telemetry_secret")):
        raise RuntimeError(f"验收运行意外初始化了遥测身份（{config_file}），可能已向生产遥测上报")


def verify_gui_smoke(app_path: Path, temp_home: Path) -> None:
    """启动包内 GUI 入口，校验单实例 IPC、GUI→m7a 子进程通信与优雅退出。"""
    env = build_isolated_env(temp_home)
    gui = app_path / "Contents" / "MacOS" / APP_NAME
    tmp_dir = Path(env["TMPDIR"])
    data_dir = temp_home / "Library" / "Application Support" / "March7thAssistant" / "userdata"
    config_file = data_dir / "config.yaml"
    if config_file.is_file():
        text = config_file.read_text(encoding="utf-8")
        if "check_update:" not in text:
            config_file.write_text(text.rstrip() + "\ncheck_update: false\n", encoding="utf-8")
    crash_log = data_dir / "logs" / "crash.log"
    if crash_log.exists():
        crash_log.unlink()

    # 6.1 单实例 IPC 校验：等首个实例创建 QLocalServer socket 后再启动第二个实例
    import hashlib
    uid = os.getuid() if hasattr(os, "getuid") else 0
    candidate_sockets: list[Path] = []
    for raw_gui in {os.path.abspath(str(gui)), str(gui.resolve())}:
        path_hash = hashlib.sha1(raw_gui.encode("utf-8")).hexdigest()[:16]
        candidate_sockets.append(tmp_dir / f"m7a_{path_hash}")
        candidate_sockets.append(Path(f"/tmp/m7a_{uid}_{path_hash}"))
    candidate_sockets = list(dict.fromkeys(candidate_sockets))
    for sock_path in candidate_sockets:
        try:
            sock_path.unlink(missing_ok=True)
        except OSError:
            pass

    first = subprocess.Popen(
        [str(gui), "--start-minimized-to-tray"],
        cwd="/",
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        deadline = time.monotonic() + 25.0
        socket_ready = False
        while time.monotonic() < deadline:
            if first.poll() is not None:
                out, err = first.communicate(timeout=5)
                raise RuntimeError(
                    f"GUI 主进程提前退出（退出码 {first.returncode}）\nstdout:\n{out}\nstderr:\n{err}"
                )
            if any(sock_path.exists() for sock_path in candidate_sockets):
                socket_ready = True
                break
            time.sleep(0.25)

        if not socket_ready:
            raise RuntimeError(f"GUI 未能在 25 秒内创建单实例通信套接字（检查路径：{candidate_sockets}）")

        second = subprocess.run(
            [str(gui), "--start-minimized-to-tray"],
            cwd="/",
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=15.0,
        )
        if second.returncode != 0 or "已有程序实例在运行" not in second.stdout or first.poll() is not None:
            raise RuntimeError(
                f"GUI 单实例校验失败（rc={second.returncode}）：\nstdout:\n{second.stdout}\nstderr:\n{second.stderr}"
            )

        _assert_no_crash_entries(crash_log)

        first.send_signal(signal.SIGTERM)
        try:
            term_rc = first.wait(timeout=15.0)
        except subprocess.TimeoutExpired:
            first.kill()
            first.wait(timeout=5.0)
            raise RuntimeError("GUI 进程收到 SIGTERM 后未能在 15 秒内优雅退出")
        if term_rc not in (0, -signal.SIGTERM):
            out, err = first.communicate(timeout=5)
            raise RuntimeError(
                f"GUI 进程收到 SIGTERM 后退出码异常（rc={term_rc}）：\nstdout:\n{out}\nstderr:\n{err}"
            )
        _assert_no_crash_entries(crash_log)
    finally:
        if first.poll() is None:
            first.kill()
            first.wait(timeout=5.0)
        for sock_path in candidate_sockets:
            try:
                sock_path.unlink(missing_ok=True)
            except OSError:
                pass

    # 6.2 端到端 GUI -> m7a 任务子进程与自动退出校验（同时验证过滤 Finder -psn_* 参数）
    runs_dir = data_dir / "logs" / "runs"
    before_runs = set(runs_dir.glob("*.json")) if runs_dir.is_dir() else set()
    e2e = subprocess.run(
        [str(gui), "-psn_0_123456", "notify", "--exit", "--start-minimized-to-tray"],
        cwd="/",
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=60.0,
    )
    if e2e.returncode != 0:
        raise RuntimeError(
            f"GUI 拉起 m7a 子进程并自动退出失败（rc={e2e.returncode}）：\nstdout:\n{e2e.stdout}\nstderr:\n{e2e.stderr}"
        )
    after_runs = set(runs_dir.glob("*.json")) if runs_dir.is_dir() else set()
    new_runs = sorted(after_runs - before_runs)
    if not new_runs:
        raise RuntimeError("GUI 启动 notify 任务后未产生新的 m7a 子进程运行记录")
    record = json.loads(new_runs[-1].read_text(encoding="utf-8"))
    if record.get("invoker") != "gui" or record.get("exit_code") != 0:
        raise RuntimeError(f"GUI 子进程运行记录异常：{record}")
    _assert_telemetry_not_initialized(config_file)
    _assert_no_crash_entries(crash_log)


# ---------- 入口 ----------

def verify_bundle(args: argparse.Namespace) -> int:
    if sys.platform != "darwin":
        raise RuntimeError(f"verify_macos_bundle.py 仅支持在 macOS 上运行，当前平台：{sys.platform}")

    expected_version = (
        Path(args.version_file).read_text(encoding="utf-8").strip()
        if args.version_file
        else read_repo_version(REPO_ROOT)
    )

    dmg_path = Path(args.dmg).resolve() if args.dmg else None
    app_arg = Path(args.app).resolve() if args.app else None
    if dmg_path is None and app_arg is None:
        dmg_path = (DEFAULT_DIST_DIR / DMG_FILENAME).resolve()

    tmp_ctx = tempfile.TemporaryDirectory(prefix="m7a-macos-verify-", delete=not args.keep_temp)
    tmp_root = Path(tmp_ctx.name)
    try:
        install_parent = tmp_root / "三月七 测试安装"
        temp_home = tmp_root / "isolated_home"
        temp_home.mkdir(parents=True, exist_ok=True)

        if dmg_path is not None:
            print(f"[1/6] 挂载 DMG 并复制到含空格中文目录：{install_parent}")
            app_path = mount_dmg_and_copy(dmg_path, install_parent)
        else:
            assert app_arg is not None
            print(f"[1/6] 复制 .app 到含空格中文目录：{install_parent}")
            install_parent.mkdir(parents=True, exist_ok=True)
            app_path = install_parent / APP_BUNDLE_NAME
            shutil.copytree(app_arg, app_path, symlinks=True)

        print("[2/6] 执行静态检查（架构、动态库依赖、minos、资源裁剪、Info.plist、codesign）...")
        static_stats = verify_static(
            app_path,
            expected_version,
            allow_missing_adb_jar=args.allow_missing_adb_jar,
        )
        print(f"      静态检查通过（共扫描 {static_stats['macho_count']} 个 Mach-O 二进制）")

        print("[3/6] 执行隔离环境 CLI 动态验收（m7a --version / --status / --list --json）...")
        verify_dynamic_cli(app_path, expected_version, temp_home)
        print("      隔离环境 CLI 动态验收通过")

        print("[4/6] 执行只读 .app 验收（userdata 读写、日志、OpenCC、离线双引擎 RapidOCR、签名复核）...")
        verify_readonly_and_ocr(app_path, temp_home, skip_ocr=args.skip_ocr)
        print("      只读 .app 与离线 OCR 验收通过")

        if dmg_path is not None:
            print("[5/6] 执行覆盖升级与内置自动更新离线验收（校验换包、签名与用户数据零丢失）...")
            app_path = verify_overwrite_upgrade(dmg_path, install_parent, temp_home, expected_version)
            print("      覆盖升级与自动更新验收通过")
        else:
            print("[5/6] 未提供 DMG，跳过覆盖升级模拟。")

        run_gui = False
        if args.gui_smoke:
            run_gui = True
        elif not args.skip_gui_smoke:
            run_gui = has_aqua_gui_session()

        if run_gui:
            print("[6/6] 执行 GUI 冒烟验证（启动、单实例 IPC、优雅退出）...")
            verify_gui_smoke(app_path, temp_home)
            print("      GUI 冒烟验证通过")
        else:
            print("[6/6] 当前无 Aqua 图形会话或已指定 --skip-gui-smoke，跳过 GUI 冒烟验证。")

        print("[✓] macOS 打包产物验收全部通过！")
        return 0
    finally:
        _chmod_tree_writable(tmp_root)
        if args.keep_temp:
            print(f"[信息] 已按 --keep-temp 保留临时目录：{tmp_root}")
        else:
            tmp_ctx.cleanup()


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="macOS 打包产物离线自动化验收脚本")
    parser.add_argument("--dmg", default=None, help="待验收的 DMG 路径（默认 dist/macos/March7thAssistant_full_macos_arm64.dmg）")
    parser.add_argument("--app", default=None, help="直接验收指定 .app 包（与 --dmg 二选一）")
    parser.add_argument("--version-file", default=None, help="期望版本号文件路径（默认 assets/config/version.txt）")
    parser.add_argument("--allow-missing-adb-jar", action="store_true", help="允许缺少 m7a-device-service.jar（本地无 SDK 调试）")
    parser.add_argument("--skip-ocr", action="store_true", help="跳过离线 RapidOCR 推理验证")
    gui_group = parser.add_mutually_exclusive_group()
    gui_group.add_argument("--gui-smoke", action="store_true", help="强制执行 GUI 冒烟验证")
    gui_group.add_argument("--skip-gui-smoke", action="store_true", help="跳过 GUI 冒烟验证")
    parser.add_argument("--keep-temp", action="store_true", help="验收结束后保留临时目录便于排查")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return verify_bundle(args)
    except Exception as exc:
        print(f"[错误] macOS 产物验收失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
