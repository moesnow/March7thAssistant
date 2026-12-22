"""电脑版问题上报：脱敏预览、固定打包和续传，不依赖图形界面。"""
from collections import deque
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime
import gzip
import hashlib
import hmac
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sys
import threading
import time
from typing import Callable
import uuid

from PIL import Image, ImageOps
import requests

from utils import data_backup, paths, runs
from utils.data_files import atomic_json, linked
from utils.diagnostic_screenshot import export_screenshot


MAX_META_BYTES = 64 * 1024
MAX_PART_BYTES = 3 * 1024 * 1024
MAX_LOG_BYTES = 8 * 1024 * 1024
MIN_LOG_BYTES = 256 * 1024
DIAGNOSTIC_TAIL_BYTES = 512 * 1024
PENDING_SECONDS = 20 * 60 * 60
SECTION = "##M7A-SECTION##"
_TIMEOUT = (10, 60)
_PART_FILES = {"meta": "meta.json", "log": "log.gz"}
_PART_TYPES = {"meta": "application/json", "log": "application/gzip"}
_report_lock = threading.Lock()


class ReportProblem(Exception):
    kind: str
    retry_after: int | None
    detail: str

    def __init__(self, kind: str, retry_after: int | None = None, detail: str = ""):
        self.kind = kind
        self.retry_after = retry_after
        self.detail = detail
        super().__init__(kind)


@dataclass
class HistoryEntry:
    run_id: str
    code: str
    report_id: str
    time: str
    frames_skipped: bool


@dataclass
class Pending:
    note: str
    include_frames: bool
    created_at: float


@dataclass
class DraftFrame:
    path: str
    status: str
    step: str | None
    time: str | None
    error: str
    size: tuple[int, int]
    scaled: bool
    error_time: int | None = None
    frame_time: int | None = None
    kind: str | None = None


@dataclass
class Draft:
    run_id: str
    record: dict
    environment: dict
    frames: list[DraftFrame]
    sent: HistoryEntry | None
    pending: Pending | None
    _context: data_backup.DiagnosticContext | None = field(default=None, repr=False)
    frames_unavailable: bool = False


@dataclass
class Result:
    code: str
    report_id: str
    frames_skipped: bool
    already: bool


@contextmanager
def _operation():
    if not _report_lock.acquire(blocking=False):
        # 本机另一份报告还在整理或上传；和服务端的限流区分开。
        raise ReportProblem("busy", detail="local")
    try:
        yield
    except (OSError, ValueError, TypeError) as exc:
        raise ReportProblem("other", detail=type(exc).__name__) from exc
    finally:
        _report_lock.release()


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _read_json(path, default=None):
    if linked(path):
        raise ReportProblem("other", detail="unsafe_path")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def _reports_dir():
    directory = Path(paths.cache_dir()) / "reports"
    if any(linked(p) for p in (directory.parent, directory)):
        raise ReportProblem("other", detail="unsafe_path")
    return directory


def _folder(run_id):
    if not runs.is_valid_run_id(run_id):
        raise ReportProblem("missing")
    directory = _reports_dir() / run_id
    if linked(directory):
        raise ReportProblem("other", detail="unsafe_path")
    return directory


def _package_file(directory, name):
    path = Path(name)
    if path.is_absolute() or ".." in path.parts:
        raise ReportProblem("other", detail="invalid_package")
    target = directory / path
    if any(linked(p) for p in (target, *target.parents) if p.is_relative_to(directory)):
        raise ReportProblem("other", detail="unsafe_path")
    return target


def _cleanup():
    directory = _reports_dir()
    if not directory.is_dir():
        return
    for child in directory.iterdir():
        if not runs.is_valid_run_id(child.name) or linked(child) or not child.is_dir():
            continue
        pending = _read_json(child / "pending.json")
        created = pending["created_at"] if pending else child.stat().st_mtime
        if time.time() - created > PENDING_SECONDS:
            shutil.rmtree(child)


def history(limit: int = 20) -> list[HistoryEntry]:
    path = Path(paths.logs_dir()) / "reports.json"
    if linked(path.parent):
        raise ReportProblem("other", detail="unsafe_path")
    rows = _read_json(path, [])
    return [HistoryEntry(**row) for row in rows[:max(0, min(limit, 20))]]


