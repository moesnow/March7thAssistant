"""分身可能在任务启动前就失败，独立保留最近的错误供排查包使用。"""
from datetime import datetime
import logging
from pathlib import Path
import platform
import sys

from utils import paths
from utils.data_files import linked
from utils.desktop_twin import DesktopTwinError


LOG_NAME = "desktop-twin.log"
MAX_BYTES = 128 * 1024


def _exception_info(error):
    # COM 和凭据接口的异常参数可能含账户、路径或密码，不记录参数、源码和局部变量。
    fields = [type(error).__name__]
    if isinstance(error, DesktopTwinError):
        fields.append(str(error))
    for name in ("winerror", "hresult", "errno"):
        code = getattr(error, name, None)
        if isinstance(code, int):
            fields.append(f"{name}={code} (0x{code & 0xffffffff:08X})")
    tb = error.__traceback__
    frames = []
    while tb:
        code = tb.tb_frame.f_code
        frames.append(f"{Path(code.co_filename).name}:{tb.tb_lineno} {code.co_name}")
        tb = tb.tb_next
    if frames:
        fields.append(" -> ".join(frames[-6:]))
    return " | ".join(fields)


def record_startup_error(args, stage, error=None):
    """数据迁移前只解析宿主传入的布局，不更改进程布局或触发迁移。"""
    try:
        install = Path.cwd()
        current = paths.inherited(install, args.data_session) or paths.select(install, args.data_dir)
        record_error(stage, error, directory=current.path(paths.LOGS))
    except Exception as exc:
        logging.getLogger(__name__).warning("分身启动日志目录无法确定（%s）", type(exc).__name__)


def record_error(stage, error=None, *, details="", directory=None):
    """stage 和 details 只传诊断字段，异常对象单独传入。日志失败不能影响连接清理。"""
    try:
        if paths.readonly_role():
            return
        path = (directory or Path(paths.logs_dir())) / LOG_NAME
        if linked(path.parent) or linked(path):
            raise ValueError("分身日志路径是链接")
        path.parent.mkdir(parents=True, exist_ok=True)
        fields = [datetime.now().isoformat(sep=" ", timespec="milliseconds"), stage]
        # 不为了写日志提前加载配置，分身启动过程中也能使用。
        cfg = getattr(sys.modules.get("module.config"), "cfg", None)
        if getattr(cfg, "version", None):
            fields.append(f"M7A {cfg.version}")
        if sys.platform == "win32":
            fields.append(f"Windows {sys.getwindowsversion().build}")
            try:
                edition = platform.win32_edition()
            except OSError:
                edition = None
            if edition:
                fields.append(edition)
        if isinstance(error, BaseException):
            fields.append(_exception_info(error))
        if details:
            fields.append(details)
        entry = (" | ".join(fields) + "\n").encode("utf-8", errors="replace")
        # 只保留一个轮转文件，两个文件都沿用既有的 *.log 过期清理规则。
        if path.exists() and path.stat().st_size + len(entry) > MAX_BYTES:
            path.replace(path.with_suffix(".1.log"))
        with path.open("ab", buffering=0) as stream:
            stream.write(entry)
    except Exception as exc:
        logging.getLogger(__name__).warning("无法写入桌面分身错误日志（%s）", type(exc).__name__)
