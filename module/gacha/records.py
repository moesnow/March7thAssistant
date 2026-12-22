from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile

from module.gacha.pools import POOLS
from module.localization import tr


class WarpImportError(ValueError):
    pass


# Imported and saved files may omit these fields (or store null/empty/non-standard values).
# Missing values normalize to empty strings so imports stay usable and later merges or game
# updates can fill them in. Only rows freshly fetched from the game (complete=True) stay strict.
OPTIONAL_FIELDS = ('name', 'item_type', 'rank_type', 'time')
_GAME_TIMEZONES = ('-5', '0', '1', '8', '9')
_TIME_FORMATS = (
    '%Y-%m-%d %H:%M:%S',
    '%Y/%m/%d %H:%M:%S',
    '%Y-%m-%d %H:%M',
    '%Y/%m/%d %H:%M',
    '%Y-%m-%d',
    '%Y/%m/%d',
)


def _missing(record, key):
    # Name the field so that a screenshot of the message is enough to find the record.
    return WarpImportError(tr('抽卡记录缺少有效 ID 或必要字段。') + f" ({key}, id={record.get('id')})")


def _normalize_digits(value, *, complete):
    if isinstance(value, bool) or value is None:
        return ''
    text = str(value) if complete else str(value).strip()
    return text if text.isascii() and text.isdigit() else ''


def _normalize_timezone(zone, *, complete):
    if complete:
        if isinstance(zone, bool) or str(zone) not in _GAME_TIMEZONES:
            raise WarpImportError(tr('抽卡记录时区无效，无法安全合并。'))
        return int(zone)
    if zone is None or isinstance(zone, bool):
        return None
    if isinstance(zone, int):
        return zone if -12 <= zone <= 14 else None
    if isinstance(zone, str):
        text = zone.strip()
        if not text:
            return None
        try:
            parsed = int(text)
        except ValueError:
            return None
        return parsed if -12 <= parsed <= 14 else None
    return None


def _normalize_time(value, record, *, complete):
    if complete:
        if not isinstance(value, str) or not value:
            raise _missing(record, 'time')
        try:
            timestamp = datetime.strptime(value, '%Y-%m-%d %H:%M:%S')
        except ValueError as exc:
            raise WarpImportError(tr('抽卡记录时间无效。')) from exc
        return value if len(value) == 19 else timestamp.isoformat(sep=' ')
    if not isinstance(value, str):
        return ''
    text = value.strip()
    if not text:
        return ''
    for fmt in _TIME_FORMATS:
        try:
            timestamp = datetime.strptime(text, fmt)
            return text if fmt == '%Y-%m-%d %H:%M:%S' and len(text) == 19 else timestamp.strftime('%Y-%m-%d %H:%M:%S')
        except ValueError:
            continue
    try:
        timestamp = datetime.fromisoformat(text.replace('Z', '+00:00').replace('z', '+00:00'))
    except ValueError:
        return ''
    return timestamp.strftime('%Y-%m-%d %H:%M:%S')