def sent_code(run_id: str) -> str | None:
    return next((row.code for row in history() if row.run_id == run_id), None)


def latest_run_id() -> str | None:
    for rid in reversed(runs.list_run_ids()):
        record = runs.load_run(rid)
        if record and runs.effective_status(record) != runs.STATUS_RUNNING:
            return rid
    return None


def _config():
    from module.config import cfg
    return cfg


def _display():
    # 读取主屏设备像素及设备缩放，避免 Qt 与命令行进程的 DPI 感知方式影响结果。
    if sys.platform != "win32":
        return {"screen": None, "scale_percent": None}
    import ctypes
    from ctypes import wintypes

    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    user32.GetDC.restype = wintypes.HDC
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
    dc = user32.GetDC(None)
    try:
        width, height = gdi32.GetDeviceCaps(dc, 118), gdi32.GetDeviceCaps(dc, 117)
    finally:
        user32.ReleaseDC(None, dc)
    user32.MonitorFromPoint.restype = wintypes.HANDLE
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    monitor = user32.MonitorFromPoint(wintypes.POINT(0, 0), 1)
    scale = ctypes.c_int()
    shcore = ctypes.windll.shcore
    shcore.GetScaleFactorForMonitor.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_int)]
    result = shcore.GetScaleFactorForMonitor(monitor, ctypes.byref(scale))
    return {"screen": f"{width}x{height}" if width and height else None,
            "scale_percent": scale.value if result == 0 else None}


def _game_client(config, backend):
    if backend == "adb":
        client = getattr(config, "adb_game_client", None)
        return client if client in ("cn", "global", "bilibili", "cloud") else "unknown"
    if backend == "cloud":
        return "cloud"
    if backend == "playcover":
        try:
            from module.game.playcover import resolve_game_bundle
            bundle = resolve_game_bundle()
        except Exception:
            return "unknown"
        return {"com.miHoYo.hkrpg": "cn", "com.HoYoverse.hkrpgoversea": "global"}.get(bundle, "unknown")
    if backend != "local":
        return "unknown"
    game_path = getattr(config, "game_path", None)
    if sys.platform == "win32" and game_path:
        from utils.registry.gameaccount import server_for_path
        client = server_for_path(game_path)
        if client:
            return client
    title = getattr(config, "launcher_title_name", None)
    return "global" if title and "star rail" in title.casefold() else "cn"


def _environment(record):
    from module.config.platform import InvalidGameConnection, get_control_backend, get_ui_profile
    from module.localization import detect_lang

    config = _config()
    try:
        backend = get_control_backend(config)
    except InvalidGameConnection:
        backend = None
    try:
        profile = get_ui_profile(config).name
    except InvalidGameConnection:
        profile = None
    language = getattr(config, "ui_language_now", None) or getattr(config, "ui_language", None)
    if language == "auto":
        language = detect_lang()
    build = sys.getwindowsversion().build if sys.platform == "win32" else None
    release = platform.win32_ver()[0] if sys.platform == "win32" else None
    # win32_ver() 第四项是「Multiprocessor Free」这类内核类型，Professional 这样的版本名要用 win32_edition()
    edition = platform.win32_edition() if sys.platform == "win32" else None
    mode = getattr(config, "ocr_gpu_acceleration", None)
    return {
        "app": {"version": str(config.version).removeprefix("v"),
                "type": "packaged" if getattr(sys, "frozen", False) else "source",
                "python": platform.python_version(), "language": language,
                "log_level": getattr(config, "log_level", None)},
        "system": {"os": f"Windows {release}" if release else platform.system() or None,
                   "version": platform.version() or None, "build": build, "edition": edition or None,
                   "arch": platform.machine().lower() or None},
        "display": _display(),
        "game": {"run_mode": backend, "ui_profile": profile, "client": _game_client(config, backend),
                 "background_input": (getattr(config, "local_control_mode", None) == "background")
                 if backend == "local" else False,
                 "background_screenshot": getattr(config, "use_background_screenshot", None)},
        "ocr": {"mode": mode if mode and mode not in ("auto", "gpu") else None},
        "run": {"invoker": record.get("invoker"), "trigger": record.get("trigger"),
                "desktop_twin": record.get("invoker") == runs.INVOKER_DESKTOP_TWIN,
                "accounts": bool(record.get("account") or record.get("rotation"))},
    }


