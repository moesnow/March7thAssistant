"""Portable configuration backups, transactional restore/import and sanitized support bundles."""
import io
import json
import logging
import os
from pathlib import Path
import re
import shutil
import tempfile
from types import SimpleNamespace
from urllib.parse import quote
import zipfile
from dataclasses import dataclass
from typing import Callable

from ruamel.yaml import YAML, YAMLError

from module.localization import tr
from module.accounts.reasons import REASONS as ACCOUNT_REASONS
from module.overview.plan import STEP_NAMES
from module.settings_registry import SETTINGS, Scope
from utils import paths, runs
from utils.desktop_twin_diagnostics import LOG_NAME as TWIN_LOG_NAME
from utils.privacy import scrub_text
from utils.tasks import AVAILABLE_TASKS, CLI_ONLY_TASKS
from utils.gacha_transaction import PENDING, recover_import
from utils.data_files import (BACKUP_FORMAT, DIAGNOSTIC_FORMAT, atomic_json, critical_items, data_lock, file_hash, linked, members_of,
                              digest, install_stream as _install_file, stamp, walk_files, write_zip)

RESTORE_RECORD = paths.RESTORE_RECORD


class TaskRunningError(RuntimeError):
    pass


class RecoveryPendingError(RuntimeError):
    pass


def _check_idle(layout):
    if runs.live_run_in(layout.path(paths.LOGS) / "runs"):
        raise TaskRunningError("请先停止正在运行的任务")


def _managed(name):
    parts = name.split("/")
    for part in parts:
        if (not part or part in (".", "..") or part.endswith((" ", ".")) or
                re.search(r'[\\:<>"|?*\x00-\x1f]', part) or
                re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?", part, re.I)):
            return False
    return (name in paths.CRITICAL and name not in ("accounts", "workflows") or
            paths.is_uid_member(name) or paths.is_extra_backup(name) or parts[0] in ("accounts", "workflows") and len(parts) > 1 or
            len(parts) == 3 and parts[0] == "external" and parts[2] in paths.EXTERNAL.get(parts[1], ()))


def _target(layout, name, tools):
    if not _managed(name):
        raise ValueError(tr("备份中有无法恢复的项目：{name}").format(name=name))
    first, _, rest = name.partition("/")
    base = layout.root
    if first in ("accounts", "workflows"):
        p = layout.path(first) / rest
    elif layout.mode == "legacy" and first == "external":
        kind, filename = rest.split("/")
        base = tools[kind]
        p = base / filename
    else:
        p = layout.path(name)
    if p.exists() and not p.is_file():
        raise ValueError(tr("文件名与现有目录冲突：{path}").format(path=p))
    for child in (p, *p.parents):
        if child == base:
            break
        if linked(child):
            raise ValueError(tr("数据目录中包含链接：{path}").format(path=child))
    return p


def _tool_dirs(layout, original=None):
    if layout.mode != "legacy":
        return {}
    file = layout.path(paths.CONFIG)
    try:
        raw = original
        if raw is None:
            raw = file.read_bytes() if file.is_file() else b""
        config = YAML(typ="safe").load(raw)
    except (YAMLError, UnicodeError):
        config = {}
    if not isinstance(config, dict):
        config = {}
    return {kind: (layout.install / (config.get(kind + "_path") or default)).resolve()
            for kind, default in paths.TOOL_DIRS.items()}


def _items(layout, tools=None, *, confined=False):
    items = critical_items(layout, external=True)
    for kind, directory in (_tool_dirs(layout) if tools is None else tools).items():
        if confined and not directory.is_relative_to(layout.install.resolve()):
            continue
        for name in paths.EXTERNAL[kind]:
            file = directory / name
            if file.is_file():
                items[f"external/{kind}/{name}"] = file
    return items


def _safe_output(layout, destination):
    destination = Path(destination).resolve()
    for member in ("accounts", "workflows"):
        if destination.is_relative_to(layout.path(member).resolve()):
            raise ValueError(tr("请选择数据文件以外的位置保存压缩包"))
    if destination.suffix.lower() != ".zip":
        raise ValueError(tr("请选择 ZIP 文件"))
    return destination


def backup_size(current=None):
    """Uncompressed bytes included in a configuration backup."""
    return sum(p.stat().st_size for _, p in members_of(_items(current or paths.layout())))


def backup(destination):
    current = paths.layout()
    with data_lock(current.storage):
        recover_import(current)
        write_zip(_safe_output(current, destination), _items(current))


def _extract(archive, stage):
    seen = set()
    with zipfile.ZipFile(archive) as source:
        if source.comment == DIAGNOSTIC_FORMAT:
            raise ValueError(tr("请选择备份文件，排查包仅用于分享。"))
        for entry in source.infolist():
            if entry.is_dir():
                continue
            name = entry.filename
            if not _managed(name) or name.casefold() in seen:
                raise ValueError(tr("备份中包含无效或重复的文件：{name}").format(name=name))
            seen.add(name.casefold())
            file = stage / name
            file.parent.mkdir(parents=True, exist_ok=True)
            with source.open(entry) as src, file.open("xb") as dst:
                shutil.copyfileobj(src, dst)
        return source.comment == BACKUP_FORMAT


def _import(folder, stage):
    source = paths.select(folder)
    if not (folder / paths.USERDATA / paths.CONFIG).is_file():
        if folder.name == paths.USERDATA or any((folder / key).is_dir()
                for key in ("accounts", "workflows", "gacha", "exports", "external")):
            source = paths.Layout(folder, folder, "userdata")
        elif not source.root.is_dir() or (folder / paths.LEGACY_GACHA).is_dir():
            source = paths.Layout(folder, folder, "legacy")
    if (source.path(paths.GACHA) / PENDING).exists():
        raise ValueError(tr("所选目录的抽卡导入尚未完成，请先在原安装中打开抽卡页。"))
    items = _items(source, confined=True)
    for name, file in members_of(items, include_legacy_passwords=True):
        if not _managed(name):
            raise ValueError(tr("无法导入文件：{name}").format(name=name))
        out = stage / name
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, out)
        if file_hash(out) != file_hash(file):
            raise ValueError(tr("导入期间文件发生了变化：{name}").format(name=name))


