"""Keep Qt and the Windows taskbar group on the same application artwork."""
import hashlib
from pathlib import Path
import subprocess
import sys

from PySide6.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QObject, QRectF, Qt, Slot
from PySide6.QtGui import QIcon, QImage, QPainter, QPlatformSurfaceEvent
from PySide6.QtWidgets import QApplication

from app.common.holiday import current_holiday_key
from app.common.theme_assets import application_icon_path
from module.logger import log
from utils.paths import is_macos_app_bundle, resource_dir


_ROOT = Path(__file__).resolve().parents[2]
_MACOS_DOCK_BODY_RATIO = 824 / 1024
_MACOS_DOCK_CANVAS_SIZE = 512
_macos_dock_icon_cache: dict[tuple[str, int], object] = {}
# Separate source checkouts/installations must not inherit a taskbar group from
# the shared Python runtime. Windows 11 caches a group's artwork at creation,
# so each icon below gets a stable visual identity within this installation.
_APP_ID = 'March7thAssistant.' + hashlib.sha256(str(_ROOT).casefold().encode()).hexdigest()[:16]


class _TaskbarProperties(QObject):
    """Release the shell-owned values before the native window is destroyed."""
    def __init__(self, window, store, keys):
        super().__init__(window)
        self.store = store
        self.keys = keys
        window.windowHandle().installEventFilter(self)
        QApplication.instance().aboutToQuit.connect(self.clear)

    @Slot()
    def clear(self):
        from pythoncom import VT_EMPTY
        from pywintypes import com_error
        from win32com.propsys import propsys
        if self.store is not None:
            try:
                for key in self.keys:
                    self.store.SetValue(key, propsys.PROPVARIANTType(None, VT_EMPTY))
            except com_error as error:
                log.debug(f'清理任务栏窗口属性失败：{error}')
            self.store = None

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.PlatformSurface and
                event.surfaceEventType() == QPlatformSurfaceEvent.SurfaceEventType.SurfaceAboutToBeDestroyed):
            self.clear()
        return False