def _safe_text(text, scrub):
    return "".join(data_backup._safe_lines(str(text or "").splitlines(keepends=True), scrub))


def _millis(value):
    if not isinstance(value, str):
        return None
    try:
        return int(datetime.fromisoformat(value).timestamp() * 1000)
    except ValueError:
        return None


def _fit_frame(path):
    with Image.open(path) as source:
        image = source.convert("RGB")
    scaled = image.size not in ((1920, 1080), (1280, 720))
    if scaled:
        image = ImageOps.pad(image, (1280, 720), method=Image.Resampling.LANCZOS, color="black")
    image.info.clear()
    image.save(path, format="PNG", optimize=True)
    if path.stat().st_size > MAX_PART_BYTES:
        image = ImageOps.pad(image, (1280, 720), method=Image.Resampling.LANCZOS, color="black")
        image.save(path, format="PNG", optimize=True)
        scaled = True
    if path.stat().st_size > MAX_PART_BYTES:
        path.unlink()
        return None
    return image.size, scaled


def _prepare_frames(context, directory):
    directory.mkdir(parents=True, exist_ok=True)
    current = context.current
    screenshots = current.path(paths.LOGS) / paths.SCREENSHOTS
    legacy = current.install / paths.LOGS / paths.SCREENSHOTS
    frames, seen = [], set()
    unavailable = False
    for record in context.reports.values():
        for row in (record, record.get("last_failed_round")):
            if not isinstance(row, dict):
                continue
            candidates = list(row.get("frames") or [])
            if row.get("screenshot"):
                candidates.append({"file": row["screenshot"], "step": row.get("screenshot_step"),
                                   "time": row.get("ended_at"), "error": row.get("error"), "kind": "task"})
            for frame in candidates:
                if not isinstance(frame, dict) or not isinstance(frame.get("file"), str):
                    continue
                name = Path(frame["file"]).name
                if os.path.normcase(name) in seen:
                    continue
                target = directory / f"candidate-{len(frames) + 1}.png"
                status = export_screenshot(screenshots, frame["file"], target, context.scrub,
                                           record={**record, **row, "error": frame.get("error") or row.get("error")},
                                           legacy_directory=legacy, layout=context.layout)
                if status == "unavailable":
                    unavailable = True
                    continue
                fitted = _fit_frame(target)
                if fitted is None:
                    unavailable = True
                    continue
                seen.add(os.path.normcase(name))
                frame_time = int((screenshots / name).stat().st_mtime * 1000)
                step = frame.get("step")
                if isinstance(step, str) and step not in data_backup._TASK_IDS:
                    step = context.scrub(step)
                frames.append(DraftFrame(str(target), status, step, frame.get("time"),
                                         _safe_text(frame.get("error"), context.scrub)[:300], *fitted,
                                         _millis(frame.get("time")), frame_time, frame.get("kind")))
    frames.sort(key=lambda frame: frame.error_time if frame.error_time is not None else frame.frame_time)
    chosen = frames if len(frames) <= 3 else [frames[0], *frames[-2:]]
    for frame in frames:
        if frame not in chosen:
            Path(frame.path).unlink()
    for number, frame in enumerate(chosen, 1):
        target = directory / f"error-{number}.png"
        Path(frame.path).rename(target)
        frame.path = str(target)
    return chosen, unavailable


def _frame_index(frames):
    return [{"file": f"error-{i}.png", "error_time": f.error_time, "frame_time": f.frame_time,
             "message": f.error, "ocr": f.status == "masked", "cached": False, "step": f.step,
             "kind": f.kind, "masking": f.status, "size": list(f.size), "scaled": f.scaled}
            for i, f in enumerate(frames, 1)]


def _load_pending(directory):
    pending = _read_json(directory / "pending.json")
    return pending if pending and time.time() - pending["created_at"] <= PENDING_SECONDS else None


def _run_summary(record, scrub):
    summary = data_backup._failure_report(record, scrub)
    # 阶段一会给排查包摘要增加 frames；上传摘要只保留截图描述，不带本机路径。
    for row in (summary, summary.get("last_failed_round")):
        if isinstance(row, dict):
            for key in ("screenshot", "log_file", "control_file"):
                row.pop(key, None)
            for frame in row.get("frames", []):
                if isinstance(frame, dict):
                    frame.pop("file", None)
    return summary


