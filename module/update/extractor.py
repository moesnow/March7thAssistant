"""压缩包解压模块。

负责检测压缩包内根目录结构、使用 7za.exe 或 shutil 解压。
"""
from __future__ import annotations

from collections import deque
import locale
import os
import shutil
import subprocess
import tarfile
import threading
import time
import zipfile

try:
    import py7zr
except Exception:
    py7zr = None

from module.localization import tr


class ExtractionError(RuntimeError):
    """解压相关异常。"""


# ── 内部工具 ─────────────────────────────────────────────────────────

def _creationflags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


_MAX_CAPTURE_BYTES = 256 * 1024
_CAPTURE_HEAD_BYTES = 32 * 1024
_CAPTURE_TAIL_BYTES = _MAX_CAPTURE_BYTES - _CAPTURE_HEAD_BYTES


def to_windows_long_path(path: str) -> str:
    """在 Windows 上为路径添加 ``\\\\?\\`` 前缀，绕过 260 字符路径长度限制。"""
    if os.name != "nt" or not path:
        return path
    normalized = os.path.normpath(os.path.abspath(path))
    if normalized.startswith("\\\\?\\"):
        return normalized
    if normalized.startswith("\\\\"):
        return "\\\\?\\UNC\\" + normalized[2:]
    return "\\\\?\\" + normalized


def strip_windows_long_path(path: str) -> str:
    """剥离 Windows ``\\\\?\\`` 或 ``\\\\?\\UNC\\`` 前缀，便于日志展示与路径比较。"""
    if not path:
        return path
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\"):
        return path[4:]
    return path


_to_windows_long_path = to_windows_long_path


def _decode_process_output(data: bytes | str | None) -> str:
    """安全解码子进程输出，兼容 UTF-8 与本地代码页（避免 EncodingWarning）。"""
    if data is None:
        return ""
    if isinstance(data, str):
        return data.strip()
    if not data:
        return ""
    candidates: list[str] = ["utf-8"]
    get_encoding = getattr(locale, "getencoding", None)
    if callable(get_encoding):
        candidates.append(get_encoding())
    if os.name == "nt":
        candidates.append("mbcs")
    for encoding in dict.fromkeys(c for c in candidates if c):
        try:
            return data.decode(encoding).strip()
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace").strip()


def _summarize_process_error(stdout: bytes | str | None, stderr: bytes | str | None) -> str:
    """从 7za 的 stderr/stdout 提取简洁的错误摘要，用于日志与异常消息。"""
    combined_lines: list[str] = []
    for raw in (stderr, stdout):
        text = _decode_process_output(raw)
        if text:
            combined_lines.extend(line.strip() for line in text.splitlines() if line.strip())
    if not combined_lines:
        return ""

    error_keywords = ("ERROR", "Cannot", "Can not", "Sub items Errors")
    matched = [line for line in combined_lines if any(k in line for k in error_keywords)]
    selected = matched[:5] if matched else combined_lines[-5:]
    summary = " | ".join(selected)
    if len(summary) > 400:
        summary = summary[:397] + "..."
    return summary


def _find_root_dirs(names: list[str]) -> set[str]:
    """从条目路径列表中找出根层级的文件夹名。"""
    root_dirs: set[str] = set()
    for name in names:
        normalized = name.replace("\\", "/").strip("/")
        if not normalized:
            continue
        parts = normalized.split("/")
        if len(parts) >= 2:
            root_dirs.add(parts[0])
    return root_dirs


# ── 根目录检测 ───────────────────────────────────────────────────────

def detect_root_folder(
    archive_path: str,
    exe_path: str | None = None,
    cancel_check=None,
) -> str | None:
    """检测压缩包内唯一的根目录文件夹名。

    如果压缩包根层级恰好有一个文件夹，返回该文件夹名；
    否则返回 None。
    """
    archive_fs = to_windows_long_path(archive_path) if archive_path else ""
    if not archive_fs or not os.path.exists(archive_fs):
        return None

    try:
        if cancel_check:
            cancel_check()

        # ZIP 格式
        if zipfile.is_zipfile(archive_fs):
            with zipfile.ZipFile(archive_fs, "r") as zf:
                names = zf.namelist()
            root_dirs = _find_root_dirs(names)
            for name in names:
                n = name.replace("\\", "/")
                if n.endswith("/") and n.count("/") == 1:
                    root_dirs.add(n.rstrip("/"))
            return next(iter(root_dirs)) if len(root_dirs) == 1 else None

        # 7z 格式优先使用 py7zr
        if py7zr is not None and archive_path.lower().endswith(".7z"):
            with py7zr.SevenZipFile(archive_fs, mode="r") as archive:
                names = archive.getnames()
            root_dirs = _find_root_dirs(names)
            return next(iter(root_dirs)) if len(root_dirs) == 1 else None

        # TAR 系列格式
        if tarfile.is_tarfile(archive_fs):
            with tarfile.open(archive_fs, "r:*") as tf:
                members = tf.getmembers()
            root_dirs = _find_root_dirs([m.name for m in members])
            for m in members:
                n = m.name.replace("\\", "/").rstrip("/")
                if "/" not in n and m.isdir():
                    root_dirs.add(n)
            return next(iter(root_dirs)) if len(root_dirs) == 1 else None

    except Exception:
        return None

    return None


# ── 解压入口 ─────────────────────────────────────────────────────────