def _render_padded_macos_dock_image(source_image: QImage, canvas_size: int = _MACOS_DOCK_CANVAS_SIZE) -> QImage:
    """将 Windows 满格图标按 macOS 824/1024 安全边距缩放居中，避免运行时 Dock 图标比系统应用大一圈。"""
    src = source_image.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = src.width(), src.height()
    if w <= 0 or h <= 0:
        return src

    # 提取不透明主体包围盒（alpha >= 128），仅对占满画布（> 85%）的图标追加安全留白。
    min_x, min_y, max_x, max_y = w, h, -1, -1
    for y in range(h):
        for x in range(w):
            if src.pixelColor(x, y).alpha() >= 128:
                if x < min_x:
                    min_x = x
                if y < min_y:
                    min_y = y
                if x > max_x:
                    max_x = x
                if y > max_y:
                    max_y = y

    if max_x < min_x or max_y < min_y:
        return src

    bw = max_x - min_x + 1
    bh = max_y - min_y + 1
    if max(bw, bh) / float(max(w, h)) <= 0.85:
        return src.scaled(
            canvas_size,
            canvas_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    cropped = src.copy(min_x, min_y, bw, bh)
    body_px = round(canvas_size * _MACOS_DOCK_BODY_RATIO)
    scaled = cropped.scaled(
        body_px,
        body_px,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    canvas = QImage(canvas_size, canvas_size, QImage.Format.Format_RGBA8888)
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    try:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        dx = (canvas_size - scaled.width()) / 2.0
        dy = (canvas_size - scaled.height()) / 2.0
        painter.drawImage(QRectF(dx, dy, scaled.width(), scaled.height()), scaled)
    finally:
        painter.end()
    return canvas


def _resolve_macos_icns_path(resolved: Path) -> Path | None:
    """查找对应主题的规范 macOS .icns 图标文件（支持打包态与源码运行态）。"""
    name = resolved.name.casefold()
    parent_name = resolved.parent.name.casefold()
    if name == 'march7th.ico':
        candidates = (
            (resource_dir() / 'March7th.icns',) if is_macos_app_bundle() else ()
        ) + (_ROOT / 'tools' / 'macos' / 'March7th.icns',)
    elif parent_name == 'evernight' and name == 'icon.ico':
        candidates = (
            (resource_dir() / 'Evernight.icns',) if is_macos_app_bundle() else ()
        ) + (_ROOT / 'tools' / 'macos' / 'Evernight.icns',)
    else:
        return None
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _build_macos_dock_nsimage(icon_path: str):
    """为 macOS Dock 构建符合 Apple HIG 安全边距比例的 NSImage。"""
    from AppKit import NSImage
    from Foundation import NSData

    resolved = Path(icon_path).resolve()
    icns_path = _resolve_macos_icns_path(resolved)
    cache_target = icns_path if icns_path is not None else resolved
    try:
        mtime_ns = cache_target.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    cache_key = (str(cache_target), mtime_ns)
    cached = _macos_dock_icon_cache.get(cache_key)
    if cached is not None:
        return cached

    # 优先直接加载按高清原画生成的规范 macOS .icns（三月七 / 长夜月均适用）。
    if icns_path is not None:
        ns_img = NSImage.alloc().initWithContentsOfFile_(str(icns_path))
        if ns_img is not None:
            _macos_dock_icon_cache[cache_key] = ns_img
            return ns_img

    icon = QIcon(str(resolved))
    pixmap = icon.pixmap(256, 256)
    if pixmap.isNull():
        return None
    padded = _render_padded_macos_dock_image(pixmap.toImage())
    byte_array = QByteArray()
    buf = QBuffer(byte_array)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    try:
        padded.save(buf, 'PNG')
    finally:
        buf.close()
    raw = bytes(byte_array)
    if not raw:
        return None
    ns_data = NSData.dataWithBytes_length_(raw, len(raw))
    ns_img = NSImage.alloc().initWithData_(ns_data)
    if ns_img is not None:
        _macos_dock_icon_cache[cache_key] = ns_img
    return ns_img


def _sync_macos_dock_icon(icon_path: str) -> None:
    """同步 macOS Dock 图标，避免 QApplication.setWindowIcon 用无留白 .ico 覆盖原生 .icns。"""
    try:
        from AppKit import NSApplication

        ns_app = NSApplication.sharedApplication()
        if ns_app is None:
            return
        is_default_icon = Path(icon_path).name.casefold() == 'march7th.ico'
        if is_macos_app_bundle() and is_default_icon:
            # 传 None 让 macOS 恢复 .app 包自带的原生 March7th.icns，打开前后尺寸与外观完全一致。
            ns_app.setApplicationIconImage_(None)
            return
        ns_img = _build_macos_dock_nsimage(icon_path)
        if ns_img is not None:
            ns_app.setApplicationIconImage_(ns_img)
    except Exception as error:
        log.debug(f'同步 macOS Dock 图标失败：{error}')


def in_app_icon_path(evernight=False):
    """节日头像使用完整原画，缺图或损坏时只回退到同一角色的头像。"""
    if holiday := current_holiday_key():
        for path in holiday.candidates('logo', 'evernight' if evernight else 'ordinary'):
            if not QIcon(path.as_posix()).pixmap(32, 32).isNull():
                return path.as_posix()
    return application_icon_path(evernight)


def runtime_icon_path(evernight=False):
    """仅 Windows 的运行窗口和托盘跟随应用内头像，保留其他平台的原生图标。"""
    return in_app_icon_path(evernight) if sys.platform == 'win32' else application_icon_path(evernight)


def set_application_icon(window, icon_path, display_name):
    set_window_icon(window, icon_path, display_name)
    icon = window.windowIcon()
    QApplication.setWindowIcon(icon)
    if hasattr(window, 'tray_icon'):
        window.tray_icon.setIcon(icon)
    if sys.platform == 'darwin':
        _sync_macos_dock_icon(icon_path)


def set_window_icon(window, icon_path, display_name):
    """Brand this top-level window and its taskbar button."""
    window.setWindowIcon(QIcon(icon_path))
    if sys.platform != 'win32':
        return
    from pywintypes import com_error
    from win32com.propsys import propsys, pscon

    try:
        store = propsys.SHGetPropertyStoreForWindow(int(window.winId()))
        icon_file = Path(icon_path).resolve()
        visual_id = _APP_ID + '.Icon' + hashlib.sha256(icon_file.read_bytes()).hexdigest()[:12]
        command = [sys.executable]
        if not getattr(sys, 'frozen', False):
            command.append(str(_ROOT / 'app.py'))
        properties = (
            (pscon.PKEY_AppUserModel_RelaunchCommand, subprocess.list2cmdline(command)),
            (pscon.PKEY_AppUserModel_RelaunchDisplayNameResource, display_name),
            (pscon.PKEY_AppUserModel_RelaunchIconResource, str(icon_file) + ',0'),
            # A different visual identity makes Explorer create a fresh button;
            # re-stamping the same ID leaves its cached tile unchanged on Win11.
            # Restoring an icon restores its ID; no random IDs accumulate.
            (pscon.PKEY_AppUserModel_ID, visual_id),
        )
        state = getattr(window, '_taskbar_properties', None)
        if state is None:
            window._taskbar_properties = _TaskbarProperties(window, store, [key for key, _ in properties])
        else:
            state.store = store
            window.windowHandle().installEventFilter(state)
        for key, value in properties:
            store.SetValue(key, propsys.PROPVARIANTType(value))
    except (com_error, OSError) as error:
        log.warning(f'同步 Windows 任务栏图标失败：{error}')