def prepare(run_id: str | None = None) -> Draft:
    with _operation():
        _cleanup()
        rid = latest_run_id() if run_id in (None, "latest") else run_id
        if rid is None:
            raise ReportProblem("missing")
        directory = _folder(rid)
        record = runs.load_run(rid)
        if not record:
            raise ReportProblem("missing")
        if runs.effective_status(record) == runs.STATUS_RUNNING:
            raise ReportProblem("running")
        sent = next((row for row in history() if row.run_id == rid), None)
        pending = _load_pending(directory)
        if pending:
            meta = _read_json(directory / "meta.json")
            frames = [DraftFrame(str(_package_file(directory, pending["files"][f"frame-{i}"])),
                                 row["masking"], row["step"], pending["frame_times"][i - 1], row["message"], tuple(row["size"]),
                                 row["scaled"], row["error_time"], row["frame_time"], row["kind"])
                      for i, row in enumerate(meta["frames"], 1)]
            return Draft(rid, meta["run"], meta["environment"], frames, sent,
                         Pending(pending["note"], pending["include_frames"], pending["created_at"]),
                         frames_unavailable=pending.get("frames_unavailable", False))
        context = data_backup.diagnostic_context(run_id=rid)
        if rid not in context.reports:
            raise ReportProblem("missing")
        safe = _run_summary(record, context.scrub)
        safe["run_id"] = rid
        safe["effective_status"] = runs.effective_status(record)
        for child_id, child in context.reports.items():
            if child_id != rid:
                safe["child"] = dict(_run_summary(child, context.scrub), run_id=child_id)
        environment = _environment(record)
        frames, unavailable = _prepare_frames(context, directory / "drafts" / uuid.uuid4().hex)
        return Draft(rid, safe, environment, frames, sent, None, context, frames_unavailable=unavailable)


def _tail_bytes(data, limit):
    return data[-limit:].decode("utf-8", errors="ignore").encode("utf-8") if limit > 0 else b""