def normalize(data, *, allow_unknown_pools=None, complete=False):
    """Validate before touching disk; never silently select the first UIGF account.

    Imported and saved files (complete=False) stay lenient: optional fields, unknown pools,
    and missing locale/timezone metadata are accepted so user imports are not blocked.
    complete=True requires every field strictly, for rows freshly fetched from the game.
    """
    if allow_unknown_pools is None:
        allow_unknown_pools = not complete
    if not isinstance(data, dict):
        raise WarpImportError(tr('抽卡记录格式无效。'))
    data = deepcopy(data)
    if 'hkrpg' in data:
        raw_info = data.get('info')
        if raw_info is None and not complete:
            raw_info = {}
        if not isinstance(raw_info, dict):
            raise WarpImportError(tr('抽卡记录格式无效。'))
        accounts = data['hkrpg']
        if not isinstance(accounts, list) or len(accounts) != 1:
            raise WarpImportError(tr('仅支持单账号导入，请导出只包含一个星铁账号的文件。'))
        account = accounts[0]
        if not isinstance(account, dict):
            raise WarpImportError(tr('抽卡记录格式无效。'))
        data = {
            'info': dict(
                raw_info,
                uid=account.get('uid'),
                lang=account.get('lang'),
                region_time_zone=account.get('timezone'),
                srgf_version='v1.0',
            ),
            'list': account.get('list'),
        }
    elif not isinstance(data.get('info'), dict):
        raise WarpImportError(tr('抽卡记录格式无效。'))
    info, records = data['info'], data.get('list')
    uid = _normalize_digits(info.get('uid'), complete=complete)
    if not uid:
        raise WarpImportError(tr('文件缺少有效的账号 UID，无法安全导入。'))
    info['uid'] = uid
    if not isinstance(records, list):
        raise WarpImportError(tr('抽卡记录格式无效。'))
    lang = info.get('lang')
    if complete:
        if not isinstance(lang, str) or not lang:
            raise WarpImportError(tr('抽卡记录格式无效。'))
    else:
        info['lang'] = lang.strip() if isinstance(lang, str) else ''
    info['region_time_zone'] = _normalize_timezone(info.get('region_time_zone'), complete=complete)
    for record in records:
        if not isinstance(record, dict):
            raise WarpImportError(tr('抽卡记录格式无效。'))
        row_id = _normalize_digits(record.get('id'), complete=complete)
        if not row_id:
            raise _missing(record, 'id')
        record['id'] = row_id
        gacha_type = record.get('gacha_type')
        if allow_unknown_pools:
            if isinstance(gacha_type, bool) or gacha_type is None:
                raise _missing(record, 'gacha_type')
            if isinstance(gacha_type, int):
                pool_text = str(gacha_type)
            elif isinstance(gacha_type, str):
                pool_text = gacha_type.strip()
            else:
                raise _missing(record, 'gacha_type')
            if not pool_text:
                raise _missing(record, 'gacha_type')
            record['gacha_type'] = pool_text
        else:
            pool_text = _normalize_digits(gacha_type, complete=complete)
            if not pool_text:
                raise _missing(record, 'gacha_type')
            if pool_text not in POOLS:
                raise WarpImportError(tr('抽卡记录包含不支持的卡池或星级。'))
            record['gacha_type'] = pool_text
        rank = record.get('rank_type')
        if complete:
            rank_text = _normalize_digits(rank, complete=True)
            if not rank_text:
                raise _missing(record, 'rank_type')
            if rank_text not in ('3', '4', '5'):
                raise WarpImportError(tr('抽卡记录包含不支持的卡池或星级。'))
            record['rank_type'] = rank_text
        else:
            if isinstance(rank, bool) or rank is None:
                record['rank_type'] = ''
            else:
                rank_text = str(rank).strip()
                record['rank_type'] = rank_text if rank_text in ('3', '4', '5') else ''
        row_uid = record.get('uid')
        if row_uid is not None:
            if complete:
                if str(row_uid) != info['uid']:
                    raise WarpImportError(tr('记录中的账号与文件账号不一致，已停止导入。'))
            elif not isinstance(row_uid, bool):
                row_uid_text = str(row_uid).strip()
                if row_uid_text and row_uid_text != '0' and row_uid_text != info['uid']:
                    raise WarpImportError(tr('记录中的账号与文件账号不一致，已停止导入。'))
        for key in ('name', 'item_type'):
            value = record.get(key)
            if complete:
                if not isinstance(value, str) or not value:
                    raise _missing(record, key)
            elif isinstance(value, str):
                record[key] = value
            elif value is None or isinstance(value, (bool, dict, list)):
                record[key] = ''
            else:
                record[key] = str(value)
        record['time'] = _normalize_time(record.get('time'), record, complete=complete)
    return data


