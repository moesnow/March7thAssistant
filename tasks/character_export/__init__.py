"""角色面板导出：遍历角色详情页，把属性、光锥、星魂、技能和遗器写成 JSON。"""
import json
import os
from collections import Counter
from datetime import datetime

from utils import paths
from module.logger import log
from module.screen import screen

from . import parser
from .reader import CharacterReader, PageError

OUTPUT = paths.characters_path()
PARTIAL = paths.characters_path(partial=True)
SCHEMA_VERSION = 1

MAX_PAGES = 40
MAX_RESTARTS = 8
MAX_BACK_DRAGS = 3
TRAILBLAZER_NAME = "开拓者"
# 同一个角色读取失败这么多次就跳过，不影响后面的角色
MAX_ATTEMPTS = 2


def _finish(pending, finish, retry):
    """解析读取结果；读不准就重读一次，还不行就把问题交给调用方写进 warnings。"""
    try:
        data, problems = finish(pending)
    except parser.ParseError as e:
        data, problems = None, [str(e)]
    if not problems:
        return data, []
    log.debug(f"重新读取：{problems}")
    try:
        return retry(data)
    except parser.ParseError as e:
        return data, [*problems, str(e)]


def _public_piece(piece):
    return {key: value for key, value in piece.items() if key != "set_count"}


def _character_key(summary):
    # 开拓者的昵称可能时有时无，重试和翻页始终使用同一个身份。
    return (None if summary["is_trailblazer"] else summary["name"], summary["path"])


def _record_key(record):
    """角色记录和失败记录的稳定身份键；兼容没有 is_trailblazer 的旧记录。"""
    is_trailblazer = record.get("is_trailblazer")
    if is_trailblazer is None:
        is_trailblazer = record["name"] == TRAILBLAZER_NAME
    return (None if is_trailblazer else record["name"], record["path"])


def _warned_stat_labels(warnings):
    """从警告中找出明确指向某项属性的标签。"""
    labels = set()
    for warning in warnings:
        label, sep, _ = warning.partition(" ")
        if sep and label in parser.ALL_STATS:
            labels.add(label)
        elif warning.startswith(("缺少属性：", "未知属性：")):
            labels.add(warning.split("：", 1)[1])
        elif warning.startswith("详情页没有读到") and warning.endswith("，未能交叉校验"):
            labels.update(warning[len("详情页没有读到"):-len("，未能交叉校验")].split("、"))
    return {label for label in labels if label in parser.ALL_STATS}


def _stat_value(character, label):
    stats = character.get("stats")
    if not isinstance(stats, dict):
        return None
    if label in parser.BASE_STATS:
        rows = stats.get("base")
        row = rows.get(parser.BASE_STATS[label]) if isinstance(rows, dict) else None
        return row.get("total") if isinstance(row, dict) else None
    if label in ("暴击率", "暴击伤害"):
        rows = stats.get("advanced")
        key = parser.ADVANCED_STATS[label]
        return rows.get(key) if isinstance(rows, dict) and key in rows else None
    return None


def _validated_stat_labels(stats, totals):
    """返回详情页总值存在且与弹窗读数一致的属性标签。"""
    if not isinstance(stats, dict) or not isinstance(totals, dict):
        return set()
    validated = set()
    base = stats.get("base")
    if isinstance(base, dict):
        for label, key in parser.BASE_STATS.items():
            row = base.get(key)
            total = totals.get(label)
            if total is None or not isinstance(row, dict):
                continue
            base_value, extra_value = row.get("base"), row.get("extra")
            if row.get("total") != total or base_value is None or extra_value is None:
                continue
            if abs(total - base_value - extra_value) <= 1:
                validated.add(label)
    advanced = stats.get("advanced")
    if isinstance(advanced, dict):
        for label in ("暴击率", "暴击伤害"):
            key = parser.ADVANCED_STATS[label]
            total = totals.get(label)
            if total is not None and key in advanced and advanced[key] == total:
                validated.add(label)
    return validated