def _log_tail(path, scrub, limit):
    if linked(path) or linked(path.parent):
        raise ReportProblem("other", detail="unsafe_path")
    chunks, size = deque(), 0
    try:
        source = path.open(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return b""
    base = path.name.replace(".1.log", ".log")
    with source:
        for line in data_backup._safe_lines(source, scrub, base=base):
            chunk = line.replace(SECTION, "[M7A-SECTION]").encode("utf-8")
            chunks.append(chunk)
            size += len(chunk)
            while chunks and size - len(chunks[0]) >= limit:
                size -= len(chunks.popleft())
    return _tail_bytes(b"".join(chunks), limit)


def _write_log(target, context):
    sections = [(f"运行日志 {rid}", path, MAX_LOG_BYTES)
                for rid, path in zip(context.reports, context.sources)]
    for name in (paths.CRASH_LOG, paths.CONFIG_DIAG_LOG, data_backup.TWIN_LOG_NAME):
        source = context.current.path(paths.LOGS) / name
        sections.extend((p.name, p, DIAGNOSTIC_TAIL_BYTES)
                        for p in (source, source.with_suffix(".1.log")) if p.is_file())
    content = [(f"{SECTION} {name}\n".encode("utf-8"), _log_tail(path, context.scrub, limit))
               for name, path, limit in sections]
    limit = MAX_LOG_BYTES
    while True:
        headings = sum(len(heading) + 1 for heading, _ in content)
        share = max(0, (limit - headings) // max(1, len(content)))
        truncated = sum(len(h) + len(body) + 1 for h, body in content) > limit
        text = b"".join(h + (_tail_bytes(body, share) if truncated else body) + b"\n" for h, body in content)
        packed = gzip.compress(text, mtime=0)
        if len(packed) <= MAX_PART_BYTES:
            target.write_bytes(packed)
            return
        if limit <= MIN_LOG_BYTES:
            raise ReportProblem("other", detail="log_too_large")
        limit = max(MIN_LOG_BYTES, limit // 4)


def _application(draft, note, files):
    record, env = draft.record, draft.environment
    failed = next((step.get("id") for step in record.get("steps", [])
                   if step.get("status") == "failed" and step.get("id")), None)
    step = failed or record.get("screenshot_step") or record.get("current_step") or record.get("retry_step")
    error = record.get("error") or ""
    if "Traceback" in error:
        error = next((line for line in reversed(error.splitlines()) if line.strip()), "")
    display, system, app = env["display"], env["system"], env["app"]
    return _json_bytes({
        "platform": "desktop", "app_version": app["version"], "run_id": draft.run_id,
        "error_code": str(record.get("reason") or record.get("status") or "")[:64],
        "step_id": str(step or "")[:32], "last_error": error[:300], "note": note,
        # 运行方式配置损坏时按默认的本地客户端申请，环境信息里仍记 null。
        "run_mode": env["game"]["run_mode"] or "local", "game_client": env["game"]["client"],
        "device": {"os": system["os"] or "", "os_build": str(system["build"]) if system["build"] is not None else "",
                   "arch": system["arch"] or "", "screen": display["screen"] or "",
                   "scale": f"{display['scale_percent']}%" if display["scale_percent"] is not None else "",
                   "language": app["language"] or ""},
        "parts": [{"name": name, "size": path.stat().st_size,
                   "sha256": hashlib.sha256(path.read_bytes()).hexdigest()} for name, path in files.items()],
    })


def _build_package(draft, include_frames, note, directory):
    context = draft._context
    if context is None:
        raise ReportProblem("other", detail="draft_expired")
    note = _safe_text(note, context.scrub)[:300]
    frames = draft.frames if include_frames else []
    meta = {"environment": draft.environment, "run": draft.record, "frames": _frame_index(frames)}
    meta["settings"] = context.settings
    body = _json_bytes(meta)
    if len(body) > MAX_META_BYTES:
        del meta["settings"]
        body = _json_bytes(meta)
    if len(body) > MAX_META_BYTES:
        raise ReportProblem("other", detail="meta_too_large")
    directory.mkdir(parents=True, exist_ok=True)
    files = {name: directory / filename for name, filename in _PART_FILES.items()}
    files["meta"].write_bytes(body)
    _write_log(files["log"], context)
    files.update({f"frame-{i}": _package_file(directory, str(Path(frame.path).relative_to(directory)))
                  for i, frame in enumerate(frames, 1)})
    (directory / "application.json").write_bytes(_application(draft, note, files))
    pending = {"note": note, "include_frames": include_frames, "created_at": time.time(),
               # 有预览时可以主动取消附图；全部缺失时开关隐藏，不能当作用户主动取消。
               "frames_unavailable": draft.frames_unavailable and (include_frames or not draft.frames),
               "frame_times": [frame.time for frame in frames],
               "files": {name: str(path.relative_to(directory)) for name, path in files.items()}}
    atomic_json(directory / "pending.json", pending)
    return pending


def report_signature(secret: str, timestamp: str, nonce: str, body: bytes) -> str:
    message = f"POST\n/telemetry/report\n{timestamp}\n{nonce}\n{hashlib.sha256(body).hexdigest()}"
    return hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


def _identity():
    config = _config()
    install, secret = getattr(config, "telemetry_id", None), getattr(config, "telemetry_secret", None)
    if (not isinstance(install, str) or not re.fullmatch(r"[0-9a-f]{32}", install)
            or not isinstance(secret, str) or not re.fullmatch(r"[0-9a-f]{64}", secret)):
        # 两个一起换：只换 secret 时服务端会认为同一安装的密钥冲突，再也注册不上。
        install, secret = uuid.uuid4().hex, uuid.uuid4().hex + uuid.uuid4().hex
        config.set_value("telemetry_id", install)
        config.set_value("telemetry_secret", secret)
    return install, secret


def _response_json(response):
    try:
        value = response.json()
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def _http_problem(response):
    error = _response_json(response).get("error")
    status = response.status_code
    if status == 429:
        retry = response.headers.get("Retry-After", "")
        raise ReportProblem("limit" if error == "quota" else "busy",
                            int(retry) if retry.isascii() and retry.isdigit() else None)
    if status == 503 and error in ("paused", "storage_full"):
        raise ReportProblem("closed")
    if status == 401 and error == "invalid_signature":
        try:
            skew = abs(parsedate_to_datetime(response.headers.get("Date", "")).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            skew = 0
        if skew > 600:
            raise ReportProblem("clock")
    raise ReportProblem("other", detail=str(error or f"HTTP {status}")[:100])


def _apply(session, endpoint, body, install, secret):
    for attempt in range(2):
        timestamp, nonce = str(int(time.time())), uuid.uuid4().hex
        response = session.post(endpoint + "/report", data=body, timeout=_TIMEOUT,
                                headers={"Content-Type": "application/json", "X-M7A-Install": install,
                                         "X-M7A-Timestamp": timestamp, "X-M7A-Nonce": nonce,
                                         "X-M7A-Signature": report_signature(secret, timestamp, nonce, body)})
        if response.status_code in (200, 201):
            reply = _response_json(response)
            if (reply.get("status") not in ("pending", "complete") or
                    not isinstance(reply.get("report_id"), str) or not isinstance(reply.get("code"), str) or
                    not isinstance(reply.get("accept"), list)):
                raise ReportProblem("other", detail="invalid_response")
            return reply
        if attempt == 0 and response.status_code == 401 and _response_json(response).get("error") == "unknown_installation":
            registered = session.post(endpoint + "/register", timeout=_TIMEOUT,
                                      json={"uuid": install, "secret": secret, "client_platform": "desktop"})
            if registered.status_code == 409:
                raise ReportProblem("identity")
            if registered.status_code == 429:
                raise ReportProblem("busy")
            if registered.status_code not in (200, 201):
                _http_problem(registered)
            continue
        _http_problem(response)


def _remember(run_id, result):
    entry = HistoryEntry(run_id, result.code, result.report_id, runs._now_iso(), result.frames_skipped)
    rows = [entry, *(row for row in history() if row.run_id != run_id)][:20]
    atomic_json(Path(paths.logs_dir()) / "reports.json", [asdict(row) for row in rows])


def submit(draft: Draft, *, include_frames: bool, note: str,
           progress: Callable[[int, int], None] | None = None) -> Result:
    with _operation():
        sent = next((row for row in history() if row.run_id == draft.run_id), None)
        if sent:
            return Result(sent.code, sent.report_id, sent.frames_skipped, True)
        directory = _folder(draft.run_id)
        pending = _load_pending(directory) or _build_package(draft, include_frames, note, directory)
        body = (directory / "application.json").read_bytes()
        files = {name: _package_file(directory, path) for name, path in pending["files"].items()}
        install, secret = _identity()
        endpoint = os.environ.get("M7A_REPORT_SERVER") or "https://api.m7a.top/telemetry"
        endpoint = endpoint.rstrip("/")
        from module.update.download_proxy import get_update_download_requests_proxies

        try:
            with requests.Session() as session:
                proxies = get_update_download_requests_proxies()
                if proxies:
                    session.proxies.update(proxies)
                reply = _apply(session, endpoint, body, install, secret)
                total, done, refreshes = len(reply.get("accept", [])), 0, 0
                while reply.get("status") != "complete":
                    accept = reply.get("accept")
                    if not isinstance(accept, list) or not accept or not reply.get("upload_token"):
                        raise ReportProblem("other", detail="invalid_response")
                    for part in accept:
                        if part not in files:
                            raise ReportProblem("other", detail="invalid_response")
                        response = session.put(f"{endpoint}/report/{reply['report_id']}/{part}",
                                               data=files[part].read_bytes(), timeout=_TIMEOUT,
                                               headers={"Authorization": f"Bearer {reply['upload_token']}",
                                                        "Content-Type": _PART_TYPES.get(part, "image/png")})
                        if response.status_code == 401 and _response_json(response).get("error") in ("upload_expired", "invalid_token") and refreshes < 1:
                            refreshes += 1
                            reply = _apply(session, endpoint, body, install, secret)
                            break
                        if response.status_code != 204:
                            _http_problem(response)
                        done += 1
                        if progress:
                            progress(done, total)
                    else:
                        result = Result(reply["code"], reply["report_id"], bool(reply.get("frames_skipped")), False)
                        break
                else:
                    result = Result(reply["code"], reply["report_id"], bool(reply.get("frames_skipped")), True)
        except requests.RequestException as exc:
            raise ReportProblem("network") from exc
        _remember(draft.run_id, result)
        shutil.rmtree(directory)
        return result