def _undo(current, journal):
    archive = current.storage / "backup" / Path(journal["archive"]).name
    with zipfile.ZipFile(archive) as source:
        previous = set(source.namelist())
        tools = _tool_dirs(current, source.read(paths.CONFIG) if paths.CONFIG in previous else b"")
        for name in reversed(journal["started"]):
            target = _target(current, name, tools)
            if name in previous:
                with source.open(name) as stream:
                    if target.is_file() and file_hash(target) == digest(stream):
                        continue
                with source.open(name) as stream:
                    _install_file(target, stream)
                with source.open(name) as stream:
                    if file_hash(target) != digest(stream):
                        raise ValueError(tr("恢复校验失败：{name}").format(name=name))
            else:
                target.unlink(missing_ok=True)
            for parent in list(target.parents)[:journal.get('parents', {}).get(name, 0)]:
                if not (parent.is_relative_to(current.root) or any(parent.is_relative_to(d) for d in tools.values())):
                    break
                if parent.is_dir() and not any(parent.iterdir()):
                    parent.rmdir()
    (current.storage / "backup" / RESTORE_RECORD).unlink()


def _recover_locked(current, record):
    journal = json.loads(record.read_text(encoding="utf-8"))
    original = (paths.Layout(current.install, current.install, "legacy") if journal["legacy"]
                else paths.Layout(current.install, current.storage, "userdata"))
    _check_idle(original)
    _undo(original, journal)


def recover(current):
    record = current.storage / "backup" / RESTORE_RECORD
    if record.is_file():
        with data_lock(current.storage):
            if record.is_file():
                _recover_locked(current, record)