def _backfill_regressed(previous, current, previous_validated=(), current_validated=None):
    """补跑结果是否丢失了首轮已确认的数据，警告数不能单独作为替换依据。"""
    if previous.get("element") is not None and current.get("element") is None:
        return True
    if previous.get("is_trailblazer") and previous.get("name") != TRAILBLAZER_NAME:
        current_warnings = current.get("warnings", [])
        if current.get("name") == TRAILBLAZER_NAME and any("未能识别开拓者昵称" in w for w in current_warnings):
            return True
    previous_stats = {(group, key) for group, rows in (previous.get("stats") or {}).items() for key in (rows or {})}
    current_stats = {(group, key) for group, rows in (current.get("stats") or {}).items() for key in (rows or {})}
    if not previous_stats <= current_stats:
        return True
    previous_stat_problems = _warned_stat_labels(previous.get("warnings") or [])
    current_stat_problems = _warned_stat_labels(current.get("warnings") or [])
    if current_stat_problems:
        for group, table in (("base", parser.BASE_STATS), ("advanced", parser.ADVANCED_STATS),
                             ("advanced", parser.OPTIONAL_STATS), ("damage", parser.DAMAGE_STATS)):
            rows = (previous.get("stats") or {}).get(group) or {}
            if any(key in rows and label not in previous_stat_problems and label in current_stat_problems
                   for label, key in table.items()):
                return True
    lost_validated = set(previous_validated) - set(current_validated or ())
    if any(_stat_value(previous, label) != _stat_value(current, label) for label in lost_validated):
        return True
    previous_cone = previous.get("light_cone")
    if previous_cone is not None:
        current_cone = current.get("light_cone")
        if current_cone is None:
            return True
        if not set(previous_cone.get("stats") or {}) <= set(current_cone.get("stats") or {}):
            return True
        if any(previous_cone.get(field) is not None and current_cone.get(field) is None
               for field in ("name", "path", "level", "max_level", "superimposition")):
            return True
    current_skills = {skill.get("type"): skill for skill in current.get("skills") or []}
    for skill in previous.get("skills") or []:
        latest = current_skills.get(skill.get("type"))
        if latest is None:
            return True
        if any(skill.get(field) is not None and latest.get(field) is None for field in ("level", "max_level")):
            return True
    current_pieces = {piece.get("slot"): piece for piece in (current.get("relics") or {}).get("pieces") or []}
    for piece in (previous.get("relics") or {}).get("pieces") or []:
        latest = current_pieces.get(piece.get("slot"))
        if latest is None or not latest.get("main_stat") or not latest.get("set") or latest.get("level") is None:
            return True
        if len(latest.get("sub_stats") or []) < len(piece.get("sub_stats") or []):
            return True
    return False