def _index(records):
    result = {}
    for record in records:
        old = result.get(record['id'])
        if old is not None:
            # Keep existing non-empty values; fill missing or empty fields from later rows.
            merged = dict(old)
            for key, value in record.items():
                if key not in merged or (merged[key] in (None, '') and value not in (None, '')):
                    merged[key] = value
            record = merged
        result[record['id']] = record
    return result


@dataclass
class ImportPlan:
    target: Path
    original: bytes | None
    data: dict
    incoming_count: int
    existing_count: int
    added_count: int
    duplicate_count: int
    mode: str = "merge"
    removed_count: int = 0
    existing_uid: str | None = None
    existing_unreadable: bool = False


def plan_account(incoming, target, original, mode="merge"):
    """Compare one normalized incoming account with a snapshot of the destination."""
    if mode not in ("merge", "replace"):
        raise ValueError("Unknown import mode")
    existing_unreadable = False
    try:
        existing = normalize(json.loads(original)) if original is not None else None
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        if mode == 'merge':
            raise WarpImportError(tr('现有记录无法读取，不能合并。请重新导入并选择替换现有记录。')) from exc
        existing = None
        existing_unreadable = True
    if existing is not None:
        if mode == 'merge' and existing['info']['uid'] != incoming['info']['uid']:
            raise WarpImportError(tr('账号不一致：现有 UID {existing}，导入 UID {incoming}。已停止导入，原记录未修改。').format(
                existing=existing['info']['uid'], incoming=incoming['info']['uid']))
    old = ({r['id']: r for r in existing['list']} if mode == 'replace' else _index(existing['list'])) if existing else {}
    new = _index(incoming['list'])
    merged = _index(list(old.values()) + list(new.values())) if mode == 'merge' else new
    data = deepcopy(existing if existing is not None and mode == 'merge' else incoming)
    if existing is not None and mode == 'merge':
        if not data['info'].get('lang') and incoming['info'].get('lang'):
            data['info']['lang'] = incoming['info']['lang']
        if data['info'].get('region_time_zone') is None and incoming['info'].get('region_time_zone') is not None:
            data['info']['region_time_zone'] = incoming['info']['region_time_zone']
    data['list'] = sorted(merged.values(), key=lambda r: int(r['id']))
    added = len(new.keys() - old.keys())
    return ImportPlan(target, original, data, len(incoming['list']), len(old), added,
                      len(incoming['list']) - added, mode,
                      len(old.keys() - new.keys()) if mode == 'replace' else 0,
                      existing['info']['uid'] if existing else None, existing_unreadable)


def unchanged(plan):
    current = plan.target.read_bytes() if plan.target.exists() else None
    if current != plan.original:
        raise WarpImportError(tr('确认期间本地记录发生变化，请重新导入。'))


def read_bytes(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


@contextmanager
def staged(plan):
    """Only publish this file after validation and the final snapshot check."""
    plan.target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=plan.target.parent, prefix=".warp-", suffix=".tmp",
                                     delete=False) as stream:
        temporary = Path(stream.name)
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(plan.data, stream, ensure_ascii=False, indent=4)
            stream.flush()
            os.fsync(stream.fileno())
        restored = json.loads(temporary.read_bytes())
        if restored != plan.data or normalize(restored) != restored:
            raise WarpImportError(tr("临时文件校验失败，原记录未修改。"))
        yield temporary
    finally:
        temporary.unlink(missing_ok=True)


def backup_bytes(target, original):
    if original is None:
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=target.name + ".", suffix=".bak",
                                     delete=False) as stream:
        backup = Path(stream.name)
        try:
            stream.write(original)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            backup.unlink(missing_ok=True)
            raise
    if backup.read_bytes() != original:
        backup.unlink()
        raise WarpImportError(tr("备份校验失败，原记录未修改。"))
    return backup


def publish(plan, *, check=unchanged, backup=True):
    check(plan)
    with staged(plan) as temporary:
        saved = backup_bytes(plan.target, plan.original) if backup else None
        check(plan)
        os.replace(temporary, plan.target)
    return saved