def extract(
    archive_path: str,
    output_dir: str,
    *,
    exe_path: str | None = None,
    log_fn=None,
    cancel_check=None,
) -> str:
    """解压压缩包到 output_dir，返回解压后的根目录路径。

    优先使用 7za.exe，不可用时回退到 shutil.unpack_archive。

    Raises:
        ExtractionError: 解压失败。
    """
    _log = log_fn or (lambda level, msg: None)

    archive_fs = to_windows_long_path(archive_path) if archive_path else ""
    if not archive_fs or not os.path.exists(archive_fs):
        raise ExtractionError(f"压缩包不存在: {archive_path}")

    # 检测根目录
    if cancel_check:
        cancel_check()

    detected = detect_root_folder(archive_path, exe_path, cancel_check=cancel_check)
    if detected:
        _log("debug", f"检测到根目录文件夹: {detected}")
        extract_to = os.path.join(output_dir, detected)
    else:
        _log("debug", "未检测到唯一根目录，使用默认路径")
        extract_to = os.path.join(output_dir, os.path.splitext(os.path.basename(archive_path))[0])

    base = strip_windows_long_path(os.path.realpath(to_windows_long_path(output_dir)))
    target = strip_windows_long_path(os.path.realpath(to_windows_long_path(extract_to)))
    if target == base or os.path.commonpath((base, target)) != base:
        raise ExtractionError(tr("更新临时路径与用户数据目录重叠：{path}").format(path=extract_to))
    unpack_dir = output_dir if detected else extract_to
    extract_to_fs = to_windows_long_path(extract_to)
    unpack_dir_fs = to_windows_long_path(unpack_dir)

    # 清理已有解压目录
    if os.path.exists(extract_to_fs):
        if cancel_check:
            cancel_check()
        _log("debug", f"清理已存在的解压目录: {extract_to}")
        shutil.rmtree(extract_to_fs, ignore_errors=True)

    # 执行解压
    exe_fs = to_windows_long_path(exe_path) if exe_path else ""
    used_7za = False
    if exe_fs and os.path.exists(exe_fs):
        _log("debug", f"使用 7za 解压: {exe_path}")
        try:
            _run_subprocess_with_cancel(
                [
                    exe_fs,
                    "x",
                    archive_fs,
                    f"-o{unpack_dir_fs}",
                    "-aoa",
                ],
                cancel_check=cancel_check,
                capture_output=True,
            )
            used_7za = True
        except subprocess.CalledProcessError as e:
            stdout_text = _decode_process_output(e.stdout)
            stderr_text = _decode_process_output(e.stderr)
            _log(
                "error",
                f"7za 解压失败: exit={e.returncode}, archive={archive_path}, target={unpack_dir}, "
                f"stderr={stderr_text or '<empty>'}, stdout={stdout_text[-500:] if stdout_text else '<empty>'}",
            )
            detail = _summarize_process_error(e.stdout, e.stderr)
            message = f"7za 解压失败 (exit={e.returncode}): {detail}" if detail else f"7za 解压失败 (exit={e.returncode})"
            raise ExtractionError(message) from e
        except OSError as e:
            _log("warning", f"启动 7za 失败，回退到 shutil 解压: {e}")

    if not used_7za:
        if cancel_check:
            cancel_check()
        _log("debug", "使用 shutil.unpack_archive 解压")
        try:
            shutil.unpack_archive(archive_fs, unpack_dir_fs)
        except Exception as e:
            raise ExtractionError(f"shutil 解压失败: {e}") from e

    _log("info", f"解压完成: {extract_to}")
    return extract_to


def _drain_pipe(stream, collector: dict):
    """持续读取子进程输出管道并限制保存的头部/尾部字节上限，避免管道缓冲区写满死锁。"""
    head = bytearray()
    tail = deque()
    tail_len = 0
    truncated = False
    try:
        while stream is not None:
            chunk = stream.read(8192)
            if not chunk:
                break
            if len(head) < _CAPTURE_HEAD_BYTES:
                need = _CAPTURE_HEAD_BYTES - len(head)
                head.extend(chunk[:need])
                chunk = chunk[need:]
            if chunk:
                if tail_len > 0 or len(head) == _CAPTURE_HEAD_BYTES:
                    tail.append(chunk)
                    tail_len += len(chunk)
                    while tail_len > _CAPTURE_TAIL_BYTES and tail:
                        removed = tail.popleft()
                        tail_len -= len(removed)
                        truncated = True
    except Exception:
        pass
    finally:
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass
    parts = [bytes(head)]
    if truncated:
        parts.append(b"\n")
    parts.extend(tail)
    collector["data"] = b"".join(parts)


def _run_subprocess_with_cancel(
    command: list[str],
    *,
    cancel_check=None,
    capture_output: bool = False,
):
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE if capture_output else None,
        stderr=subprocess.PIPE if capture_output else None,
        text=False,
        creationflags=_creationflags(),
    )
    out_buf: dict[str, bytes] = {"data": b""}
    err_buf: dict[str, bytes] = {"data": b""}
    threads: list[threading.Thread] = []
    if capture_output:
        for stream, target in ((process.stdout, out_buf), (process.stderr, err_buf)):
            if stream is not None:
                thread = threading.Thread(target=_drain_pipe, args=(stream, target), daemon=True)
                thread.start()
                threads.append(thread)

    try:
        while True:
            if cancel_check:
                cancel_check()
            ret = process.poll()
            if ret is not None:
                for thread in threads:
                    thread.join(timeout=5.0)
                stdout = out_buf["data"]
                stderr = err_buf["data"]
                if ret != 0:
                    raise subprocess.CalledProcessError(ret, command, stdout, stderr)
                return subprocess.CompletedProcess(command, ret, stdout, stderr)
            time.sleep(0.1)
    except (KeyboardInterrupt, SystemExit):
        raise
    except Exception:
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
        except Exception:
            pass
        for thread in threads:
            thread.join(timeout=2.0)
        raise
