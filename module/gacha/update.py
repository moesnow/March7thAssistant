"""Fetch into a private snapshot and publish only after every pool succeeded."""
from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import sys

from module.gacha.fetch import WarpClient
from module.gacha.pools import POOLS
from module.gacha.records import WarpImportError, normalize, plan_account, publish, read_bytes
from module.localization import tr

_log = logging.getLogger("March7thAssistant")
_AUTH_RETRY_RETCODES = (-101, -100)


@dataclass(frozen=True, slots=True)
class UpdateResult:
    success: bool
    uid: str | None
    added: dict[str, int]
    reason: str = ""
    link: str | None = field(default=None, repr=False)


def unavailable_reason():
    if sys.platform == "android" or hasattr(sys, "getandroidapilevel"):
        return tr("当前运行模式不支持更新抽卡记录，请改用文件导入。")
    return ""


def update_records(store, mode="normal", progress=None):
    uid = original = None
    old_ids = set()

    def load_uid(value):
        nonlocal uid, original
        uid = value
        target = store.path(uid)
        with store.reading():
            store.check_legacy((uid,))
            original = read_bytes(target)
        if original is None:
            return None
        data = normalize(json.loads(original))
        if data["info"]["uid"] != uid:
            raise WarpImportError(tr("文件名中的 UID 与记录中的 UID 不一致。"))
        data["list"].sort(key=lambda r: int(r["id"]))
        old_ids.update(r["id"] for r in data["list"])
        return data

    try:
        store.writable()
        if reason := unavailable_reason():
            return UpdateResult(False, None, {}, reason)
        if mode not in ("normal", "full"):
            raise ValueError(tr("未知的更新方式。"))
        from module.config import cfg
        from module.config.platform import get_control_backend
        from utils import paths

        backend = get_control_backend(cfg)
        browser_profile = None
        if backend == "cloud":
            browser = getattr(cfg, "browser_type", None)
            if browser not in ("integrated", "chrome", "edge"):
                return UpdateResult(False, None, {}, tr("当前云游戏浏览器不支持更新抽卡记录，请改用文件导入。"))
            if not getattr(cfg, "browser_persistent_enable", False):
                return UpdateResult(False, None, {}, tr("请开启“保存浏览器数据”，再重新启动云游戏并打开跃迁记录。"))
            # 自定义启动参数在默认参数之后生效，不能把留在 Default 的旧记录当作当前来源。
            for arg in cfg.browser_launch_argument:
                flag, _, value = arg.lstrip("-").partition("=")
                if flag in ("user-data-dir", "disk-cache-dir", "incognito", "inprivate", "guest") or (
                        flag == "profile-directory" and value != "Default"):
                    return UpdateResult(False, None, {}, tr("当前浏览器启动参数可能改变云游戏缓存位置，请改用文件导入。"))
            # 与 CloudGameController 启动时使用的配置目录一致，包括旧版数据布局。
            browser_profile = Path(paths.browser_profile_dir(paths.browser_install_dir())) / browser.capitalize()
        elif backend != "local":
            return UpdateResult(False, None, {}, tr("当前运行模式不支持更新抽卡记录，请改用文件导入。"))

        client = WarpClient(progress=progress, load_uid=load_uid, browser_profile=browser_profile)
        url = client.get_url()
        if not url:
            if backend == "cloud":
                return UpdateResult(False, None, {}, tr("当前云游戏浏览器中没有跃迁记录，请在云游戏中打开跃迁记录后重试。"))
            if client.wine_prefix:
                return UpdateResult(False, None, {}, tr("未在指定的 Wine 环境中找到跃迁记录。请检查 WINEPREFIX，并在该环境中打开跃迁记录后重试。"))
            return UpdateResult(False, None, {}, tr("未找到URL") + " · " + tr("请确认是否已打开游戏抽卡记录"))
        candidates = client.candidate_urls_for(url)
        auth_error = None
        fetched = False
        for index, candidate_url in enumerate(candidates):
            if index > 0:
                _log.info(
                    "[gacha] 首选缓存鉴权失效(retcode=%s)，尝试回退候选 %d/%d (%s)",
                    client.last_retcode, index + 1, len(candidates), client.candidate_summary(index),
                )
                client.reset_for_retry()
            if client.fetch_data(*client.remove_query_params(candidate_url), type=mode):
                fetched = True
                break
            if client.has_succeeded_request or client.last_retcode not in _AUTH_RETRY_RETCODES:
                auth_error = None
                break
            if auth_error is None:
                auth_error = client.error
        if not fetched:
            if auth_error and client.wine_prefix:
                auth_error += " · " + tr("请确认 WINEPREFIX 指向正确的 Wine 环境，或改用文件导入。")
            return UpdateResult(False, uid, {}, auth_error or client.error or tr("请求出错"))
        if uid is None:
            return UpdateResult(False, None, {}, tr("游戏未返回含 UID 的抽卡记录。"))
        # Saved rows may lack optional fields or use unknown pools; every row fetched from
        # the game just now (incremental or full refresh) must pass strict validation.
        normalize({"info": client.info, "list": client.fetched}, complete=True)
        data = normalize(client.export_data())
        plan = plan_account(data, store.path(uid), original, "replace")
        added = dict.fromkeys(POOLS, 0)
        for row in plan.data["list"]:
            if row["id"] not in old_ids and row["gacha_type"] in added:
                added[row["gacha_type"]] += 1
        with store.locked():
            store.check_legacy((uid,))
            publish(plan, backup=False)
        return UpdateResult(True, uid, added, link=client.warplink)
    except (KeyError, TypeError, IndexError):
        return UpdateResult(False, uid, {}, tr("游戏返回的抽卡记录不完整，请重新打开跃迁记录后重试。"))
    except Exception as exc:
        return UpdateResult(False, uid, {}, str(exc) or tr("请求出错"))