def _restore(source, importing):
    current = paths.layout()
    _check_idle(current)
    directory = current.storage / "backup"
    with data_lock(current.storage):
        _check_idle(current)
        recover_import(current)
        record = directory / RESTORE_RECORD
        if record.exists():
            from utils.data_migration import automatic_migration_allowed
            if automatic_migration_allowed():
                raise RuntimeError(tr("上次还原尚未完成，请重启小助手后重试"))
            # On these platforms only the user's restore/import action may finish the previous undo.
            _recover_locked(current, record)
        archive = directory / (("导入前_" if importing else "恢复前_") + stamp() + ".zip")
        tools = _tool_dirs(current)
        items = _items(current, tools)
        write_zip(archive, items)
        with tempfile.TemporaryDirectory(prefix=".restore-", dir=current.storage) as temp:
            stage = Path(temp)
            empty_snapshot = False
            if importing:
                _import(source, stage)
            else:
                empty_snapshot = _extract(source, stage)
            incoming = {p.relative_to(stage).as_posix(): p for p in walk_files(stage)}
            if not incoming and not empty_snapshot:
                raise ValueError(tr("没有找到可以恢复的数据文件"))
            if paths.CONFIG in incoming and not isinstance(YAML(typ="safe").load(incoming[paths.CONFIG]), dict):
                raise ValueError(tr("备份中的设置文件无效"))
            previous = dict(members_of(items))
            # Old .acc files are outside backups. Preserve an existing local copy on conflict.
            incoming = {name: file for name, file in incoming.items() if not (
                name.startswith("accounts/") and name.lower().endswith(".acc") and _target(current, name, tools).exists())}
            # Preserve the current on-disk spelling on case-insensitive filesystems, including for undo.
            spellings = {os.path.normcase(name): name for name in previous}
            incoming = {spellings.get(os.path.normcase(name), name): file for name, file in incoming.items()}
            names = set(incoming) if importing else set(incoming) | set(previous)
            journal = {"archive": archive.name, "legacy": current.mode == "legacy", "started": [], "parents": {}}
            _check_idle(current)
            try:
                for name in sorted(names, key=lambda n: (n == paths.CONFIG, n)):
                    target = _target(current, name, tools)
                    file = incoming.get(name)
                    if file and target.is_file() and file_hash(target) == file_hash(file):
                        continue
                    missing = 0
                    for parent in target.parents:
                        if parent.exists():
                            break
                        missing += 1
                    journal["parents"][name] = missing
                    journal["started"].append(name)
                    atomic_json(record, journal)
                    if file:
                        with file.open("rb") as stream:
                            _install_file(target, stream)
                        if file_hash(target) != file_hash(file):
                            raise ValueError(tr("恢复校验失败：{name}").format(name=name))
                    else:
                        target.unlink()
                record.unlink(missing_ok=True)
            except Exception:
                if record.is_file():
                    try:
                        _undo(current, journal)
                    except Exception as recovery_error:
                        raise RecoveryPendingError(f"{recovery_error}\n{archive}") from recovery_error
                raise
        return archive


def restore(archive):
    return _restore(Path(archive).resolve(), False)


def import_folder(folder):
    return _restore(Path(folder).resolve(), True)


_SECRET = {key.casefold() for setting in SETTINGS for key in setting.keys if setting.key_scope(key) == Scope.SECRET}
_KEY = re.compile(r"token|password|passwd|secret|cookie|(?<!hot)key|webhook|authorization|login_hint|"
                  r"(^|_)(uid|aid|account|user|username|email|phone|serial|telemetry_id|proxy|proxies|"
                  r"nickname|trailblazer_name|user_id|userid|group_id|openid|device_id|target_id|path|"
                  r"session_id|account_name|adb_service_jar|pwd)$|^name$|"
                  r"^notify_.*(id|qq|user|host|server|endpoint|url|to|from|sign|content|data|copy|headers)$", re.I)
_MASK = "***"
_CODE_FIELDS = {"redemption_code", "already_used_codes"}
_CODE_SUMMARY = re.compile(r"成功使用了(\d{1,6})个兑换码[:：]\s*$")
_CONFIG_KEYS = {key for setting in SETTINGS for key in setting.keys} | _CODE_FIELDS
_DIAGNOSTIC_LOGS = (TWIN_LOG_NAME, paths.CRASH_LOG, paths.CONFIG_DIAG_LOG)
# 旧版部分任务只在本次日志中登记截图。只接受保存函数产生的文件名和明确的成功消息。
_SAVED_SCREENSHOT = re.compile(
    r"^(?:\d{4}-\d\d-\d\d \d\d:\d\d:\d\d[,.]\d+\s*\|\s*INFO\s*\|\s*)?"
    r"错误截图已保存[:：]\s*((?:.+[\\/])?error_\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.png)\s*$")
