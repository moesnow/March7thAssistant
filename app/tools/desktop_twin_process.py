"""在桌面分身子会话中按需运行的无窗口 CLI 任务适配器，兼容 QProcess 最小接口。"""

import os
import time
from pathlib import Path

import psutil
from PySide6.QtCore import QCoreApplication, QObject, QProcess, QTimer, Signal

from utils import runs
from utils.desktop_twin import ScheduledLauncher, SessionContext
from utils.runs import process_create_time

_GAME_PROCESS_NAMES = frozenset({"starrail.exe", "starrail"})
_POLL_INTERVAL_MS = 200
_STARTUP_TIMEOUT_S = 30.0


def _pid_alive_with_create_time(pid: int, expected_create_time: float | None = None) -> bool:
    """检查指定 PID（及可选创建时间）对应的原进程是否仍存活。"""
    if pid <= 0:
        return False
    try:
        proc = psutil.Process(pid)
        if expected_create_time is not None:
            actual = proc.create_time()
            if abs(actual - float(expected_create_time)) >= 1.0:
                return False
        if proc.status() == psutil.STATUS_ZOMBIE:
            return False
        return proc.is_running()
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return psutil.pid_exists(pid)
    except psutil.Error:
        return False


def _terminate_worker_tree(pid: int, expected_create_time: float | None = None) -> bool:
    """只终止 CLI 任务进程及其非游戏子进程，保留分身会话中的游戏窗口。"""
    if not _pid_alive_with_create_time(pid, expected_create_time):
        return True
    try:
        root = psutil.Process(pid)
        if expected_create_time is not None:
            actual = root.create_time()
            if abs(actual - float(expected_create_time)) >= 1.0:
                return True
    except psutil.NoSuchProcess:
        return True
    except psutil.Error:
        return False

    targets = []
    try:
        for child in root.children(recursive=True):
            try:
                if (child.name() or "").casefold() not in _GAME_PROCESS_NAMES:
                    targets.append(child)
            except psutil.Error:
                continue
    except psutil.Error:
        pass
    targets.append(root)

    for proc in targets:
        try:
            proc.terminate()
        except psutil.Error:
            pass
    _, alive = psutil.wait_procs(targets, timeout=2.0)
    for proc in alive:
        try:
            proc.kill()
        except psutil.Error:
            pass
    if alive:
        psutil.wait_procs(alive, timeout=1.0)
    return not _pid_alive_with_create_time(pid, expected_create_time)


