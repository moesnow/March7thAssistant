# coding:utf-8
"""X11 运行环境辅助。"""
import os
import socket
import struct
import tempfile

_LOCAL_FAMILY = 256
_WILD_FAMILY = 65535
_MIT_MAGIC_COOKIE = b"MIT-MAGIC-COOKIE-1"


def _display_number():
    display = os.environ.get("DISPLAY", "")
    if ":" not in display:
        return None
    host, number = display.rsplit(":", 1)
    if host not in ("", "unix", "localhost", "127.0.0.1"):
        return None
    try:
        return int(number.split(".", 1)[0])
    except ValueError:
        return None


def _read_auth_entries(path):
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError:
        return None
    entries = []
    offset = 0
    try:
        while offset < len(raw):
            if offset + 2 > len(raw):
                raise ValueError
            family = struct.unpack(">H", raw[offset:offset + 2])[0]
            offset += 2
            fields = []
            for _ in range(4):
                if offset + 2 > len(raw):
                    raise ValueError
                length = struct.unpack(">H", raw[offset:offset + 2])[0]
                offset += 2
                if offset + length > len(raw):
                    raise ValueError
                fields.append(raw[offset:offset + length])
                offset += length
            entries.append((family, *fields))
    except (struct.error, ValueError):
        return None
    return entries


def _write_auth_entries(path, entries):
    chunks = []
    for family, addr, number, name, data in entries:
        chunks.append(struct.pack(">H", family))
        for value in (addr, number, name, data):
            chunks.append(struct.pack(">H", len(value)))
            chunks.append(value)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    except OSError:
        return False
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(b"".join(chunks))
    except OSError:
        return False
    return True


def _entries_for_display(entries, hostname, display_number):
    """返回 (是否可用, 需要写出的新条目)。已匹配时新条目为 None。"""
    number = str(display_number).encode()
    if any(family == _LOCAL_FAMILY and addr == hostname and num == number and name == _MIT_MAGIC_COOKIE
           for family, addr, num, name, data in entries):
        return True, None

    # GNOME 的 mutter 把本地 cookie 的显示号留空；python-xlib 会严格按 DISPLAY
    # 匹配显示号，因此补一条带当前显示号的本地条目。
    source = next((entry for entry in entries
                   if entry[0] == _LOCAL_FAMILY and entry[1] == hostname and entry[2] == b""
                   and entry[3] == _MIT_MAGIC_COOKIE), None)
    if source is None:
        source = next((entry for entry in entries
                       if entry[0] == _WILD_FAMILY and entry[1] == hostname
                       and entry[3] == _MIT_MAGIC_COOKIE), None)
    if source is None:
        return False, None
    name, data = source[3], source[4]
    return True, entries + [(_LOCAL_FAMILY, hostname, number, name, data)]


def _discovered_auth_files():
    runtime = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    try:
        names = os.listdir(runtime)
    except OSError:
        return []
    paths = []
    for name in names:
        if name.startswith(".mutter-Xwaylandauth.") or name.startswith("xauth_"):
            path = os.path.join(runtime, name)
            if os.path.isfile(path):
                paths.append(path)
    def mtime(path):
        try:
            return os.path.getmtime(path)
        except OSError:
            return 0

    paths.sort(key=mtime, reverse=True)
    return paths


def _use_auth_file(path, hostname, display_number):
    entries = _read_auth_entries(path)
    if not entries:
        return False
    if display_number is None:
        os.environ["XAUTHORITY"] = path
        return True
    usable, normalized = _entries_for_display(entries, hostname, display_number)
    if not usable:
        return False
    if normalized is None:
        os.environ["XAUTHORITY"] = path
        return True
    target = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir(),
                          f"m7a-xauthority-{os.getpid()}")
    if not _write_auth_entries(target, normalized):
        return False
    os.environ["XAUTHORITY"] = target
    return True


def ensure_xauthority_file():
    """保证 python-xlib 能读到与当前 X 显示匹配的授权文件。

    GNOME 的 mutter XWayland 授权文件会把本地条目的显示号留空，python-xlib 的
    get_best_auth 只接受完全匹配的显示号，因此要复制一份补上当前显示号。
    Hyprland 等 Wayland 会话的 XWayland 可能不导出 XAUTHORITY；无 cookie 要求时，
    空文件足以让 python-xlib 继续连接。
    """
    hostname = socket.gethostname().encode()
    display_number = _display_number()
    candidates = []
    current = os.environ.get("XAUTHORITY")
    if current:
        candidates.append(current)
    candidates.append(os.path.join(os.path.expanduser("~"), ".Xauthority"))
    candidates.extend(_discovered_auth_files())
    for path in candidates:
        if path and os.path.isfile(path) and _use_auth_file(path, hostname, display_number):
            return

    runtime = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    path = os.path.join(runtime, f"m7a-xauthority-{os.getpid()}")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.close(fd)
    except OSError:
        return
    os.environ["XAUTHORITY"] = path