_TASK_IDS = set(AVAILABLE_TASKS) | set(CLI_ONLY_TASKS) | set(STEP_NAMES) | {"workflow"}
_ENUMS = {
    **dict.fromkeys(("id", "task", "current_step", "retry_step", "screenshot_step", "step"), _TASK_IDS),
    "kind": {"step", "exception", "recovery", "task"},
    "status": {"running", "waiting", "success", "failed", "partial", "skipped", "stopped", "interrupted",
               "timeout", "blocked", "aborted"},
    "reason": set(ACCOUNT_REASONS) | {"invalid_game_connection", "unsupported_backend", "data_busy",
                                    "cloud_game_paid_time_exhausted"},
    "invoker": {"cli", "gui", "entry", "docker", "non_interactive", runs.INVOKER_DESKTOP_TWIN},
    "trigger": {"manual", "startup", "scheduled", "ai"},
    "phase": {"prepare", "launch", "execute", "finish"},
    "lock": {"acquired", "forced", "parent", "busy", "unavailable"},
    "login_required": {"local", "cloud"},
}
# 自检设备的型号缺失时旧版会再输出一次序列号。保留正常的型号和 Android 版本。
_ADB_SERIAL = re.compile(
    r"(ADB\s*(?:设备|裝置|device|デバイス|기기)(?:\s*[:：]\s*|\s+))"
    r"([^\s·]+?)(?=\s*·|\s+的状态|\s+的狀態|\s+の状態|\s*의 상태|\s+(?:is|state)\b)"
    r"(?:\s*·\s*\2(?=\s*·))?", re.I)
# 先识别原文中的凭据赋值。任务名恰好叫 password 时，不能让名称替换抹掉字段标记。
_IDENTITY_FIELD = (r"(?:account|账号|用户名|user(?:name)?|serial|session_id|auth|access_code|credential|"
                   r"passwd|pwd|login|device_id|user_id|account_name|邮箱|手机号)")
_SECRET_FIELD = "|".join(map(re.escape, _SECRET))
_RAW_TEXT = re.compile(
    r"OCR识别结果\s*[:：]|OCR文本已替换|替换细节\s*[:：]|兑换码|兑换结果检测超时|兌換碼|rede(?:em|mption) code|"
    r"\bbearer\s+|--account\b|(?:token|password|secret|cookie|key|webhook|authorization|login_hint|"
    rf"密钥|密码|令牌|验证码|{_SECRET_FIELD}|{_IDENTITY_FIELD})['\"]?\s*[:=：]", re.I)
_RDP_CODE = re.compile(r"\b((?:RDP |OnDisconnected=|OnFatalError=|ExtendedDisconnectReason=|hresult=|winerror=|errno=)-?\d+)\b")
_SENSITIVE_LINE = re.compile(_SECRET_FIELD +
                             r"|token|password|passwd|secret|cookie|key\b|webhook|authorization|bearer|"
                             rf"密钥|密码|令牌|验证码|login_hint|--account\b|{_IDENTITY_FIELD}['\"]?\s*[:=：]", re.I)
_PRIVATE = re.compile(r"""(?ix)
    (?:https?|socks[45]h?|ftp|wss?)://[^\s<>"']+ |
    (?<![\w.+*-])[\w.+*-]+@[\w.-]+\.[a-z]{2,} |
    (?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?![\d.]) |
    (?:[a-z]:[\\/]+(?:users|documents\ and\ settings)[\\/]+|/(?:users|home)/)[^\\/\r\n"']+(?:[\\/][^"'<>\r\n|]*[\\/])? |
    (?:[a-z]:[\\/]+|\\\\)[^"'<>\r\n|]*[\\/] |
    \b(?:uid|aid)['"]?\s*[:=：]\s*['"]?\d+ |
    (?<!\d)\d{1,4}[*•]{3,}\d{2,4}(?!\d) |
    (?<!\w)(?:gh[pousr]_\w{12,}|github_pat_\w{12,}|sk-[\w-]{12,})
""")