class DesktopTwinProcess(QObject):
    """通过计划任务 RunEx 把 CLI 任务进程投递到桌面分身子会话，并经运行记录同步日志与状态。"""

    finished = Signal(int, QProcess.ExitStatus)
    errorOccurred = Signal(QProcess.ProcessError)
    readyReadStandardOutput = Signal()
    readyReadStandardError = Signal()

    def __init__(self, session_identity, run_id: str, control_file: str | None = None, parent=None, *,
                 launcher_factory=ScheduledLauncher, poll_interval_ms: int = _POLL_INTERVAL_MS,
                 startup_timeout: float = _STARTUP_TIMEOUT_S):
        super().__init__(parent)
        self.session_identity = session_identity
        self.run_id = run_id
        self.control_file = control_file or os.path.abspath(runs.run_file(run_id, ".control"))
        self.log_file = os.path.abspath(runs.run_file(run_id, ".log"))
        self._launcher_factory = launcher_factory
        self._startup_timeout = float(startup_timeout)
        self._launcher = None
        self._cwd = None
        self._pid = 0
        self._pid_create_time = None
        self._log_offset = 0
        self._buffer = bytearray()
        self._state = QProcess.NotRunning
        self._startup_deadline = None
        self._stopping = False
        self._pending_error = None
        self._finished_emitted = False
        self._scheduled_run_id = run_id

        self._timer = QTimer(self)
        self._timer.setInterval(poll_interval_ms)
        self._timer.timeout.connect(self._poll)

    def state(self):
        return self._state

    def processId(self) -> int:
        return self._pid

    def setProcessChannelMode(self, _mode) -> None:
        pass

    def setProcessEnvironment(self, _env) -> None:
        pass

    def setWorkingDirectory(self, cwd: str) -> None:
        self._cwd = cwd

    def readAllStandardOutput(self) -> bytes:
        data = bytes(self._buffer)
        self._buffer.clear()
        return data

    def start(self, program: str, arguments: list[str]) -> None:
        if self._state != QProcess.NotRunning:
            return
        self._finished_emitted = False
        self._log_offset = 0
        self._buffer.clear()
        self._pid = 0
        self._pid_create_time = None
        self._stopping = False
        self._pending_error = None

        full_args = list(arguments or ())
        if "--run-id" not in full_args:
            full_args.extend(["--run-id", self.run_id])

        launcher = self._launcher_factory()
        self._launcher = launcher
        try:
            from utils import paths
            from utils.desktop_twin import SESSION_ARG

            host_pid = os.getpid()
            host_time = process_create_time(host_pid)
            if not host_time:
                raise RuntimeError("无法确认桌面分身的控制进程")
            context = SessionContext(self.session_identity, host_pid, host_time)
            if SESSION_ARG not in full_args:
                full_args.extend([SESSION_ARG, *context.as_args()])
            if "--non-interactive" not in full_args:
                full_args.append("--non-interactive")
            child_args = paths.child_arguments()
            for index in range(0, len(child_args), 2):
                if child_args[index] not in full_args:
                    full_args.extend(child_args[index:index + 2])
            launcher.start_program(self.session_identity, program, full_args, working_dir=self._cwd)
        except Exception:
            self._cleanup_launcher(cancel=True)
            self._state = QProcess.NotRunning
            self._emit_error_and_finish(QProcess.FailedToStart)
            return
        # 启动成功后立即移除计划任务注册，但保留 launcher 实例以便在运行记录生成前取消。
        try:
            launcher.remove_registration()
        except Exception:
            pass

        self._state = QProcess.Running
        self._startup_deadline = time.monotonic() + self._startup_timeout
        self._timer.start()

    def _cleanup_launcher(self, *, cancel: bool) -> bool:
        launcher = self._launcher
        if launcher is None:
            return True
        if cancel:
            try:
                launcher.cancel_launch()
            except Exception:
                return False
        try:
            launcher.remove_registration()
        except Exception:
            pass
        self._launcher = None
        return True

    def _drain_log_file(self) -> None:
        path = Path(self.log_file)
        if not path.is_file():
            return
        try:
            with path.open("rb") as stream:
                stream.seek(self._log_offset)
                chunk = stream.read()
                self._log_offset = stream.tell()
        except OSError:
            return
        if chunk:
            self._buffer.extend(chunk)
            self.readyReadStandardOutput.emit()

    def _poll(self) -> None:
        if self._state != QProcess.Running:
            return
        self._drain_log_file()
        record = runs.load_run(self.run_id)
        if record is None:
            if (not self._stopping and not self._pid
                    and self._startup_deadline is not None and time.monotonic() >= self._startup_deadline):
                self._stopping = True
                self._pending_error = QProcess.FailedToStart
            if self._stopping:
                if self._pid > 0:
                    if _terminate_worker_tree(self._pid, self._pid_create_time):
                        self._finish_pending_stop()
                    return
                if self._launcher is None:
                    self._finish_pending_stop()
                    return
                canceled = self._cleanup_launcher(cancel=True)
                if not canceled:
                    is_running = getattr(self._launcher, "is_launch_running", None)
                    if callable(is_running) and not is_running():
                        self._cleanup_launcher(cancel=False)
                        canceled = True
                if canceled:
                    record = runs.load_run(self.run_id)
                    if record is None:
                        self._finish_pending_stop()
                        return
                if record is None:
                    return
            elif self._pid > 0:
                if _pid_alive_with_create_time(self._pid, self._pid_create_time):
                    return
                record = runs.load_run(self.run_id)
                if record is None:
                    self._drain_log_file()
                    self._finish(-1, QProcess.CrashExit)
                    return
            else:
                return

        if not self._pid and record.get("pid"):
            try:
                self._pid = int(record["pid"])
            except (TypeError, ValueError):
                self._pid = 0
            self._pid_create_time = record.get("pid_create_time")
            if self._pid > 0:
                self._startup_deadline = None
                self._cleanup_launcher(cancel=False)
        if record.get("control_file"):
            self.control_file = str(record["control_file"])

        if self._stopping and self._pid > 0 and record.get("status") == runs.STATUS_RUNNING:
            if _terminate_worker_tree(self._pid, self._pid_create_time):
                self._finish_pending_stop()
            return

        status = record.get("status")
        if status != runs.STATUS_RUNNING:
            if self._pending_error is not None:
                self._finish_pending_stop()
                return
            self._drain_log_file()
            exit_code = record.get("exit_code")
            if not isinstance(exit_code, int):
                exit_code = 0 if status == runs.STATUS_SUCCESS else 1
            self._finish(exit_code, QProcess.NormalExit)
            return

        if runs.effective_status(record) == runs.STATUS_ABORTED:
            if self._pending_error is not None:
                self._finish_pending_stop()
                return
            self._drain_log_file()
            self._finish(-1, QProcess.CrashExit)

    def _finish_pending_stop(self) -> None:
        self._drain_log_file()
        error = self._pending_error
        self._pending_error = None
        if error is not None:
            self._emit_error_and_finish(error)
        else:
            self._finish(-1, QProcess.CrashExit)

    def _emit_error_and_finish(self, error) -> None:
        self.errorOccurred.emit(error)
        self._finish(-1, QProcess.CrashExit)

    def _finish(self, exit_code: int, exit_status) -> None:
        if self._finished_emitted:
            return
        self._finished_emitted = True
        self._timer.stop()
        self._cleanup_launcher(cancel=False)
        self._state = QProcess.NotRunning
        self.finished.emit(exit_code, exit_status)

    def terminate(self) -> None:
        self.kill()

    def kill(self) -> None:
        self._stopping = True
        if self._pid > 0:
            stopped = _terminate_worker_tree(self._pid, self._pid_create_time)
            if self._state == QProcess.Running:
                self._poll()
                if self._state == QProcess.Running and stopped:
                    self._finish_pending_stop()
            return

        canceled = self._cleanup_launcher(cancel=True)
        if self._state != QProcess.Running:
            return
        self._poll()
        if self._state != QProcess.Running:
            return
        if self._pid > 0:
            stopped = _terminate_worker_tree(self._pid, self._pid_create_time)
            if stopped and self._state == QProcess.Running:
                self._finish_pending_stop()
            return
        if canceled:
            self._finish_pending_stop()

    def waitForFinished(self, msecs: int = 3000) -> bool:
        deadline = time.monotonic() + max(0, msecs) / 1000.0
        while self._state == QProcess.Running and time.monotonic() < deadline:
            self._poll()
            if self._state != QProcess.Running:
                break
            QCoreApplication.processEvents()
            time.sleep(0.02)
        return self._state == QProcess.NotRunning