class CharacterExport:
    def __init__(self, reader=None, output=OUTPUT, partial=PARTIAL, backfill=False):
        self.reader = reader or CharacterReader()
        self.output = output
        self.partial = partial
        self.backfill = backfill
        self.characters = []
        self.seen = set()
        self.attempts = Counter()
        self.failed = []
        self.interrupted_character = False
        self._backfill_previous = {}
        self._stat_validation = {}

    def run(self):
        try:
            complete = self._walk_with_restarts()
            if self.backfill and self.characters:
                self._backfill()
            if not self.characters:
                raise RuntimeError("没有读取到角色，当前仅支持简体中文客户端")
            complete = complete and not self.failed
            self._save(self.output, complete)
            if os.path.exists(self.partial):
                os.remove(self.partial)
            warnings = sum(bool(character["warnings"]) for character in self.characters)
            log.info(f"角色面板已导出到 {os.path.abspath(self.output)}，共 {len(self.characters)} 个角色，"
                     f"{warnings} 个有警告，{len(self.failed)} 个读取失败")
            screen.change_to("menu")
            return complete
        finally:
            self.reader.close()

    def _walk_with_restarts(self):
        attempt = 0
        while attempt < MAX_RESTARTS:
            progress = len(self.characters) + len(self.failed)
            try:
                # 总是从手机重新进入：顶栏回到左端、页签回到详情，已读过的角色按身份跳过
                screen.change_to("menu")
                screen.change_to("character")
                self._walk()
                return True
            except (PageError, parser.ParseError) as e:
                # 有角色读完或按上限跳过就继续走；全程累计会让几个坏角色耗尽后续角色的机会。
                if len(self.characters) + len(self.failed) > progress:
                    attempt = 0
                attempt += 1
                log.warning(f"读取中断（连续 {attempt}/{MAX_RESTARTS}）：{e}")
        return False

    def _walk(self):
        self.reader.reset()
        slots = self.reader.avatar_slots()
        for _ in range(MAX_PAGES):
            self._read_page(slots)
            if not self._next_page():
                return
            slots = self.reader.avatar_slots()[1:]
        raise PageError("顶栏翻页次数过多")

    def _read_page(self, slots):
        checking = True
        for x in slots:
            self.reader.select_avatar(x, required=not checking)
            # 翻页后开头的头像已经读过，要逐个确认；遇到新角色后就不等 OCR，直接开始读
            if checking:
                summary = self._current_summary()
                if self._known(summary) or self._give_up(summary):
                    continue
                checking = False
            try:
                self.read_character()
            except (PageError, parser.ParseError):
                self.interrupted_character = True
                raise

    def _next_page(self):
        """翻页，已经到头时返回 False。第一格必须是读过的角色，否则就是拖过头了，退回去才不会漏人。"""
        self.reader.open_tab("detail")
        if not self.reader.next_avatars():
            return False
        for _ in range(MAX_BACK_DRAGS):
            self.reader.select_avatar(self.reader.avatar_slots()[0])
            if self._known(self._current_summary()):
                return True
            log.warning("顶栏拖过头了，退回一段")
            self.reader.previous_avatars()
        raise PageError("顶栏无法定位到读过的角色")

    def _known(self, summary):
        return _character_key(summary) in self.seen

    def _give_up(self, summary):
        """中断后重新走到的第一个新角色，就是上次读到一半的角色。"""
        key = _character_key(summary)
        if self.interrupted_character:
            self.attempts[key] += 1
            self.interrupted_character = False
        if self.attempts[key] < MAX_ATTEMPTS:
            return False
        name = summary["name"] or TRAILBLAZER_NAME
        log.error(f"{name}（{summary['path']}）读取失败，已跳过")
        self.seen.add(key)
        self.failed.append({"name": name, "path": summary["path"], "is_trailblazer": summary["is_trailblazer"]})
        return True

    def _current_summary(self):
        self.reader.open_tab("detail")
        return self._load_summary(self.reader.begin_summary())

    def _load_summary(self, pending):
        first = None
        try:
            first = self.reader.finish_summary(pending)
        except parser.ParseError as e:
            log.debug(f"重新读取：{e}")
        if first is not None:
            if first["name"]:
                return self._resolve_summary(first)
            log.debug("未能识别角色名，重新读取详情页")
        try:
            self.reader.open_tab("detail")
            self.reader.grab()
            fresh = self.reader.finish_summary(self.reader.begin_summary())
        except PageError as error:
            if first is None or first["is_trailblazer"] is not True:
                raise
            log.debug(f"已确认开拓者身份，昵称重读失败：{error}")
        except parser.ParseError:
            if first is None:
                raise
        else:
            if first is None:
                first = fresh
            elif first["path"] == fresh["path"] and (first["is_trailblazer"], fresh["is_trailblazer"]) != (True, False):
                if fresh["is_trailblazer"] is None:
                    fresh["is_trailblazer"] = first["is_trailblazer"]
                first = fresh
        return self._resolve_summary(first)

    def _resolve_summary(self, summary):
        if summary["is_trailblazer"] is None:
            name = summary["name"]
            try:
                identified = self.reader.read_trailblazer_intro()
            except PageError as error:
                if not name:
                    raise
                log.debug(f"已读到角色名，简介页读取失败：{error}")
                identified = None
            if identified is None and name:
                identified = parser.is_trailblazer(name, summary["switchable"])
            summary["is_trailblazer"] = identified is True
        if not summary["name"] and not summary["is_trailblazer"]:
            raise parser.ParseError("详情页读取失败：未能识别角色名或确认开拓者身份")
        return summary

    def read_character(self):
        """读取当前选中的角色。"""
        reader = self.reader
        steps = {
            "detail": reader.begin_detail,
            "traces": reader.open_traces,
            "light_cone": reader.begin_light_cone,
            "relics": reader.begin_relics,
            "eidolon": self._read_eidolon,
        }
        # 上一个角色停在星魂页时，这个角色从星魂页读回详情页，每个角色少切一次页签
        order = reversed(steps) if reader.tab == "eidolons" else steps
        pending = {name: steps[name]() for name in order}

        detail = pending["detail"]
        element, stats = detail["element"], detail["stats"]
        summary = self._load_summary(detail["summary"])
        if self._known(summary):
            return
        skills = reader.begin_traces(summary["path"], pending["traces"])
        light_cone, relics, eidolon = pending["light_cone"], pending["relics"], pending["eidolon"]
        totals = summary["totals"]
        if len(totals) < len(parser.TOTAL_LABELS):
            totals = self._reread_totals(totals)

        warnings = []
        name = summary["name"] or TRAILBLAZER_NAME
        if not summary["name"]:
            warnings.append("未能识别开拓者昵称，使用默认名称「开拓者」")
        if element is None:
            warnings.append("未能识别属性")
        # 暴击率和暴击伤害弹窗里就有，缺了不影响数据；基础属性的总值要由弹窗的两列相加得到
        missing = [label for label in parser.BASE_STATS if label not in totals]
        if missing:
            warnings.append(f"详情页没有读到{'、'.join(missing)}，未能交叉校验")
        used_totals = [totals]
        stats, problems = _finish(stats, lambda pending: reader.finish_stats(pending, totals),
                                  lambda _: self._reread_stats(totals, used_totals))
        warnings += problems
        validated = _validated_stat_labels(stats, used_totals[0])
        skills, problems = _finish(skills, reader.finish_traces, lambda _: reader.read_skills_by_panel())
        warnings += problems
        light_cone, problems = _finish(light_cone, reader.finish_light_cone,
                                       lambda _: reader.finish_light_cone(reader.begin_light_cone()))
        warnings += problems
        relics, problems = _finish(relics, reader.finish_relics,
                                   lambda first: reader.finish_relics(reader.begin_relics(skip_slots=first["by_slot"]), first["by_slot"]))
        warnings += problems

        character = {
            "name": name,
            "is_trailblazer": summary["is_trailblazer"],
            "path_switchable": summary["switchable"],
            "path": summary["path"],
            "element": element,
            "level": summary["level"],
            "max_level": summary["max_level"],
            "eidolon": eidolon,
            "stats": stats,
            "light_cone": light_cone,
            "skills": skills or [],
            "relics": {"sets": relics["sets"], "pieces": [_public_piece(piece) for piece in relics["pieces"]]},
            "warnings": warnings,
        }
        key = _character_key(summary)
        self.seen.add(key)
        if key in self._backfill_previous:
            index, previous = self._backfill_previous.pop(key)
            regressed = _backfill_regressed(previous, character, self._stat_validation.get(key, set()), validated)
            if len(warnings) <= len(previous["warnings"]) and not regressed:
                self.characters[index] = character
                self._stat_validation[key] = validated
                log.info(f"[补全] {name}（{summary['path']}/{element}）警告 {len(previous['warnings'])} -> {len(warnings)}")
            elif regressed:
                log.info(f"[补全] {name} 补跑结果丢失已确认数据（警告 {len(previous['warnings'])} -> {len(warnings)}），保留上次结果")
            else:
                log.info(f"[补全] {name} 警告未减少（{len(previous['warnings'])} -> {len(warnings)}），保留上次结果")
        else:
            self.characters.append(character)
            self._stat_validation[key] = validated
            log.info(f"[{len(self.characters)}] {name}（{summary['path']}/{element}）"
                     f"{summary['level']} 级 {eidolon} 魂")
        self._save(self.partial, False)
        for warning in warnings:
            log.warning(f"{name}：{warning}")

    def _backfill(self):
        """遍历结束后，对有警告或读取失败的角色再补跑一轮。"""
        targets = {}
        for index, character in enumerate(self.characters):
            if character.get("warnings"):
                targets[_record_key(character)] = (index, character)
        failed_keys = {_record_key(item) for item in self.failed}
        if not targets and not failed_keys:
            return
        log.info(f"开始补全 {len(targets) + len(failed_keys)} 个未完整读取的角色")
        self._backfill_previous = dict(targets)
        previous_failed = list(self.failed)
        self.failed = []
        for key in (*targets, *failed_keys):
            self.seen.discard(key)
            self.attempts.pop(key, None)
        self.interrupted_character = False
        self._walk_with_restarts()
        # 仍未在补跑中重新读到的旧警告角色，保留首轮结果、恢复 seen 标记，且不计入 failed
        kept_keys = set(self._backfill_previous)
        for key in kept_keys:
            self.seen.add(key)
        self._backfill_previous.clear()
        if kept_keys:
            self.failed = [item for item in self.failed if _record_key(item) not in kept_keys]
        # 若此前失败的角色补跑仍未读到且不在 self.failed，按去重保留
        recovered = {_record_key(character) for character in self.characters}
        seen_failed = {_record_key(item) for item in self.failed}
        for item in previous_failed:
            key = _record_key(item)
            if key not in recovered and key not in seen_failed:
                self.failed.append(item)
                seen_failed.add(key)

    def _reread_totals(self, totals):
        """重新识别详情页的总值。只需要一次 OCR，比重读属性详情快得多。"""
        self.reader.open_tab("detail")
        self.reader.grab()
        try:
            return {**self.reader.finish_summary(self.reader.begin_summary())["totals"], **totals}
        except parser.ParseError:
            return totals

    def _reread_stats(self, totals, used=None):
        # 总值不符时可能是详情页读错了，弹窗的背景更干净，所以总值以这次重新识别的为准
        fresh = self._reread_totals({})
        merged = {**totals, **fresh}
        data, problems = self.reader.finish_stats(self.reader.begin_stats(careful=True), merged)
        if used is not None:
            used[0] = merged
        return data, problems

    def _read_eidolon(self):
        try:
            return self.reader.read_eidolon()
        except parser.ParseError as e:
            log.debug(f"重新读取：{e}")
            return self.reader.read_eidolon()

    def _save(self, path, complete):
        data = {
            "schema_version": SCHEMA_VERSION,
            "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "complete": complete,
            "characters": self.characters,
            "failed": [{"name": item["name"], "path": item["path"]} for item in self.failed],
        }
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        temporary = f"{path}.tmp"
        with open(temporary, "w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=2)
        os.replace(temporary, path)


def run():
    if not CharacterExport(backfill=True).run():
        raise RuntimeError("角色面板导出未完成，请检查 characters.json 中的 complete、failed 和运行日志")
    return True
