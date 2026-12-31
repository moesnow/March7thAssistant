"""网易登录态的本机存储与迁移。此模块不启动浏览器，也不记录凭据。"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile

from module.localization import tr
from utils import paths
from utils.data_files import data_lock


ORIGIN = "https://cg.163.com"
MAX_STATE_BYTES = 5 * 1024 * 1024


def profile_dir():
    return Path(paths.data_dir()) / "netease_cloud"


def state_path():
    return profile_dir() / "state.json"


@contextmanager
def session_lock(directory=None):
    """浏览器、登录准备和导入共用的跨进程锁，进程退出后由系统释放。"""
    directory = Path(directory) if directory is not None else profile_dir()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with data_lock(directory, timeout=0, name=".netease.lock"):
            yield
    except TimeoutError:
        raise ValueError(tr("网易浏览器正在使用中，请先结束任务或关闭登录准备窗口")) from None


def filtered_state(state):
    """只保留适用于云游戏站点的 cookie 和该站点的本地存储；拒绝缺少 token 的状态。"""
    try:
        origins = state["origins"]
        entries = next(o["localStorage"] for o in origins if o["origin"] == ORIGIN)
        local = [{"name": e["name"], "value": e["value"]} for e in entries
                 if isinstance(e["name"], str) and isinstance(e["value"], str)]
        if not any(e["name"] == "NCG-token" and e["value"] for e in local):
            raise ValueError
        cookies = []
        for cookie in state.get("cookies", []):
            domain = cookie.get("domain", "").lstrip(".")
            if domain in ("163.com", "cg.163.com"):
                item = {k: v for k, v in cookie.items() if k in {
                    "name", "value", "domain", "path", "secure", "httpOnly", "sameSite", "expires"}}
                if item.get("expires", 0) <= 0:
                    item.pop("expires", None)
                cookies.append(item)
        return {"cookies": cookies, "origins": [{"origin": ORIGIN, "localStorage": local}]}
    except (KeyError, TypeError, AttributeError, StopIteration, ValueError):
        raise ValueError(tr("登录态格式无效或缺少网易登录信息，请重新登录后导出")) from None


def read_state(source):
    try:
        with Path(source).expanduser().open("rb") as stream:
            data = stream.read(MAX_STATE_BYTES + 1)
        if len(data) > MAX_STATE_BYTES:
            raise ValueError
        return filtered_state(json.loads(data))
    except (OSError, UnicodeError, ValueError):
        # 不把原始 JSON、token 或文件正文带到日志/界面。
        raise ValueError(tr("无法读取网易登录态，请选择有效的 state.json 或重新登录")) from None


def write_state(target, state):
    state = filtered_state(state)
    target = Path(target).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=".netease-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(state, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def import_state(source):
    state = read_state(source)
    with session_lock():
        write_state(state_path(), state)


def export_state(target, source=None):
    """仅导出经过筛选的状态，不复制浏览器目录。"""
    write_state(target, read_state(source or state_path()))