def _scrub_config(item, values, secret=False):
    if isinstance(item, dict):
        result = {}
        for key, value in item.items():
            label = str(key).casefold()
            if label in _CODE_FIELDS:
                _scrub_config(value, values, True)
                if isinstance(value, list):
                    values.update(code.removeprefix("global:") for code in value if isinstance(code, str))
                result[key] = [_MASK] * len(value) if isinstance(value, list) else _MASK
            elif label in ("args", "program") and isinstance(value, str) and re.fullmatch(r"[a-z_]+", value):
                # 内置任务名如 daily 不应被当成密钥，在所有日志和记录中一起抹掉。
                result[key] = _MASK
            else:
                private = label in _SECRET or label in ("args", "program") or _KEY.search(label)
                result[key] = _scrub_config(value, values, secret or private)
    elif isinstance(item, list):
        result = [_scrub_config(v, values, secret) for v in item]
    else:
        result = item
        if secret and item is not None and not isinstance(item, bool) and str(item):
            values.add(str(item))
    return _MASK if secret else result


def _scrub_values(value, scrub):
    if isinstance(value, dict):
        return {k if k in _CONFIG_KEYS else scrub(str(k)): _scrub_values(v, scrub) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_values(v, scrub) for v in value]
    if isinstance(value, str):
        # 备注、自定义通知等普通文本也可能含有未在配置中单独登记的凭据。
        text = scrub(value)
        return _MASK if _SENSITIVE_LINE.search(text) or _RAW_TEXT.search(value) else text
    if isinstance(value, bytes) or (isinstance(value, int) and scrub_text(str(value)) != str(value)):
        return _MASK
    return value


def _rotation_rows(record):
    rotation = record.get("rotation") if record else None
    rows = rotation.get("accounts") if isinstance(rotation, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _failed_rotation_child(parent_id, parent, read_record):
    """按父记录的执行顺序选择失败子任务，并校验反向关联。"""
    for row in reversed(_rotation_rows(parent)):
        outcome = row.get("status")
        if outcome not in ("failed", "partial", "timeout", "running"):
            continue
        child_id = row.get("run_id")
        child = read_record(child_id)
        if not child or child.get("parent_run_id") != parent_id:
            continue
        if outcome == "running" and child.get("status") != runs.STATUS_FAILED:
            continue
        return child_id, child
    return None


def _run_sources(directory, values, *, run_id=None):
    """按任务编号选取日志，绝不跟随记录里的 log_file 或 control_file。"""
    if linked(directory.parent) or linked(directory):
        raise ValueError(tr("运行日志路径是链接"))

    records = {}

    def read_record(rid):
        if not runs.is_valid_run_id(rid) or linked(directory / f"{rid}.json"):
            return None
        if rid not in records:
            record = runs.load_run(rid)
            records[rid] = record if record and record.get("run_id", rid) == rid else None
        return records[rid]

    if run_id is not None:
        record = read_record(run_id)
        reports = {run_id: record} if record else {}
        if record and (child := _failed_rotation_child(run_id, record, read_record)):
            reports[child[0]] = child[1]
        for record in reports.values():
            _collect_identities(record, values)
        return [directory / f"{rid}.log" for rid in reports], reports

    logs = {p.stem: p for p in directory.glob("*.log") if runs.is_valid_run_id(p.stem) and p.is_file()}
    sources, reports = {}, {}
    if logs:
        latest = max(logs)
        sources[latest] = logs[latest]
        record = read_record(latest)
        if record:
            _collect_identities(record, values)

    # 循环等待时会让出运行锁。后续任务可能已生成更新的日志，甚至先于循环结束而失败。
    # 分别选取最近有失败轮次的循环和最近整次失败的任务，按运行编号去重。
    run_ids = runs.list_run_ids()
    for rid in reversed(run_ids):
        record = read_record(rid)
        last_round = record.get("last_failed_round") if record else None
        if isinstance(last_round, dict) and last_round:
            reports[rid] = record
            if rid in logs:
                sources[rid] = logs[rid]
            break

    for rid in reversed(run_ids):
        record = read_record(rid)
        if not record or record.get("status") != runs.STATUS_FAILED:
            continue
        # 同一秒内的编号后缀是随机数。按父记录中的实际执行顺序选取失败子任务，
        # 双向校验后才允许关联，避免损坏的记录指向无关任务。
        parent_id = record.get("parent_run_id")
        parent = read_record(parent_id)
        parent_row = next((row for row in _rotation_rows(parent) if row.get("run_id") == rid), None)
        if parent_row is None:
            parent_id, parent = rid, record
        elif parent_row.get("status") in ("stopped", "skipped", "success"):
            # 用户在结束前手动跳过或停止时，子进程可能已经写下了失败状态。
            continue
        reports[parent_id] = parent
        # 父进程判定的超时、崩溃可能对应仍为 running 或已经 stopped 的子记录。
        if child := _failed_rotation_child(parent_id, parent, read_record):
            rid, record = child
        reports[rid] = record
        if rid in logs:
            sources[rid] = logs[rid]
        break
    for record in reports.values():
        _collect_identities(record, values)
    return list(sources.values()), reports


def _collect_identities(record, values):
    # 账号可能已从账号页删除，仍需清理旧记录中的身份和自定义名称。
    rotation = record.get("rotation")
    rows = rotation.get("accounts") if isinstance(rotation, dict) else None
    for item in [record, record.get("account"), *(rows if isinstance(rows, list) else [])]:
        if isinstance(item, dict):
            for key in ("uid", "name", "login_hint", "workflow", "display_name"):
                if isinstance(item.get(key), (str, int)) and item[key]:
                    values.add(str(item[key]))


def _safe_line(line, scrub, *, twin=False):
    if _RAW_TEXT.search(line):
        return _MASK
    if twin and not line.startswith((" ", "\t")):
        # 仅允许日志器定义的数字错误码跳过同名账号/任务名称替换，说明文字照常脱敏。
        clean = "".join(part if i % 2 else scrub(part) for i, part in enumerate(_RDP_CODE.split(line)))
    else:
        clean = scrub(line)
    return _MASK if _SENSITIVE_LINE.search(clean) else clean


def _safe_lines(lines, scrub, *, base=None):
    # 旧版兑换成功汇总会按行打印每个码，过滤通知时也会回显整段内容。
    codes_left = 0
    for line in lines:
        if match := _CODE_SUMMARY.search(line):
            codes_left = int(match[1])
            clean = f"成功使用了{codes_left}个兑换码"
        elif codes_left and line.strip():
            codes_left -= 1
            clean = _MASK
        elif base in (paths.CRASH_LOG, paths.CONFIG_DIAG_LOG) and line.startswith(("    ", "\t")):
            # YAML 解析器和 Python 回溯可能在下一行回显配置原文或源代码。
            clean = _MASK
        else:
            clean = _safe_line(line.rstrip("\n"), scrub, twin=base == TWIN_LOG_NAME)
        yield clean + ("\n" if line.endswith("\n") else "")


def _failure_report(record, scrub):
    # 只保留排障所需的字段。启动参数、完整路径、账号信息和任意插件数据不进包。
    def select(row, keys):
        result = {}
        for key in keys:
            if key not in row:
                continue
            value = row[key]
            if isinstance(value, str):
                if value in _ENUMS.get(key, ()) or (key in ("run_id", "parent_run_id") and runs.is_valid_run_id(value)):
                    result[key] = value
                else:
                    result[key] = "".join(_safe_lines(value.splitlines(keepends=True), scrub))
            elif value is None or isinstance(value, (bool, int, float)):
                result[key] = value
        return result

    def frames(row, report):
        if isinstance(row.get("frames"), list):
            report["frames"] = [select(frame, ("step", "time", "error", "kind"))
                                for frame in row["frames"] if isinstance(frame, dict)]

    report = select(record, ("schema", "status", "task", "invoker", "trigger", "version", "phase",
                             "started_at", "ended_at", "exit_code", "reason", "error", "current_step",
                             "retry_step", "parent_run_id", "lock", "login_required", "screenshot_step"))
    if isinstance(record.get("plan"), list):
        report["plan"] = [key for key in record["plan"] if isinstance(key, str) and key in _TASK_IDS]
    if isinstance(record.get("last_failed_round"), dict):
        report["last_failed_round"] = select(record["last_failed_round"], ("reason", "error", "screenshot_step"))
        frames(record["last_failed_round"], report["last_failed_round"])
    frames(record, report)
    if isinstance(record.get("steps"), list):
        report["steps"] = [select(step, ("id", "status", "seconds", "ended_at", "reason", "error"))
                           for step in record["steps"] if isinstance(step, dict)]
    rotation = record.get("rotation")
    if isinstance(rotation, dict) and isinstance(rotation.get("accounts"), list):
        report["rotation"] = {"accounts": [
            select(row, ("run_id", "status", "reason", "started_at", "ended_at"))
            for row in rotation["accounts"] if isinstance(row, dict)
        ]}
    return report


def _stage_log(source, stage, scrub, reports):
    if linked(source) or linked(source.parent):
        raise ValueError(tr("运行日志路径是链接"))
    try:
        src = source.open(encoding="utf-8", errors="replace")
    except OSError as exc:
        # 清理和轮转可能恰好移走日志。其他文件仍可用于排查。
        logging.getLogger(__name__).warning("排查包跳过无法读取的 %s（%s）", source.name, type(exc).__name__)
        return None
    safe_log = stage / source.name
    base = source.name.replace(".1.log", ".log")
    record = reports.get(source.stem)
    legacy = (record and record.get("status") == runs.STATUS_FAILED and not record.get("screenshot")
              and not record.get("rotation") and not record.get("last_failed_round"))
    saved = set()

    def raw_lines():
        for line in src:
            if legacy and (match := _SAVED_SCREENSHOT.match(line)):
                saved.add(match[1])
            yield line

    with src, safe_log.open("w", encoding="utf-8") as dst:
        dst.writelines(_safe_lines(raw_lines(), scrub, base=base))
    if len(saved) == 1:
        # 不猜测多个候选的归属，也不扫描整个截图目录。路径仍须通过导出时的安全检查。
        reports[source.stem] = dict(record, screenshot=saved.pop())
    return safe_log


def _stage_failure(rid, record, current, stage, items, scrub, layout=None):
    failure = _failure_report(record, scrub)
    failure["run_id"] = rid
    failure["log_file"] = f"{rid}.log" if f"{rid}.log" in items else None
    exported = {}

    def attach(row, report, filename):
        report["screenshot"] = None
        if not row.get("screenshot"):
            return
        raw_path = row["screenshot"]
        if isinstance(raw_path, str) and raw_path in exported:
            report["screenshot"], report["screenshot_status"] = exported[raw_path]
            return
        from utils.diagnostic_screenshot import export_screenshot

        image = stage / filename
        directory = current.path(paths.LOGS) / paths.SCREENSHOTS
        legacy = current.install / paths.LOGS / paths.SCREENSHOTS
        context = dict(row)
        frames = row.get("frames")
        for frame in frames if isinstance(frames, list) else ():
            if isinstance(frame, dict) and frame.get("file") == raw_path:
                context["error"] = f"{row.get('error') or ''}\n{frame.get('error') or ''}"
                context["screenshot_step"] = frame.get("step") or row.get("screenshot_step")
        report["screenshot_status"] = export_screenshot(
            directory, row["screenshot"], image, scrub, record=context, legacy_directory=legacy, layout=layout)
        if report["screenshot_status"] in ("masked", "pixelated"):
            items[image.name] = image
            report["screenshot"] = image.name
        if isinstance(raw_path, str):
            exported[raw_path] = report["screenshot"], report["screenshot_status"]

    def attach_frames(row, report, prefix):
        frames = row.get("frames")
        if not isinstance(frames, list):
            return
        for index, (frame, clean) in enumerate(zip((f for f in frames if isinstance(f, dict)), report["frames"]), 1):
            clean["screenshot_status"] = "unavailable"
            context = dict(row, screenshot=frame.get("file"), screenshot_step=frame.get("step"),
                           error=frame.get("error") or row.get("error"))
            attach(context, clean, f"{prefix}.frame-{index}.png")

    failure["screenshot"] = None
    if record.get("status") == runs.STATUS_FAILED:
        attach(record, failure, f"{rid}.png")
    attach_frames(record, failure, rid)
    if "last_failed_round" in failure:
        attach(record["last_failed_round"], failure["last_failed_round"], f"{rid}.last-failed-round.png")
        attach_frames(record["last_failed_round"], failure["last_failed_round"], f"{rid}.last-failed-round")
    report = stage / f"{rid}.json"
    report.write_text(json.dumps(failure, ensure_ascii=False, indent=2), encoding="utf-8")
    items[report.name] = report
    return sum(status == "unavailable" for _, status in exported.values())


@dataclass
class DiagnosticContext:
    current: paths.Layout
    settings: dict
    scrub: Callable[[str], str]
    summary: list
    sources: list
    reports: dict
    # 配置里的界面版面（pc_1080 / touch_720），截图按它遮；读不到配置时为 None。
    layout: str | None = None


def diagnostic_context(*, run_id=None):
    """排查包与问题上报共用配置、历史身份及逐行脱敏规则。"""
    current = paths.layout()
    config_file = current.path(paths.CONFIG)
    try:
        config = YAML(typ="safe").load(config_file) if config_file.is_file() and not linked(config_file) else {}
    except (OSError, YAMLError, UnicodeError):
        # 损坏的配置本身也可能是排查原因，不能导出原文或阻止收集诊断日志。
        config = {"config_unreadable": True}
    if not isinstance(config, dict):
        config = {"config_unreadable": True}
    values = set()
    logs_dir = current.path(paths.LOGS)
    sources, reports = _run_sources(logs_dir / "runs", values, run_id=run_id)
    from module.accounts.store import AccountStore
    store = AccountStore(current.path("accounts"), storage=current.storage)
    summary = []
    try:
        for row in store.index()["accounts"]:
            values.update((row["uid"], row["name"], row.get("login_hint") or ""))
            state = store.read(row["uid"], "state.yaml")
            _scrub_config({"already_used_codes": state.get("already_used_codes")}, values)
            login = state.get("login_status")
            summary.append({"server": row["server"], "login": login if login in ("ready", "expired") else "unknown"})
    except (OSError, ValueError):
        summary = []
    clean = _scrub_config(config, values)
    patterns = {v for value in values for v in (value, *value.splitlines(), quote(value, safe=""),
                                                 json.dumps(value)[1:-1]) if v}
    literals = [re.escape(v) if len(v) > 2 else r"(?<!\w)" + re.escape(v) + r"(?!\w)"
                for v in sorted(patterns, key=len, reverse=True)]
    known = re.compile("|".join(literals)) if literals else None

    def scrub(text):
        text = _ADB_SERIAL.sub(r"\1***", text)
        text = known.sub(_MASK, text) if known else text
        return scrub_text(_PRIVATE.sub(_MASK, text))

    clean = _scrub_values(clean, scrub)
    layout = None
    if "config_unreadable" not in config:
        from module.connection_values import configured_profile
        layout = configured_profile(SimpleNamespace(**{k: v for k, v in config.items() if isinstance(k, str)}))
    return DiagnosticContext(current, clean, scrub, summary, sources, reports, layout)


def diagnostics(destination) -> int:
    """写入排查包，返回记录中有引用但未能导出的截图数。"""
    current = paths.layout()
    destination = _safe_output(current, destination)
    context = diagnostic_context()
    clean, scrub, summary = context.settings, context.scrub, context.summary
    sources, reports = context.sources, context.reports
    logs_dir = current.path(paths.LOGS)
    with tempfile.TemporaryDirectory(dir=current.storage if current.storage.is_dir() else None) as temp:
        stage = Path(temp)
        output = io.StringIO()
        YAML(typ="safe").dump(clean, output)
        config_file = stage / paths.CONFIG
        config_file.write_text(output.getvalue(), encoding="utf-8")
        items = {paths.CONFIG: config_file}
        if summary:
            report = stage / "accounts-summary.json"
            report.write_text(json.dumps({"count": len(summary), "accounts": summary}, ensure_ascii=True), encoding="utf-8")
            items[report.name] = report
        for name in _DIAGNOSTIC_LOGS:
            log = logs_dir / name
            sources.extend(file for file in (log, log.with_suffix(".1.log")) if file.is_file())
        for source in sources:
            safe_log = _stage_log(source, stage, scrub, reports)
            if safe_log:
                items[source.name] = safe_log
        skipped = 0
        for rid, record in reports.items():
            skipped += _stage_failure(rid, record, current, stage, items, scrub, context.layout)
        write_zip(destination, items, kind=DIAGNOSTIC_FORMAT)
        return skipped
