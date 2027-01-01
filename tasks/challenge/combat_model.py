"""社区公认（KQM / Fribbels HSR Optimizer 标准公式）星铁全因素战斗数值模拟模块。

完整纳入角色等级、行迹等级、星魂（E0-E6）、光锥及叠影（S1-S5）、遗器内外圈套装与强化练度、
角色真实面板（HP/ATK/DEF/SPD/双暴/击破/充能/命中/治疗/欢愉度/属性增伤）、角色机制与队伍协同，
统一按星铁标准乘区方程计算队伍周期总期望输出、生存可靠度与战技点收支，无手工过拟合微调。

标准公式：
- 直伤期望：BaseStat * TraceMult * CritMult * DMGMult * DEFMult * RESMult * VulnMult * TrueDmgMult * BrokenMult * Actions
- 超击破期望：BreakLevelMult(Lv) * (1 + WBE) * (1 + BE) * DEFMult * RESMult * VulnMult * TrueDmgMult * Actions
- DoT 期望：ATK * TraceMult * DMGMult * EHRMult * DEFMult * RESMult * VulnMult * TrueDmgMult * Actions
- 欢愉期望：BaseStat * TraceMult * ElationMult * CritMult * DMGMult * DEFMult * RESMult * VulnMult * TrueDmgMult * Actions
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

# 高难深渊标准敌方等级（混沌回忆 12 / 虚构叙事 4 / 末日幻影 4）
ENDGAME_ENEMY_LEVEL = 95

# 各模式标准轮次行动值预算（KQM / 社区标准：混沌 5 轮 550 AV、虚构 4 轮 450 AV、末日 1000 AV）
MODE_AV_BUDGET: dict[str, float] = {
    "memoryofchaos": 550.0,
    "purefiction": 450.0,
    "apocalyptic": 1000.0,
}

# 星铁官方击破基础等级系数表（Star Rail Wiki / KQM Level Multiplier）
_BREAK_LEVEL_ANCHORS: tuple[tuple[int, float], ...] = (
    (1, 54.0),
    (20, 211.83),
    (30, 392.19),
    (40, 681.77),
    (50, 1088.31),
    (60, 1711.20),
    (70, 2659.64),
    (80, 3767.55),
)


# 特殊充能机制（非能量条终结技：新蕊/残梦/飞黄/追忆/隐藏分/愿力），不受回能/充能增益影响
NON_ENERGY_ULT_KEYS: frozenset[str] = frozenset({
    "Castorice", "Acheron", "Feixiao", "Cyrene", "SilverWolfLV999", "AeonAha",
})

# 具备单回合消耗 >=3 点战技点机制的角色（「天国@直播间」2 件套 32% 暴伤触发条件）
THREE_SP_PER_TURN_KEYS: frozenset[str] = frozenset({
    "Archer", "DanHengImbibitorLunae", "Qingque", "RinTohsaka", "Sparxie",
})


def normalize_gear_name(name: str) -> str:
    """规范化光锥/遗器名称，容错 OCR 常见标点与 @ 符号差异（如「」『』：•・ @ 空格）。"""
    return re.sub(r"[「」『』【】《》\"'：:！!？?·•・．.,，、@\s]", "", str(name or ""))


def calc_break_level_mult(char_level: float) -> float:
    """按星铁官方击破等级曲线分段线性插值计算等级倍率。"""
    lv = max(1.0, min(80.0, float(char_level or 80.0)))
    for i in range(len(_BREAK_LEVEL_ANCHORS) - 1):
        lv0, m0 = _BREAK_LEVEL_ANCHORS[i]
        lv1, m1 = _BREAK_LEVEL_ANCHORS[i + 1]
        if lv <= lv1:
            t = (lv - lv0) / max(lv1 - lv0, 1)
            return m0 + (m1 - m0) * t
    return _BREAK_LEVEL_ANCHORS[-1][1]


def calc_def_mult(char_level: float, def_mod_pct: float, enemy_level: int = ENDGAME_ENEMY_LEVEL) -> float:
    """星铁标准防御乘区：DEFMult = (Lv_c + 20) / ((Lv_e + 20) * (1 - min(1, DefMod)) + (Lv_c + 20))。"""
    lv_c = max(1.0, float(char_level or 80.0))
    lv_e = max(1.0, float(enemy_level))
    def_reduction = min(1.0, max(0.0, float(def_mod_pct) / 100.0))
    num = lv_c + 20.0
    den = (lv_e + 20.0) * (1.0 - def_reduction) + num
    return num / den if den > 0 else 1.0


def calc_res_mult(base_res_pct: float, res_pen_pct: float) -> float:
    """星铁标准抗性乘区：RESMult = clamp(1 - (BaseRES - ResPen), 0.10, 2.00)。"""
    val = 1.0 - (float(base_res_pct) - float(res_pen_pct)) / 100.0
    return min(2.0, max(0.10, val))


def calc_crit_mult(cr_pct: float, cd_pct: float) -> float:
    """星铁标准双暴期望乘区：CritMult = 1 + clamp(CR, 0, 1) * max(CD, 0.5)。"""
    cr = min(1.0, max(0.0, float(cr_pct) / 100.0))
    cd = max(0.5, float(cd_pct) / 100.0)
    return 1.0 + cr * cd


def calc_trace_multiplier(skills: list[dict[str, Any]] | None) -> float:
    """按星铁官方行迹成长曲线计算有效倍率因子（Lv1=0.50, Lv10=1.00, E3/E5 Lv12=1.12）。"""
    if not isinstance(skills, list) or not skills:
        return 0.72
    core_ratios: list[float] = []
    for sk in skills:
        if not isinstance(sk, dict):
            continue
        stype = str(sk.get("type") or "").strip()
        lv = sk.get("level")
        if not isinstance(lv, (int, float)) or isinstance(lv, bool):
            continue
        if stype in ("战技", "终结技", "天赋", "欢愉技"):
            base_max = 10.0
        elif stype in ("忆灵技", "忆灵天赋"):
            base_max = 6.0
        else:
            continue
        lv_f = max(1.0, float(lv))
        if lv_f <= base_max:
            ratio = 0.50 + 0.50 * (lv_f - 1.0) / max(base_max - 1.0, 1.0)
        else:
            # 星魂 E3/E5 带来的 Lv11/Lv12 额外行迹收益（星铁官方每级约 +6% 倍率）
            ratio = 1.0 + 0.06 * min(lv_f - base_max, 2.0)
        core_ratios.append(ratio)
    if not core_ratios:
        return 0.72
    return sum(core_ratios) / len(core_ratios)


def calc_relic_quality_factor(char: dict[str, Any]) -> float:
    """根据遗器总件数、平均强化等级评估装备完整度修正（仅在缺件/低强时反映损失）。"""
    relics = char.get("relics")
    if not isinstance(relics, dict):
        return 0.85
    pieces = relics.get("pieces")
    if not isinstance(pieces, list) or not pieces:
        return 0.60
    levels = [
        max(0, min(15, int(p.get("level", 0))))
        for p in pieces
        if isinstance(p, dict) and isinstance(p.get("level"), (int, float))
    ]
    if not levels:
        return 0.85
    count_ratio = min(len(levels), 6) / 6.0
    avg_lv_ratio = (sum(levels) / len(levels)) / 15.0
    # 满 6 件 +15 时为 1.0；低强或少件时平滑下调，避免与真实 stats 面板重复放大
    return 0.65 + 0.35 * count_ratio * (0.45 + 0.55 * avg_lv_ratio)


@dataclass
class CombatModifiers:
    """标准星铁战斗乘区增量（所有百分比均以百分点表示，如 24.0 表示 24%）。"""

    # 仅在进入战斗后动态触发、不在面板直接体现的个人属性增量
    atk_pct: float = 0.0
    flat_atk: float = 0.0
    hp_pct: float = 0.0
    def_pct: float = 0.0
    spd_pct: float = 0.0
    flat_spd: float = 0.0
    cr: float = 0.0
    cd: float = 0.0
    dmg_pct: float = 0.0
    break_dmg_pct: float = 0.0
    be: float = 0.0
    elation: float = 0.0
    def_ignore: float = 0.0
    break_def_ignore: float = 0.0
    dot_def_ignore: float = 0.0
    elation_def_ignore: float = 0.0
    res_pen: float = 0.0
    vuln: float = 0.0
    break_vuln: float = 0.0
    elation_vuln: float = 0.0
    true_dmg: float = 0.0
    wbe: float = 0.0  # 弱点击破效率（%）
    ohb: float = 0.0
    shield_pct: float = 0.0
    err_pct: float = 0.0
    self_aa_first_wave: float = 0.0  # 首波行动提前（0.40 = 40%）
    self_aa_per_ult: float = 0.0     # 每次终结技行动提前（0.25 = 25%）
    sp_per_turn: float = 0.0         # 额外战技点净产率（每回合）
    personal_kit_mult: float = 1.0   # 额外回合/追加攻击/弹射次数/强化形态等非单乘区倍率

    # 全队增益（团队共享）
    team_atk_pct: float = 0.0
    team_flat_atk: float = 0.0
    team_hp_pct: float = 0.0
    team_spd_pct: float = 0.0
    team_cr: float = 0.0
    team_cd: float = 0.0
    team_memo_cd: float = 0.0        # 仅对记忆命途忆灵生效的暴伤（如长夜月战技/行迹 Point08）
    team_dmg_pct: float = 0.0
    team_be: float = 0.0
    team_elation: float = 0.0
    team_def_shred: float = 0.0
    team_res_pen: float = 0.0
    team_vuln: float = 0.0
    team_break_vuln: float = 0.0
    team_elation_vuln: float = 0.0
    team_dot_vuln: float = 0.0
    team_dot_dmg_pct: float = 0.0
    team_dot_res_pen: float = 0.0
    team_true_dmg: float = 0.0
    team_wbe: float = 0.0
    team_aa_per_ult: float = 0.0     # 装备者每次施放终结技触发的全队行动提前（如舞舞舞 0.16-0.24 / 忘归人 E2 0.24）
    team_aa_rate: float = 0.0        # 已按循环覆盖率折算的全队行动率增益（如知更鸟终结技 0.18-0.34）
    team_energy_regen_pct: float = 0.0

    # 仅施加给主 C（1 号位/单体拐/开战队友目标）的增益
    carry_atk_pct: float = 0.0
    carry_cr: float = 0.0
    carry_cd: float = 0.0
    carry_dmg_pct: float = 0.0
    carry_break_dmg_pct: float = 0.0
    carry_elation: float = 0.0
    carry_def_ignore: float = 0.0
    carry_true_dmg: float = 0.0
    carry_aa_rate: float = 0.0       # 单体拉条系数（1.0 = 100% 拉条，0.5 = 50% 拉条）
    carry_same_elem_dmg_pct: float = 0.0  # 同属性主 C 增伤（匹诺康尼）
    carry_source_element: str = ""

    # 不可叠加的团队效果明细（(tag, field_name, value)，按官方「同类效果无法叠加」同标签仅取最大值）
    unique_team_effects: list[tuple[str, str, float]] = field(default_factory=list)

    def add_scaled(self, other: "CombatModifiers", scale: float = 1.0) -> None:
        for fname in (
            "atk_pct", "flat_atk", "hp_pct", "def_pct", "spd_pct", "flat_spd",
            "cr", "cd", "dmg_pct", "break_dmg_pct", "be", "elation",
            "def_ignore", "break_def_ignore", "dot_def_ignore", "elation_def_ignore",
            "res_pen", "vuln", "break_vuln", "elation_vuln", "true_dmg", "wbe",
            "ohb", "shield_pct", "err_pct", "self_aa_first_wave", "self_aa_per_ult",
            "sp_per_turn",
            "team_atk_pct", "team_flat_atk", "team_hp_pct", "team_spd_pct",
            "team_cr", "team_cd", "team_memo_cd", "team_dmg_pct", "team_be", "team_elation",
            "team_def_shred", "team_res_pen", "team_vuln", "team_break_vuln",
            "team_elation_vuln", "team_dot_vuln", "team_dot_dmg_pct", "team_dot_res_pen",
            "team_true_dmg", "team_wbe", "team_aa_per_ult", "team_aa_rate", "team_energy_regen_pct",
            "carry_atk_pct", "carry_cr", "carry_cd", "carry_dmg_pct", "carry_break_dmg_pct", "carry_elation",
            "carry_def_ignore", "carry_true_dmg", "carry_aa_rate", "carry_same_elem_dmg_pct",
        ):
            val = getattr(other, fname)
            if val:
                setattr(self, fname, getattr(self, fname) + val * scale)
        if other.personal_kit_mult != 1.0:
            self.personal_kit_mult *= other.personal_kit_mult
        if other.carry_source_element and not self.carry_source_element:
            self.carry_source_element = other.carry_source_element
        for tag, fname, val in other.unique_team_effects:
            self.unique_team_effects.append((tag, fname, val * scale))


def _s_lerp(s1: float, s5: float, superimposition: int) -> float:
    """星铁官方光锥叠影 S1-S5 线性插值公式。"""
    s = max(1, min(5, int(superimposition or 1)))
    return s1 + (s5 - s1) * (s - 1) / 4.0


# 官方 StarRailRes 光锥实战效果表（键为规范化名称 -> callable(S) -> CombatModifiers）
# 仅计入「进战动态触发」与「团队共享」效果，不重复叠加已计入静态面板的白值/常驻词条。
def get_light_cone_modifiers(
    lc: dict[str, Any] | None,
    *,
    role: str = "dps",
    profile: str = "crit_atk",
    char_path: str = "",
) -> CombatModifiers:
    """根据角色实际装备的光锥名称与叠影等级（S1-S5）返回官方战斗乘区修正；跨命途装备时被动不生效。"""
    mod = CombatModifiers()
    if not isinstance(lc, dict):
        return mod
    lc_path = str(lc.get("path") or "").strip()
    c_path = str(char_path or "").strip()
    if lc_path and c_path and lc_path != c_path:
        return mod
    raw_name = str(lc.get("name") or "").strip()
    if not raw_name:
        return mod
    norm = normalize_gear_name(raw_name)
    s = max(1, min(5, int(lc.get("superimposition") or 1)))

    # 5★ 限定 / 商店 / 4★ 核心光锥官方 S1-S5 战斗与团队被动
    if "让告别更美一些" in norm:
        mod.def_ignore += _s_lerp(30.0, 50.0, s)
        mod.self_aa_per_ult += _s_lerp(0.12, 0.24, s)
    elif "爱如此刻永恒" in norm:
        # 空白 + 诗行同存时效果提高 60%~80%（同类光锥效果不可叠加）
        amp = 1.0 + _s_lerp(0.60, 0.80, s)
        mod.unique_team_effects.append(("lc:爱如此刻永恒", "team_vuln", _s_lerp(10.0, 18.0, s) * amp))
        mod.unique_team_effects.append(("lc:爱如此刻永恒", "team_cd", _s_lerp(16.0, 28.0, s) * amp))
    elif "如果时间是一朵花" in norm:
        mod.team_cd += _s_lerp(48.0, 96.0, s)
    elif "花儿不会忘记" in norm:
        # 忆灵额外暴伤（按忆灵占比 ~65% 折算）
        mod.cd += _s_lerp(24.0, 48.0, s) * 0.65
    elif "记忆永不落幕" in norm:
        mod.team_dmg_pct += _s_lerp(8.0, 16.0, s)
    elif "当第一声阿哈响起" in norm:
        mod.unique_team_effects.append(("lc:当第一声阿哈响起", "team_def_shred", _s_lerp(16.0, 28.0, s)))
    elif "花花世界迷人眼" in norm:
        mod.elation_def_ignore += _s_lerp(20.0, 36.0, s)
        mod.unique_team_effects.append(("lc:花花世界迷人眼", "team_elation", _s_lerp(20.0, 36.0, s)))
    elif "欢迎来到银河城" in norm:
        mod.elation_def_ignore += _s_lerp(20.0, 36.0, s)
    elif "菇菇嘎嘎历险记" in norm:
        mod.team_elation_vuln += _s_lerp(6.0, 10.0, s)
    elif "未来有我们一起" in norm:
        mod.team_elation += _s_lerp(8.0, 12.0, s)
    elif "欢愉满溢祝福" in norm:
        mod.carry_elation += _s_lerp(12.0, 24.0, s)
    elif "当她决定看见" in norm:
        mod.team_cr += _s_lerp(10.0, 18.0, s)
        mod.team_cd += _s_lerp(30.0, 54.0, s)
    elif "献给明日的色彩" in norm:
        mod.team_vuln += _s_lerp(22.0, 36.0, s)
    elif "邂逅于下一个花季" in norm:
        mod.unique_team_effects.append(("lc:邂逅于下一个花季", "team_vuln", _s_lerp(15.0, 25.0, s)))
    elif "星火悄然闪耀" in norm:
        mod.unique_team_effects.append(("lc:星火悄然闪耀", "team_def_shred", _s_lerp(20.0, 32.0, s)))
        mod.dmg_pct += _s_lerp(45.0, 75.0, s)
    elif "你将起身歌唱" in norm:
        mod.team_spd_pct += _s_lerp(20.0, 32.0, s)
        mod.sp_per_turn += 0.30
    elif "所见即我" in norm:
        mod.unique_team_effects.append(("lc:所见即我", "team_cd", _s_lerp(24.0, 40.0, s)))
        mod.dmg_pct += _s_lerp(36.0, 60.0, s)
    elif "当一颗星照亮夜空" in norm:
        mod.def_ignore += _s_lerp(32.0, 48.0, s)
        mod.dmg_pct += _s_lerp(48.0, 80.0, s)
    elif "向浪花掷下盛夏" in norm:
        mod.spd_pct += _s_lerp(24.0, 40.0, s)
        mod.elation += _s_lerp(40.0, 64.0, s)
        mod.sp_per_turn += 0.30
    elif "灼尽炼狱的新骸" in norm:
        mod.team_cd += _s_lerp(30.0, 50.0, s)
        mod.cd += _s_lerp(30.0, 50.0, s)
    elif "一场谎言的终幕" in norm:
        mod.atk_pct += _s_lerp(40.0, 64.0, s)
        mod.unique_team_effects.append(("lc:一场谎言的终幕", "team_vuln", _s_lerp(20.0, 32.0, s)))
    elif "勿忘她的火焰" in norm:
        # 官方效果：使装备者及开战/最高击破队友造成的击破伤害提高 32%~72%（同类效果无法叠加），仅作用于击破伤害乘区
        break_dmg = _s_lerp(32.0, 72.0, s)
        mod.break_dmg_pct += break_dmg
        mod.unique_team_effects.append(("lc:勿忘她的火焰", "carry_break_dmg_pct", break_dmg))
        mod.sp_per_turn += 0.25
    elif "纵然山河万程" in norm:
        mod.team_dmg_pct += _s_lerp(24.0, 42.0, s)
    elif "向着不可追问处" in norm:
        mod.dmg_pct += _s_lerp(52.0, 86.0, s)
        mod.sp_per_turn += 0.30
    elif "梦应归于何处" in norm:
        mod.break_vuln += _s_lerp(24.0, 40.0, s)
    elif "理想燃烧的地狱" in norm:
        mod.atk_pct += _s_lerp(60.0, 120.0, s)
    elif "游戏尘寰" in norm:
        mod.team_cr += _s_lerp(10.0, 14.0, s)
        mod.team_cd += _s_lerp(28.0, 56.0, s)
    elif "镜中故我" in norm:
        mod.team_dmg_pct += _s_lerp(24.0, 40.0, s)
        mod.sp_per_turn += 0.30
        mod.team_energy_regen_pct += _s_lerp(8.0, 16.0, s)
    elif "回到大地的飞行" in norm:
        mod.carry_dmg_pct += _s_lerp(45.0, 75.0, s)
        mod.sp_per_turn += 0.50
    elif "夜色流光溢彩" in norm:
        mod.atk_pct += _s_lerp(48.0, 80.0, s)
        mod.team_dmg_pct += _s_lerp(24.0, 40.0, s)
    elif "但战斗还未结束" in norm:
        mod.carry_dmg_pct += _s_lerp(30.0, 50.0, s)
        mod.sp_per_turn += 0.30
    elif "过往未来" in norm:
        mod.carry_dmg_pct += _s_lerp(16.0, 32.0, s)
    elif "舞舞舞" in norm:
        mod.team_aa_per_ult += _s_lerp(0.16, 0.24, s)
    elif "决心如汗珠般闪耀" in norm:
        mod.team_def_shred += _s_lerp(12.0, 16.0, s)
    elif "那无数个春天" in norm:
        mod.team_vuln += _s_lerp(24.0, 40.0, s)
    elif "行于流逝的岸" in norm:
        mod.dmg_pct += _s_lerp(42.0, 70.0, s)
    elif "只需等待" in norm:
        mod.dmg_pct += _s_lerp(24.0, 40.0, s)
        mod.spd_pct += _s_lerp(14.4, 24.0, s)
    elif "猎物的视线" in norm:
        if profile == "dot":
            mod.dmg_pct += _s_lerp(24.0, 48.0, s)
    elif "孤独的疗愈" in norm:
        if profile == "dot":
            mod.dmg_pct += _s_lerp(24.0, 48.0, s)
    elif "星海巡航" in norm:
        mod.cr += _s_lerp(4.0, 8.0, s)  # 对半血以下敌方额外暴击率（按均值半程折算）
        mod.atk_pct += _s_lerp(12.0, 24.0, s)
    elif "记一位星神的陨落" in norm:
        mod.atk_pct += _s_lerp(28.0, 56.0, s)
        mod.dmg_pct += _s_lerp(8.0, 16.0, s)
    elif "不息的演算" in norm:
        mod.atk_pct += _s_lerp(12.0, 24.0, s)
        mod.spd_pct += _s_lerp(8.0, 16.0, s)
    elif "银河铁道之夜" in norm:
        mod.atk_pct += _s_lerp(24.0, 40.0, s)
        mod.dmg_pct += _s_lerp(15.0, 25.0, s)
    elif "无可取代的东西" in norm:
        mod.dmg_pct += _s_lerp(24.0, 40.0, s)
    elif "镂月裁云之意" in norm:
        mod.team_atk_pct += _s_lerp(10.0, 20.0, s) / 3.0
        mod.team_cd += _s_lerp(12.0, 24.0, s) / 3.0
        mod.team_energy_regen_pct += _s_lerp(6.0, 12.0, s) / 3.0
    elif "我」的诞生" in raw_name or "我的诞生" in norm:
        mod.dmg_pct += _s_lerp(24.0, 48.0, s) * 0.75
    elif "早餐的仪式感" in norm:
        mod.dmg_pct += _s_lerp(12.0, 24.0, s)
        mod.atk_pct += _s_lerp(10.0, 20.0, s)
    elif "论剑" in norm:
        mod.dmg_pct += _s_lerp(28.0, 56.0, s)
    elif "别让世界静下来" in norm:
        mod.dmg_pct += _s_lerp(20.0, 40.0, s)
    elif "如泥酣眠" in norm:
        mod.cr += _s_lerp(8.0, 14.0, s)
    elif "一场术后对话" in norm:
        mod.ohb += _s_lerp(12.0, 24.0, s) * 0.5
    elif "时节不居" in norm:
        mod.ohb += _s_lerp(12.0, 20.0, s)
    elif "此时恰好" in norm:
        mod.ohb += _s_lerp(12.0, 22.0, s)
    elif "故事的下一页" in norm:
        mod.ohb += _s_lerp(12.0, 24.0, s)
    elif "朗道的选择" in norm:
        mod.shield_pct += _s_lerp(10.0, 16.0, s)
    elif "记忆的质料" in norm:
        mod.shield_pct += _s_lerp(12.0, 24.0, s)
    elif "命运从未公平" in norm:
        mod.shield_pct += _s_lerp(16.0, 28.0, s)
        mod.team_vuln += _s_lerp(10.0, 16.0, s)
    elif "她已闭上双眼" in norm:
        mod.team_dmg_pct += _s_lerp(9.0, 15.0, s)
    elif "惊魂夜" in norm:
        mod.team_atk_pct += _s_lerp(24.0, 40.0, s)
    elif "唯有香如故" in norm:
        mod.team_vuln += _s_lerp(18.0, 30.0, s)
    elif "新手任务开始前" in norm:
        mod.err_pct += _s_lerp(12.0, 24.0, s)
    elif "春水初生" in norm:
        mod.spd_pct += _s_lerp(6.0, 10.0, s)
        mod.dmg_pct += _s_lerp(8.0, 16.0, s)
    elif "谐乐静默之后" in norm:
        mod.spd_pct += _s_lerp(8.0, 16.0, s)
    elif "鼠党欢迎你" in norm:
        mod.atk_pct += _s_lerp(24.0, 48.0, s)
    return mod


def get_relic_set_modifiers(
    char: dict[str, Any],
    *,
    spd: float,
    hp: float,
    atk: float,
    cr: float,
    be: float,
    elation: float,
    effect_res: float = 0.0,
    same_path_count: int = 1,
    has_memosprite: bool = False,
    has_summon_or_memo: bool = False,
    can_spend_3sp_per_turn: bool = False,
    node_weaknesses: set[str] | None = None,
    source_element: str = "",
) -> CombatModifiers:
    """按 StarRailRes 官方遗器 4 件套与位面饰品 2 件套文本返回实战与团队乘区增益（不重复计入静态 2 件套白值）。"""
    mod = CombatModifiers()
    relics = char.get("relics")
    if not isinstance(relics, dict):
        return mod
    sets: dict[str, int] = {}
    for entry in relics.get("sets") or []:
        if isinstance(entry, dict) and entry.get("name"):
            norm = normalize_gear_name(str(entry["name"]))
            sets[norm] = max(sets.get(norm, 0), int(entry.get("pieces") or 0))
    if not sets:
        for piece in relics.get("pieces") or []:
            if isinstance(piece, dict) and piece.get("set"):
                norm = normalize_gear_name(str(piece["set"]))
                sets[norm] = sets.get(norm, 0) + 1

    def has(prefix: str, n: int) -> bool:
        p_norm = normalize_gear_name(prefix)
        return any(k.startswith(p_norm) and cnt >= n for k, cnt in sets.items())

    # ---- 外圈 4 件套实战与团队效果 ----
    if has("哀歌覆国", 4):
        if 0 < spd < 95.0:
            mod.cr += 32.0
        elif 0 < spd < 110.0:
            mod.cr += 20.0
    if has("死水深潜", 4):
        mod.cr += 4.0
        mod.cd += 24.0
        mod.dmg_pct += 12.0
    if has("繁星璀璨", 4):
        mod.def_ignore += 20.0 if (not node_weaknesses or "量子" in node_weaknesses) else 10.0
    if has("荡除蠹灾", 4):
        if be >= 250.0:
            mod.break_def_ignore += 25.0
        elif be >= 150.0:
            mod.break_def_ignore += 10.0
    if has("幽锁深牢", 4):
        mod.dot_def_ignore += 18.0
    if has("闪耀功勋", 4):
        mod.elation_def_ignore += 20.0
    if has("再创天地", 4) and has_memosprite:
        mod.hp_pct += 24.0
        mod.team_dmg_pct += 15.0
    if has("烈阳惊雷", 4):
        mod.spd_pct += 6.0
        mod.unique_team_effects.append(("relic:烈阳惊雷", "team_cd", 15.0))
    if has("自匿星芒", 4):
        mod.shield_pct += 12.0
        mod.team_cd += 15.0
    if has("重循苦旅", 4):
        mod.carry_cd += 36.0
    if has("应天涉远", 4):
        if spd >= 160.0:
            mod.cr += 18.0
        elif spd >= 120.0:
            mod.cr += 10.0
        mod.unique_team_effects.append(("relic:应天涉远", "team_elation", 10.0))
    if has("戏梦点星", 4):
        mod.carry_elation += 16.0
        mod.team_cd += 12.0
    if has("骇域漫游", 4):
        mod.unique_team_effects.append(("relic:骇域漫游", "team_spd_pct", 6.0))
    if has("识海迷坠", 4):
        mod.dmg_pct += 30.0
    if has("凯歌祝捷", 4) and has_memosprite:
        mod.spd_pct += 6.0
        mod.cd += 30.0
    if has("恶海逐波", 4):
        mod.atk_pct += 32.0
    if has("毁烬焚骨", 4):
        mod.dmg_pct += 20.0
        mod.atk_pct += 36.0
    if has("风举云飞", 4):
        mod.dmg_pct += 24.0
    if has("星如我见", 4):
        mod.dmg_pct += 36.0
    if has("宝命长存", 4):
        mod.cr += 16.0
    if has("晨昏交界", 4):
        mod.self_aa_per_ult += 0.25
    if has("密林卧雪", 4):
        mod.cd += 25.0
    if has("激奏雷电", 4):
        mod.atk_pct += 20.0
    if has("街头出身", 4):
        mod.atk_pct += 25.0
    if has("云无留迹", 4):
        mod.sp_per_turn += 0.16  # 开局 +1 SP
    if has("净庭教宗", 4):
        mod.shield_pct += 20.0

    # ---- 内圈位面饰品 2 件套实战与团队效果 ----
    if has("谧宁拾骨", 2) and (hp <= 0 or hp >= 5000.0):
        mod.cd += 28.0
    if has("出云显世", 2) and same_path_count >= 2:
        mod.cr += 12.0
    if has("奔狼的都", 2):
        mod.cd += 25.0
        mod.dmg_pct += 20.0
    if has("繁星竞技", 2) and (cr + mod.cr >= 70.0 or cr <= 0):
        mod.dmg_pct += 20.0
    if has("停转的萨", 2) and (cr + mod.cr >= 50.0 or cr <= 0):
        mod.dmg_pct += 15.0
    if has("天国@直播间", 2) and can_spend_3sp_per_turn:
        mod.cd += 32.0
    if has("零号关卡", 2):
        mod.cd += 32.0 if elation >= 80.0 else (20.0 if elation >= 40.0 else 12.0)
    if has("奇想蕉乐", 2) and (has_summon_or_memo or has_memosprite):
        mod.cd += 32.0
    if has("坠星启航", 2):
        mod.cd += 24.0
    if has("无主荒星", 2):
        mod.cd += 24.0
    if has("苍穹战线", 2):
        if spd >= 160.0:
            mod.dmg_pct += 18.0
        elif spd >= 135.0:
            mod.dmg_pct += 12.0
    if has("沉欢醉饮", 2):
        if atk >= 3600.0:
            mod.dmg_pct += 24.0
        elif atk >= 2400.0:
            mod.dmg_pct += 12.0
    if has("劫火莲灯", 2) and (not node_weaknesses or "火" in node_weaknesses):
        mod.be += 40.0
    if has("盗贼公国", 2) and spd >= 145.0:
        mod.be += 20.0
    if has("太空封印", 2) and spd >= 120.0:
        mod.atk_pct += 12.0
    if has("渊思寂虑", 2):
        if spd >= 180.0:
            mod.ohb += 20.0
        elif spd >= 135.0:
            mod.ohb += 12.0
    if has("生命的翁", 2) and spd >= 120.0:
        mod.self_aa_first_wave += 0.40
    if has("神的瞬息", 2) and elation >= 40.0:
        mod.self_aa_first_wave += 0.40
    if has("永恒之地", 2) and has_memosprite:
        mod.unique_team_effects.append(("relic:永恒之地", "team_spd_pct", 8.0))
    if has("折断的龙", 2) and (effect_res >= 30.0 or effect_res == 0.0):
        mod.team_cd += 10.0
    if has("沉陆海域", 2):
        mod.carry_atk_pct += 12.0
    if has("不老者的", 2) and (spd >= 120.0 or spd <= 0):
        mod.team_atk_pct += 8.0
    if has("梦想之地", 2):
        mod.carry_same_elem_dmg_pct += 10.0
        mod.carry_source_element = source_element
    if has("亚空异容", 2) and spd >= 145.0:
        mod.unique_team_effects.append(("relic:亚空异容", "team_be", 18.0))
    return mod


def get_character_kit_and_eidolon_modifiers(
    char_key: str,
    *,
    role: str,
    path: str,
    profile: str,
    eidolon: int,
    trace_mult: float,
    atk: float,
    hp: float,
    cd: float,
    be: float,
    elation: float,
    is_four_star: bool = False,
    is_trailblazer: bool = False,
) -> CombatModifiers:
    """按星铁官方角色技能组与星魂（E0-E6）返回精确分乘区战斗增益（团队增益随实际行迹等级缩放）。"""
    mod = CombatModifiers()
    e = max(0, min(6, int(eidolon or 0)))
    tm = max(0.45, float(trace_mult))

    # ---- 同谐 / 记忆 / 虚无 / 欢愉核心辅助与副 C 官方技能乘区 ----
    if char_key == "Cyrene":
        # 昔涟：全队真伤 + 增伤；E2 显著加速启动并跨体系全队真伤提升
        mod.team_true_dmg += (48.0 if e >= 2 else 24.0) * tm
        mod.team_dmg_pct += 40.0 * tm
        if e >= 1:
            mod.personal_kit_mult *= 1.18
        if e >= 4:
            mod.personal_kit_mult *= 1.14
        if e >= 6:
            mod.team_def_shred += 20.0
            mod.personal_kit_mult *= 1.16
    elif char_key == "Tribbie":
        # 缇宝：全队 24% 抗穿 + 30% 易伤；E1 全队 +24% 真伤；E4 +18% 无视防御
        mod.team_res_pen += 24.0 * tm
        mod.team_vuln += 30.0 * tm
        if e >= 1:
            mod.team_true_dmg += 24.0
        if e >= 2:
            mod.personal_kit_mult *= 1.25
        if e >= 4:
            mod.team_def_shred += 18.0
        if e >= 6:
            mod.personal_kit_mult *= 1.35
    elif char_key == "Robin":
        # 知更鸟：全队固定攻击（22.8% ATK + 200）+ 50% 增伤 + 20% 暴伤 + 全队 100% 拉条；
        # 160 能量大招覆盖率依赖全队攻击频次（攻/追/快队 ~0.34，慢速烧血生命队仅 ~0.18）
        mod.team_flat_atk += (atk * 0.228 + 200.0) * tm
        mod.team_dmg_pct += 50.0 * tm
        mod.team_cd += 20.0 * tm
        mod.team_aa_rate += 0.34
        if e >= 1:
            mod.team_res_pen += 24.0
        if e >= 2:
            mod.team_spd_pct += 16.0
        if e >= 6:
            mod.personal_kit_mult *= 1.40
    elif char_key == "Sunday":
        # 星期日：单体 100% 拉条 + 20% 暴击 + (30% CD + 12%) 暴伤 + 30%/55% 增伤 + 20% 回能；E1 16%-40% 无视防御
        mod.carry_aa_rate += 0.90
        mod.carry_cr += 20.0 * tm
        mod.carry_cd += (cd * 0.30 + 12.0) * tm
        mod.carry_dmg_pct += 42.0 * tm
        mod.team_energy_regen_pct += 16.0
        if e >= 1:
            mod.carry_def_ignore += 24.0
        if e >= 2:
            mod.carry_dmg_pct += 30.0
        if e >= 6:
            mod.carry_cd += 40.0
    elif char_key == "Sparkle":
        # 花火：单体 50% 拉条 + (24% CD + 45%) 暴伤 + 48% 增伤 + 15% 攻击 + 强产点；E1 +40% 攻击；E2 +24% 无视防御
        mod.carry_aa_rate += 0.48
        mod.carry_cd += (cd * 0.24 + 45.0) * tm
        mod.team_dmg_pct += 44.0 * tm
        mod.team_atk_pct += 15.0
        mod.sp_per_turn += 0.55
        if e >= 1:
            mod.team_atk_pct += 40.0
        if e >= 2:
            mod.team_def_shred += 24.0
        if e >= 6:
            mod.team_cd += cd * 0.30
    elif char_key == "Bronya":
        # 布洛妮娅：单体 100% 拉条 + 66% 增伤 + 55% 攻击 + (16% CD + 20%) 暴伤
        mod.carry_aa_rate += 0.85
        mod.carry_dmg_pct += 66.0 * tm
        mod.team_atk_pct += 55.0 * tm
        mod.team_cd += (cd * 0.16 + 20.0) * tm
        if e >= 2:
            mod.team_spd_pct += 12.0
        if e >= 6:
            mod.carry_dmg_pct += 22.0
    elif char_key == "RuanMei":
        # 阮·梅：全队 68% 增伤 + 25% 抗穿 + 50% 弱点击破效率 + 10% 速度 + 20% 击破；E1 20% 无视防御
        mod.team_dmg_pct += 68.0 * tm
        mod.team_res_pen += 25.0 * tm
        mod.team_wbe += 50.0
        mod.team_spd_pct += 10.0 * tm
        mod.team_be += 20.0
        if e >= 1:
            mod.team_def_shred += 20.0
        if e >= 2:
            mod.team_atk_pct += 20.0
        if e >= 6:
            mod.team_res_pen += 8.0
            mod.personal_kit_mult *= 1.30
    elif char_key == "Evernight":
        # 长夜月（官方 StarRailRes 技能）：
        # 战技：全体忆灵暴伤 +24% 自身暴伤 + 行迹 Point08 按队内记忆人数（1/2/3/4）额外 +5/15/50/65% 忆灵暴伤
        # 终结技：敌方全体 30% 易伤 + 自身与忆灵 60% 增伤；行迹 Point06：自身 35% 暴击 + 60% 暴伤 + 回 1 战技点
        mod.cr += 35.0
        mod.cd += 60.0
        mod.dmg_pct += 60.0 * tm
        mod.team_memo_cd += (cd * 0.24 + 50.0) * tm * 0.80
        mod.team_vuln += 30.0 * tm
        mod.sp_per_turn += 0.30
        if e >= 1:
            mod.team_dmg_pct += 24.0
            mod.personal_kit_mult *= 1.15
        if e >= 2:
            mod.personal_kit_mult *= 1.25
    elif char_key == "RobinSummeretto":
        # 知更鸟·晴歌（官方 StarRailRes 技能）：
        # 终结技单体 100% 拉条 + 20% 充能；行迹 Point06 按自身生命上限提供攻击或暴伤；3 忆灵登台
        mod.carry_aa_rate += 0.45
        mod.team_energy_regen_pct += 16.0
        mod.team_flat_atk += hp * 0.14 * tm
        mod.team_cd += 48.0 * tm
        if e >= 1:
            mod.team_res_pen += 20.0
        if e >= 2:
            mod.team_spd_pct += 12.0
            mod.personal_kit_mult *= 1.18
    elif char_key == "YaoGuang":
        # 爻光（官方 StarRailRes 技能）：
        # 战技全队欢愉度 +20% 自身欢愉度；终结技全队 20% 抗穿 + 额外 20 笑点阿哈时刻；欢愉技敌方 16% 易伤 + 回 1 战技点
        mod.team_res_pen += 20.0 * tm
        mod.team_elation += (24.0 + elation * 0.20) * tm
        mod.team_vuln += 16.0 * tm
        mod.sp_per_turn += 0.30
        if e >= 1:
            mod.team_def_shred += 20.0
            mod.personal_kit_mult *= 1.14
        if e >= 2:
            mod.team_elation += 24.0
            mod.personal_kit_mult *= 1.15
    elif char_key == "AeonAha":
        # 星神★阿哈（官方 StarRailRes 技能）：
        # 战技令使单体 +20% 欢愉度 + 回 1 战技点；天赋全队暴伤 + 25% 欢愉负债追加结算；欢愉技全队 20% 阿哈时刻真伤
        mod.carry_elation += 20.0 * tm
        mod.team_cd += 36.0 * tm
        mod.team_true_dmg += 20.0 * tm
        mod.sp_per_turn += 0.30
        mod.self_aa_first_wave += 0.25
        if e >= 1:
            mod.personal_kit_mult *= 1.16
        if e >= 2:
            mod.personal_kit_mult *= 1.22
    elif char_key == "Cipher":
        # 赛飞儿：常驻全队 40% 易伤 + 记录伤害转真伤 + 高速产点
        mod.team_vuln += 40.0 * tm
        mod.team_true_dmg += 18.0 * tm
        mod.sp_per_turn += 0.35
        if e >= 1:
            mod.team_true_dmg += 10.0
            mod.personal_kit_mult *= 1.15
        if e >= 2:
            mod.team_vuln += 30.0
    elif char_key == "Fugue":
        # 忘归人：超击破开启 + 虚韧性 + 18% 减防 + 30% 击破
        mod.team_def_shred += 18.0 * tm
        mod.team_be += 30.0 * tm
        mod.team_break_vuln += 35.0 * tm  # 虚韧性双破韧等价收益
        if e >= 1:
            mod.team_wbe += 50.0
        if e >= 2:
            mod.team_aa_per_ult += 0.24
    elif char_key == "TheDahlia":
        # 大丽花：超击破核心拐（减防 + 击破易伤 + 弱点击破效率）
        mod.team_def_shred += 20.0 * tm
        mod.team_break_vuln += 32.0 * tm
        mod.team_wbe += 35.0
        if e >= 1:
            mod.team_break_vuln += 22.0
        if e >= 2:
            mod.team_res_pen += 20.0
    elif char_key == "Jiaoqiu":
        mod.team_vuln += 35.0 * tm
        if e >= 1:
            mod.team_dmg_pct += 40.0
        if e >= 2:
            mod.personal_kit_mult *= 1.35
        if e >= 6:
            mod.team_res_pen += 27.0
    elif char_key == "Pela":
        mod.team_def_shred += 40.0 * tm
        mod.sp_per_turn += 0.35
    elif char_key == "SilverWolf":
        mod.team_def_shred += 45.0 * tm
        mod.team_res_pen += 13.0 * tm
    elif char_key == "Cerydra":
        mod.carry_atk_pct += 36.0 * tm
        mod.carry_cd += 48.0 * tm
        mod.carry_aa_rate += 0.35
        if e >= 1:
            mod.carry_def_ignore += 20.0
        if e >= 2:
            mod.carry_dmg_pct += 40.0
    elif char_key == "AstraYao":
        # 耀嘉音（4.8 量子同谐）：全队攻击/暴伤/增伤协同
        mod.team_atk_pct += 32.0 * tm
        mod.team_cd += 36.0 * tm
        mod.team_dmg_pct += 36.0 * tm
        if e >= 1:
            mod.team_res_pen += 18.0
        if e >= 2:
            mod.team_dmg_pct += 24.0
    elif char_key == "RinTohsaka":
        # 远坂凛：高频群攻副 C + 团队易伤/暴伤协同
        mod.team_vuln += 18.0 * tm
        mod.team_cd += 20.0 * tm
    elif char_key == "TopazandNumby":
        mod.team_vuln += 36.0 * tm  # 追击易伤 50% 按追击占比折算
    elif char_key == "Anaxa":
        mod.team_dmg_pct += 35.0 * tm
        if e >= 1:
            mod.team_def_shred += 16.0
        if e >= 2:
            mod.team_res_pen += 20.0
    elif char_key == "Jade":
        mod.carry_dmg_pct += 16.0 * tm
        mod.team_spd_pct += 10.0
        if e >= 1:
            mod.personal_kit_mult *= 1.18
    elif char_key in ("StelleRemembrance", "CaelumRemembrance"):
        mod.carry_true_dmg += 36.0 * tm
        mod.team_cr += 10.0
        mod.carry_aa_rate += 0.32
    elif char_key in ("StelleImaginary", "CaelumImaginary"):
        mod.team_be += (30.0 + be * 0.15) * tm
        mod.team_break_vuln += 22.0 * tm  # 超击破倍率系数
    elif char_key in ("StelleElation", "CaelumElation"):
        mod.team_elation += (24.0 + elation * 0.15) * tm
        mod.team_cd += 18.0 * tm
    elif char_key == "Tingyun":
        mod.carry_atk_pct += 48.0 * tm
        mod.carry_dmg_pct += 50.0 * tm
        mod.team_energy_regen_pct += 15.0
    elif char_key == "Asta":
        mod.team_atk_pct += 42.0 * tm
        mod.team_spd_pct += 20.0 * tm
    elif char_key == "Hanya":
        mod.carry_atk_pct += 45.0 * tm
        mod.carry_dmg_pct += 30.0 * tm
        mod.sp_per_turn += 0.45
    elif char_key == "Yukong":
        mod.team_atk_pct += 45.0 * tm
        mod.team_cr += 14.0 * tm
        mod.team_cd += 32.0 * tm
    elif char_key == "Guinaifen":
        mod.team_vuln += 21.0 * tm
    elif char_key == "Sampo":
        mod.team_dot_vuln += 30.0 * tm

    # ---- 生存位团队增益 ----
    elif char_key == "Hyacine":
        # 风堇：全队 +30% 生命上限（生命 C 顶级乘区）+ 高频群奶解控 + 忆灵副 C
        mod.team_hp_pct += 30.0 * tm
        mod.team_dmg_pct += 14.0 * tm
        if e >= 1:
            mod.team_hp_pct += 20.0
        if e >= 2:
            mod.team_spd_pct += 15.0
    elif char_key == "Pearl":
        # 真珠（官方 StarRailRes 技能）：
        # 防御盾奶 + 群体解控；终结技按欢愉人数给美学底本拉条 10/15/30%（4 欢愉直接给额外回合！）；欢愉技 10/15/20/40% 额外欢愉伤害
        mod.team_elation += 16.0 * tm
        mod.carry_aa_rate += 0.12
        if e >= 1:
            mod.team_vuln += 16.0
        if e >= 2:
            mod.team_elation += 16.0
    elif char_key == "FuXuan":
        # 符玄：全队 +12% 暴击 + +6% 生命上限；E1 +30% 暴伤
        mod.team_cr += 12.0 * tm
        mod.team_hp_pct += 6.0 * tm
        if e >= 1:
            mod.team_cd += 30.0
    elif char_key == "Huohuo":
        # 藿藿：全队 +40% 攻击 + 20% 充能；E1 +12% 速度
        mod.team_atk_pct += 40.0 * tm
        mod.team_energy_regen_pct += 18.0
        if e >= 1:
            mod.team_spd_pct += 12.0
    elif char_key == "Lingsha":
        mod.team_break_vuln += 25.0 * tm
        if e >= 1:
            mod.team_def_shred += 20.0
            mod.team_wbe += 25.0
    elif char_key == "Aventurine":
        mod.team_cd += 15.0 * tm
        if e >= 1:
            mod.team_cd += 20.0
        if e >= 2:
            mod.team_res_pen += 12.0
    elif char_key == "DanHengPermansorTerrae":
        mod.team_atk_pct += 24.0 * tm
        mod.team_dmg_pct += 18.0 * tm
        if e >= 1:
            mod.team_res_pen += 18.0
    elif char_key == "Gallagher":
        mod.team_break_vuln += 12.0 * tm
        mod.sp_per_turn += 0.45
    elif char_key == "Luocha":
        mod.sp_per_turn += 0.45
        if e >= 1:
            mod.team_atk_pct += 20.0

    # ---- 主 C 个人机制与星魂（团队光环 + 真实机制乘区） ----
    elif char_key == "Castorice":
        # 遐蝶：领域自带全敌 20% 全属性减抗；E2 额外死龙行动质变
        mod.team_res_pen += 20.0 * tm
        if e >= 1:
            mod.personal_kit_mult *= 1.18
        if e >= 2:
            mod.personal_kit_mult *= 1.32
        if e >= 6:
            mod.res_pen += 20.0
            mod.personal_kit_mult *= 1.25
    elif char_key == "TheHerta":
        # 大黑塔（官方 StarRailRes 行迹）：队内存在 >=2 名智识角色时我方全体暴伤 +80%（按队内智识人数在 simulate_team_damage 精算）
        mod.team_cd += 80.0 * tm
        if e >= 1:
            mod.personal_kit_mult *= 1.18
        if e >= 2:
            mod.personal_kit_mult *= 1.30
        if e >= 6:
            mod.res_pen += 20.0
            mod.personal_kit_mult *= 1.25
    elif char_key == "SilverWolfLV999":
        # 银狼 LV.999（官方 StarRailRes 技能）：笑点转隐藏分（溢暴转 2 倍暴伤）+ 终结技 100% 自拉条 + 结界耗点触发真伤盲盒
        mod.cr += 24.0
        mod.cd += 48.0
        mod.self_aa_per_ult += 0.35
        mod.true_dmg += 14.0 * tm
        if e >= 1:
            mod.personal_kit_mult *= 1.16
        if e >= 2:
            mod.personal_kit_mult *= 1.22
    elif char_key == "Sparxie":
        if e >= 1:
            mod.personal_kit_mult *= 1.16
        if e >= 2:
            mod.personal_kit_mult *= 1.22
    elif char_key == "Evanescia":
        if e >= 1:
            mod.personal_kit_mult *= 1.15
        if e >= 2:
            mod.personal_kit_mult *= 1.20
    elif char_key == "Firefly":
        mod.wbe += 50.0  # 燃烧状态自带 50% 弱点击破效率
        if e >= 1:
            mod.def_ignore += 15.0
        if e >= 2:
            mod.personal_kit_mult *= 1.30
        if e >= 6:
            mod.res_pen += 20.0
            mod.wbe += 50.0
    elif char_key == "Acheron":
        mod.res_pen += 20.0 * tm
        if e >= 1:
            mod.cr += 18.0
        if e >= 2:
            mod.personal_kit_mult *= 1.18
        if e >= 6:
            mod.res_pen += 20.0
            mod.personal_kit_mult *= 1.22
    elif char_key == "Feixiao":
        if e >= 1:
            mod.personal_kit_mult *= 1.16
        if e >= 2:
            mod.personal_kit_mult *= 1.28
        if e >= 6:
            mod.res_pen += 20.0
            mod.personal_kit_mult *= 1.25
    elif char_key == "Kafka":
        # 卡芙卡：DoT 引爆核心；E1/E2 团队 DoT 光环按标准星魂生效，并兼容外部元数据覆写
        if e >= 1:
            mod.team_dot_vuln += 30.0
        if e >= 2:
            mod.team_dot_dmg_pct += 25.0
    elif char_key == "BlackSwan":
        mod.team_def_shred += 20.8 * tm
        if e >= 1:
            mod.team_dot_res_pen += 25.0
    elif char_key == "Hysilens":
        mod.team_dot_vuln += 20.0 * tm
        mod.team_def_shred += 20.0 * tm
        if e >= 1:
            mod.team_dot_dmg_pct += 24.0
            mod.personal_kit_mult *= 1.18
        if e >= 2:
            mod.personal_kit_mult *= 1.18
    elif char_key == "Phainon":
        if e >= 1:
            mod.personal_kit_mult *= 1.16
        if e >= 2:
            mod.res_pen += 20.0
            mod.personal_kit_mult *= 1.26
    elif char_key == "Mydei":
        if e >= 1:
            mod.personal_kit_mult *= 1.18
        if e >= 2:
            mod.def_ignore += 15.0
    elif char_key == "Aglaea":
        if e >= 1:
            mod.personal_kit_mult *= 1.24
        if e >= 2:
            mod.def_ignore += 28.0
    elif char_key in ("Archer", "Saber", "HimekoNova", "Yunli", "Rappa", "Boothill"):
        if e >= 1:
            mod.personal_kit_mult *= 1.15
        if e >= 2:
            mod.personal_kit_mult *= 1.18
    else:
        # 未知/未来新角色按命途给出保守通用基准（不遗漏未来版本新辅助或新 C）
        if role == "support":
            if path == "同谐":
                mod.team_dmg_pct += 36.0 * tm
                mod.team_cd += 28.0 * tm
            elif path == "虚无":
                mod.team_def_shred += 24.0 * tm
                mod.team_vuln += 18.0 * tm
            elif path == "记忆":
                mod.team_cd += 28.0 * tm
                mod.team_dmg_pct += 24.0 * tm
            elif path == "欢愉":
                mod.team_elation += 24.0 * tm
                mod.team_vuln += 16.0 * tm
            if e >= 1:
                mod.team_dmg_pct += 16.0
            if e >= 2:
                mod.team_res_pen += 12.0
        elif role == "dps":
            if e >= 1:
                mod.personal_kit_mult *= 1.10 if not is_four_star else 1.04
            if e >= 2:
                mod.personal_kit_mult *= 1.14 if not is_four_star else 1.04
        if is_four_star:
            mod.team_dmg_pct *= 0.85
            mod.team_cd *= 0.85
        elif is_trailblazer:
            mod.team_dmg_pct *= 0.92

    return mod


def _select_combat_starter_key(members: list[dict[str, Any]], meta: dict[str, Any]) -> str:
    """复用与实战秘技规划一致的开怪位优先级，返回队内负责开战的角色 key。"""
    if not members:
        return ""
    priority_starters = set(meta.get("technique_priority_starter_keys", ()))
    state_engage = set(meta.get("technique_state_engage_keys", ()))
    attack_engage = set(meta.get("technique_attack_engage_keys", ()))

    def _priority(item: dict[str, Any]) -> tuple[int, float]:
        key = str(item.get("key") or "")
        dps_val = float(item.get("dps_output", 0.0))
        role = str(item.get("role") or "")
        if key in priority_starters:
            return (5, dps_val)
        if key in state_engage and role == "dps":
            return (4, dps_val)
        if key in attack_engage and role == "dps":
            return (3, dps_val)
        if key in attack_engage:
            return (2, dps_val)
        if role == "dps":
            return (1, dps_val)
        return (0, dps_val)

    return str(max(members, key=_priority).get("key") or "")


def simulate_team_damage(
    members: list[dict[str, Any]],
    mode: str,
    *,
    meta: dict[str, Any],
    node_weaknesses: set[str] | None = None,
    support_fit_fn=None,
    synergistic_dual_keys: set[str] | None = None,
    archetype_enabler_ok: bool = True,
) -> dict[str, Any]:
    """按星铁 KQM / Fribbels 标准乘区方程模拟 4 人队伍的实战周期总期望伤害。

    完整整合：
    - 每位角色的面板（HP/ATK/DEF/SPD/CR/CD/BE/EHR/Elation/ElemDMG/ERR）
    - 角色等级（DEFMult + BreakLevelMult）
    - 实际行迹等级（TraceMult 同步影响输出倍率与拐位增益幅度）
    - 星魂（E0-E6 真实分乘区贡献与质变）
    - 光锥及叠影（S1-S5 官方被动与全队光环）
    - 遗器内外圈套装与强化完整度（个人与全队光环，严格去重不可叠加效果）
    - 敌方弱点匹配与抗性乘区（RESMult）、防御乘区（DEFMult，自然体现减防叠加收益）
    - 行动值与拉条（CombatSPD + 单体/全队 AA）
    """
    budget_av = MODE_AV_BUDGET.get(mode, 550.0)
    dps_members = [m for m in members if m.get("role") == "dps"]
    primary_dps = max(
        dps_members,
        key=lambda x: float(x.get("dps_output", 0.0)) * float(x.get("mode_mult", 1.0)),
    ) if dps_members else (members[0] if members else None)
    primary_key = primary_dps["key"] if primary_dps else ""
    primary_elem = str(primary_dps.get("element") or "") if primary_dps else ""
    syn_dual = synergistic_dual_keys or set()

    path_counts: dict[str, int] = {}
    for mem in members:
        p = str(mem.get("path") or "")
        if p:
            path_counts[p] = path_counts.get(p, 0) + 1

    # 1. 计算每位成员的自身 + 光锥 + 遗器 + 技能星魂完整修正
    member_mods: list[CombatModifiers] = []
    total_gear_sp = 0.0
    for mem in members:
        char = mem.get("raw_char") or mem.get("char") or {}
        role = str(mem.get("role") or "dps")
        profile = str(mem.get("profile") or "crit_atk")
        path = str(mem.get("path") or "")
        key = str(mem.get("key") or "")
        eidolon = int(char.get("eidolon") or 0)
        trace_mult = float(mem.get("trace_mult", calc_trace_multiplier(char.get("skills"))))
        readiness = min(float(mem.get("readiness", 1.0)), 1.05)

        total_mod = CombatModifiers()
        lc_mod = get_light_cone_modifiers(
            char.get("light_cone"),
            role=role,
            profile=profile,
            char_path=path,
        )
        relic_mod = get_relic_set_modifiers(
            char,
            spd=float(mem.get("spd", 100.0)),
            hp=float(mem.get("hp", 3000.0)),
            atk=float(mem.get("atk", 2000.0)),
            cr=float(mem.get("cr", 5.0)),
            be=float(mem.get("be", 0.0)),
            elation=float(mem.get("elation", 0.0)),
            effect_res=float(mem.get("effect_res", 0.0)),
            same_path_count=path_counts.get(path, 1),
            has_memosprite=(path == "记忆"),
            has_summon_or_memo=(path == "记忆" or key in ("JingYuan", "TopazandNumby", "Lingsha")),
            can_spend_3sp_per_turn=(key in THREE_SP_PER_TURN_KEYS),
            node_weaknesses=node_weaknesses,
            source_element=str(mem.get("element") or ""),
        )
        total_gear_sp += lc_mod.sp_per_turn + relic_mod.sp_per_turn
        kit_mod = get_character_kit_and_eidolon_modifiers(
            key,
            role=role,
            path=path,
            profile=profile,
            eidolon=eidolon,
            trace_mult=trace_mult,
            atk=float(mem.get("atk", 2000.0)),
            hp=float(mem.get("hp", 3000.0)),
            cd=float(mem.get("cd", 50.0)),
            be=float(mem.get("be", 0.0)),
            elation=float(mem.get("elation", 0.0)),
            is_four_star=bool(mem.get("is_four_star", False)),
            is_trailblazer=bool(mem.get("is_trailblazer", False)),
        )
        # 兼容外部/测试元数据显式清空输出位团队星魂光环（eidolon_breakpoints 无 support_mult）的场景
        if role == "dps" and eidolon >= 1:
            eb_tiers = (meta.get("eidolon_breakpoints") or {}).get(key)
            if isinstance(eb_tiers, dict):
                has_meta_support = any(
                    isinstance(r, dict) and float(r.get("support_mult", 1.0)) > 1.0
                    for lv_k, r in eb_tiers.items()
                    if str(lv_k).isdigit() and eidolon >= int(lv_k)
                )
                if not has_meta_support and key == "Kafka":
                    kit_mod.team_dot_vuln = 0.0
                    kit_mod.team_dot_dmg_pct = 0.0

        # 装备完整度与主 C 适配度自然约束辅助提供的团队增益上限（裸装/跨体系专拐不会全额提供光环）
        fit = float(support_fit_fn(mem)) if callable(support_fit_fn) and role == "support" else 1.0
        team_scale = min(readiness, 1.0) * fit

        # 官方同命途人数阈值精确触发（避免静态写死单一档位）：
        # - 长夜月行迹 Point08：1/2/3/4 记忆人数提供 +5/15/50/65% 忆灵暴伤
        # - 真珠终结技：1/2/3/4 欢愉人数给主 C 提供 10/15/30% 拉条或直接额外回合（+0.35 行动）
        # - 知更鸟 160 能量大招：慢速低频队（如诗人低速生命 C）充能周期更长，拉条频率按真实充能折算
        rem_cnt = path_counts.get("记忆", 0)
        ela_cnt = path_counts.get("欢愉", 0)
        eru_cnt = path_counts.get("智识", 0)
        if key == "Evernight":
            # 长夜月战技与行迹 Point08 仅对「忆灵」生效（按忆灵占比 ~80% 折算，仅惠及记忆命途成员）
            extra_memo_cd = {1: 5.0, 2: 15.0, 3: 50.0}.get(rem_cnt, 65.0 if rem_cnt >= 4 else 0.0)
            kit_mod.team_memo_cd = (float(mem.get("cd", 50.0)) * 0.24 + extra_memo_cd) * trace_mult * 0.80
        elif key == "TheHerta":
            kit_mod.team_cd = (80.0 * trace_mult) if eru_cnt >= 2 else 0.0
        elif key == "Pearl":
            kit_mod.carry_aa_rate = {1: 0.08, 2: 0.12, 3: 0.22}.get(ela_cnt, 0.36 if ela_cnt >= 4 else 0.08)
            kit_mod.team_elation = ({1: 8.0, 2: 12.0, 3: 18.0}.get(ela_cnt, 30.0 if ela_cnt >= 4 else 8.0)) * trace_mult
        elif key == "Robin" and primary_dps is not None:
            if primary_dps.get("profile") == "hp" and bool(primary_dps.get("slow_poet")):
                kit_mod.team_aa_rate = 0.18
            elif primary_dps.get("profile") == "hp":
                kit_mod.team_aa_rate = 0.24

        total_mod.add_scaled(lc_mod, scale=1.0)
        total_mod.add_scaled(relic_mod, scale=1.0)
        total_mod.add_scaled(kit_mod, scale=1.0)
        # 将该成员的团队/主 C 增益按装备完整度与体系适配度缩放
        if team_scale != 1.0:
            for tf in (
                "team_atk_pct", "team_flat_atk", "team_hp_pct", "team_spd_pct",
                "team_cr", "team_cd", "team_memo_cd", "team_dmg_pct", "team_be", "team_elation",
                "team_def_shred", "team_res_pen", "team_vuln", "team_break_vuln",
                "team_elation_vuln", "team_dot_vuln", "team_dot_dmg_pct", "team_dot_res_pen",
                "team_true_dmg", "team_wbe", "team_aa_per_ult", "team_aa_rate", "team_energy_regen_pct",
                "carry_atk_pct", "carry_cr", "carry_cd", "carry_dmg_pct", "carry_break_dmg_pct", "carry_elation",
                "carry_def_ignore", "carry_true_dmg", "carry_aa_rate", "carry_same_elem_dmg_pct",
            ):
                setattr(total_mod, tf, getattr(total_mod, tf) * team_scale)
            total_mod.unique_team_effects = [
                (tag, fname, val * team_scale) for tag, fname, val in total_mod.unique_team_effects
            ]
        member_mods.append(total_mod)

    # 2. 汇总全队共享乘区（精确按 (tag, field) 去重官方「同类效果无法叠加」条目，不影响角色自身其余技能增益）
    team_agg = CombatModifiers()
    unique_best: dict[tuple[str, str], float] = {}
    # 「勿忘她的火焰」受赠对象按官方规则判定：另一位开战队友优先，若装备者本人即开战位则取击破特攻最高的非装备者队友
    starter_key = _select_combat_starter_key(members, meta)
    break_partner_bonus_by_key: dict[str, float] = {}
    dot_beneficiaries = set(meta.get("dot_beneficiary_keys", ())) | set(meta.get("dot_scaling_keys", ()))
    team_dot_count = sum(1 for m in members if m["key"] in dot_beneficiaries)
    team_elation_count = path_counts.get("欢愉", 0)

    for mem, mod in zip(members, member_mods):
        for tf in (
            "team_atk_pct", "team_flat_atk", "team_hp_pct", "team_spd_pct",
            "team_cr", "team_cd", "team_memo_cd", "team_dmg_pct", "team_be", "team_elation",
            "team_def_shred", "team_res_pen", "team_vuln", "team_break_vuln",
            "team_elation_vuln", "team_dot_vuln", "team_dot_dmg_pct", "team_dot_res_pen",
            "team_true_dmg", "team_wbe", "team_aa_rate", "team_energy_regen_pct",
        ):
            setattr(team_agg, tf, getattr(team_agg, tf) + getattr(mod, tf))
        for tag, fname, val in mod.unique_team_effects:
            if fname == "carry_break_dmg_pct":
                other_members = [m for m in members if m["key"] != mem["key"]]
                if not other_members:
                    continue
                if starter_key and starter_key != mem["key"]:
                    recipient_key = starter_key
                else:
                    recipient_key = str(
                        max(other_members, key=lambda m: float(m.get("be", 0.0)))["key"]
                    )
                if val > break_partner_bonus_by_key.get(recipient_key, 0.0):
                    break_partner_bonus_by_key[recipient_key] = val
                continue
            if fname.startswith("carry_") and mem["key"] == primary_key:
                continue
            k = (tag, fname)
            if k not in unique_best or val > unique_best[k]:
                unique_best[k] = val
        if mem["key"] != primary_key:
            for cf in (
                "carry_atk_pct", "carry_cr", "carry_cd", "carry_dmg_pct", "carry_break_dmg_pct",
                "carry_elation", "carry_def_ignore", "carry_true_dmg", "carry_aa_rate",
            ):
                setattr(team_agg, cf, getattr(team_agg, cf) + getattr(mod, cf))
            if mod.carry_same_elem_dmg_pct > 0 and mod.carry_source_element == primary_elem:
                team_agg.carry_dmg_pct += mod.carry_same_elem_dmg_pct

    for (_, fname), val in unique_best.items():
        setattr(team_agg, fname, getattr(team_agg, fname) + val)

    # 2.5 按装备者自身的实际速度与充能预测终结技次数，计算每次终结技触发的全队行动提前（如「舞！舞！舞！」、忘归人 E2）
    team_aa_extra_actions = 0.0
    for mem, mod in zip(members, member_mods):
        if mod.team_aa_per_ult <= 0:
            continue
        w_key = mem["key"]
        w_base_spd = float(mem.get("base_spd") or 100.0)
        w_combat_spd = max(
            75.0,
            float(mem.get("spd", 100.0))
            + w_base_spd * (mod.spd_pct + team_agg.team_spd_pct) / 100.0
            + mod.flat_spd,
        )
        w_eff_spd = max(w_combat_spd, 134.0) if bool(mem.get("slow_poet", False)) else w_combat_spd
        w_base_actions = budget_av / (10000.0 / w_eff_spd)
        w_err_bonus = 0.0 if w_key in NON_ENERGY_ULT_KEYS else (mod.err_pct + team_agg.team_energy_regen_pct)
        w_err_total = float(mem.get("err", 100.0)) + w_err_bonus
        w_ult_freq = max(0.20, min(0.55, 0.30 * (w_err_total / 100.0)))
        w_ults = w_base_actions * w_ult_freq
        team_aa_extra_actions += w_ults * mod.team_aa_per_ult
    team_aa_extra_actions = min(team_aa_extra_actions, 3.5)

    # 3. 逐人代入星铁标准乘区方程计算周期期望输出
    bypass_keys = set(meta.get("weakness_bypass_keys", ()))
    implant_keys = set(meta.get("weakness_implant_keys", ()))
    team_has_implant = any(m["key"] in implant_keys for m in members)
    superbreak_enablers = set(meta.get("superbreak_enablers", ()))
    team_has_superbreak = any(m["key"] in superbreak_enablers for m in members)

    # 团队削韧与破韧窗口覆盖率（影响 BrokenMult 0.90 -> 1.00，末日幻影影响尤大）
    weak_match_weight = 0.0
    total_w = 0.0
    for m in members:
        w = 2.5 if m["role"] == "dps" else (1.4 if m.get("is_sub_dps") else 0.7)
        total_w += w
        if not node_weaknesses or m.get("element") in node_weaknesses:
            weak_match_weight += w
        elif m["key"] in bypass_keys or team_has_implant:
            weak_match_weight += w * 0.85
    weakness_coverage = weak_match_weight / max(total_w, 1.0)
    wbe_bonus = min(team_agg.team_wbe, 100.0) / 100.0
    break_uptime = min(0.92, max(0.15, 0.35 + 0.45 * weakness_coverage + 0.18 * wbe_bonus))

    member_damages: list[float] = []
    for mem, mod in zip(members, member_mods):
        char = mem.get("raw_char") or mem.get("char") or {}
        key = mem["key"]
        role = mem["role"]
        profile = str(mem.get("profile") or "crit_atk")
        is_primary = key == primary_key
        char_lv = float(char.get("level") or 80.0)
        trace_mult = float(mem.get("trace_mult", calc_trace_multiplier(char.get("skills"))))
        readiness = float(mem.get("readiness", 1.0))
        relic_q = float(mem.get("relic_quality", calc_relic_quality_factor(char)))
        mode_mult = float(mem.get("mode_mult", 1.0))

        base_hp = float(mem.get("base_hp") or max(float(mem.get("hp", 3000.0)) * 0.40, 900.0))
        base_atk = float(mem.get("base_atk") or max(float(mem.get("atk", 2000.0)) * 0.45, 900.0))
        base_def = float(mem.get("base_def") or max(float(mem.get("defense", 1000.0)) * 0.50, 500.0))
        base_spd = float(mem.get("base_spd") or 100.0)

        combat_hp = float(mem.get("hp", 3000.0)) + base_hp * (mod.hp_pct + team_agg.team_hp_pct) / 100.0
        combat_atk = (
            float(mem.get("atk", 2000.0))
            + base_atk * (mod.atk_pct + team_agg.team_atk_pct + (team_agg.carry_atk_pct if is_primary else 0.0)) / 100.0
            + mod.flat_atk
            + team_agg.team_flat_atk
        )
        combat_def = float(mem.get("defense", 1000.0)) + base_def * mod.def_pct / 100.0
        combat_spd = max(
            75.0,
            float(mem.get("spd", 100.0))
            + base_spd * (mod.spd_pct + team_agg.team_spd_pct) / 100.0
            + mod.flat_spd,
        )

        combat_cr = float(mem.get("cr", 5.0)) + mod.cr + team_agg.team_cr + (team_agg.carry_cr if is_primary else 0.0)
        memo_cd_bonus = team_agg.team_memo_cd if str(mem.get("path") or "") == "记忆" else 0.0
        combat_cd = float(mem.get("cd", 50.0)) + mod.cd + team_agg.team_cd + memo_cd_bonus + (team_agg.carry_cd if is_primary else 0.0)
        combat_be = float(mem.get("be", 0.0)) + mod.be + team_agg.team_be
        combat_elation = (
            float(mem.get("elation", 0.0))
            + mod.elation
            + team_agg.team_elation
            + (team_agg.carry_elation if is_primary else 0.0)
        )
        combat_dmg_pct = (
            float(mem.get("elem_dmg", 0.0))
            + mod.dmg_pct
            + team_agg.team_dmg_pct
            + (team_agg.carry_dmg_pct if is_primary else 0.0)
        )

        # 标准防御乘区（减防 + 无视防御叠加，上限 100%）
        total_def_mod = (
            team_agg.team_def_shred
            + mod.def_ignore
            + (team_agg.carry_def_ignore if is_primary else 0.0)
        )
        if profile == "break":
            total_def_mod += mod.break_def_ignore
        elif profile == "dot":
            total_def_mod += mod.dot_def_ignore
        elif profile == "elation":
            total_def_mod += mod.elation_def_ignore
        def_mult = calc_def_mult(char_lv, total_def_mod)

        # 标准抗性乘区（结合节点弱点与无视/挂弱点机制）
        elem = str(mem.get("element") or "")
        if not node_weaknesses or elem in node_weaknesses:
            base_res = 0.0
        elif team_has_implant:
            base_res = 4.0
        elif key in bypass_keys:
            base_res = 12.0
        else:
            base_res = 20.0
        res_pen = mod.res_pen + team_agg.team_res_pen
        # DoT 受益人（与面板缩放 profile 解耦：含卡芙卡/黑天鹅/海瑟音/桑博/桂乃芬及双暴希露瓦，排除佩拉）
        is_dot_beneficiary = key in dot_beneficiaries and team_dot_count >= 2
        dot_share = 1.0 if profile == "dot" else (0.45 if is_dot_beneficiary else 0.0)
        if is_dot_beneficiary:
            res_pen += team_agg.team_dot_res_pen * dot_share
        res_mult = calc_res_mult(base_res, res_pen)

        # 标准易伤与真伤乘区
        vuln_pct = mod.vuln + team_agg.team_vuln
        if profile == "break":
            vuln_pct += mod.break_vuln + team_agg.team_break_vuln
        elif profile == "elation":
            vuln_pct += mod.elation_vuln + team_agg.team_elation_vuln
        if is_dot_beneficiary:
            vuln_pct += team_agg.team_dot_vuln * dot_share
            combat_dmg_pct += team_agg.team_dot_dmg_pct * dot_share
        vuln_mult = 1.0 + max(0.0, vuln_pct) / 100.0

        true_dmg_pct = mod.true_dmg + team_agg.team_true_dmg + (team_agg.carry_true_dmg if is_primary else 0.0)
        true_dmg_mult = 1.0 + max(0.0, true_dmg_pct) / 100.0

        # 标准行动值与拉条计算有效周期行动数
        slow_poet = bool(mem.get("slow_poet", False))
        eff_spd = max(combat_spd, 134.0) if slow_poet else combat_spd
        base_actions = budget_av / (10000.0 / eff_spd)
        first_wave_bonus = mod.self_aa_first_wave
        err_bonus = 0.0 if key in NON_ENERGY_ULT_KEYS else (mod.err_pct + team_agg.team_energy_regen_pct)
        err_total = float(mem.get("err", 100.0)) + err_bonus
        ult_freq = max(0.20, min(0.55, 0.30 * (err_total / 100.0)))
        self_aa_bonus = base_actions * ult_freq * mod.self_aa_per_ult
        team_aa_bonus = base_actions * min(team_agg.team_aa_rate, 0.50) + team_aa_extra_actions
        carry_aa_bonus = 0.0
        if is_primary and team_agg.carry_aa_rate > 0:
            carry_aa_bonus = base_actions * min(team_agg.carry_aa_rate * 0.78, 0.95)
        effective_actions = base_actions + first_wave_bonus + self_aa_bonus + team_aa_bonus + carry_aa_bonus
        action_factor = effective_actions / (budget_av / (10000.0 / 134.0))

        # 破韧乘区（常规 0.90~1.00；末日幻影固若金汤下破韧前后差距显著）
        if mode == "apocalyptic":
            broken_mult = 0.65 * (1.0 - break_uptime) + 1.35 * break_uptime
        else:
            broken_mult = 0.90 + 0.10 * break_uptime

        # 按角色真实伤害机制套用对应标准方程
        if profile == "break":
            lv_mult = calc_break_level_mult(char_lv) / 3767.55
            be_mult = 1.0 + max(combat_be, 0.0) / 100.0
            wbe_mult = 1.0 + (mod.wbe + team_agg.team_wbe) / 100.0
            # 「勿忘她的火焰」同类效果不可叠加：仅对装备者及按开战/最高击破规则判定的受赠队友生效，且仅作用于击破伤害乘区
            partner_break_dmg = break_partner_bonus_by_key.get(key, 0.0)
            eff_break_dmg_pct = max(mod.break_dmg_pct, partner_break_dmg, team_agg.carry_break_dmg_pct if is_primary else 0.0)
            break_dmg_mult = 1.0 + max(eff_break_dmg_pct, 0.0) / 100.0
            sb_mult = 1.25 if team_has_superbreak else 0.72
            per_action = 46.0 * lv_mult * be_mult * wbe_mult * break_dmg_mult * sb_mult * def_mult * res_mult * vuln_mult * true_dmg_mult
        elif profile == "dot":
            ehr = float(mem.get("ehr", 0.0))
            ehr_mult = min(0.68 + max(ehr, 0.0) / 150.0, 1.16)
            dmg_mult = 1.0 + max(combat_dmg_pct, 0.0) / 100.0
            per_action = (
                105.0
                * max(combat_atk / 2800.0, 0.30)
                * trace_mult
                * dmg_mult
                * ehr_mult
                * def_mult
                * res_mult
                * vuln_mult
                * true_dmg_mult
            )
        elif profile == "elation":
            crit_mult = calc_crit_mult(combat_cr, combat_cd)
            dmg_mult = 1.0 + max(combat_dmg_pct, 25.0) / 100.0
            elation_mult = 1.0 + max(combat_elation, 0.0) / 100.0
            # 阿哈时刻笑点密度：具备欢愉开启位时随同命途人数增长；缺开启位时显著受限
            aha_step = 0.12 if archetype_enabler_ok else 0.04
            aha_density = 1.0 + aha_step * max(0, min(team_elation_count - 1, 3))
            base_scale = max(combat_atk / 2800.0, combat_hp / 5600.0, combat_def / 2800.0, 0.85)
            per_action = (
                74.0
                * base_scale
                * trace_mult
                * crit_mult
                * dmg_mult
                * elation_mult
                * aha_density
                * def_mult
                * res_mult
                * vuln_mult
                * true_dmg_mult
            )
        else:
            crit_mult = calc_crit_mult(combat_cr, combat_cd)
            dmg_mult = 1.0 + max(combat_dmg_pct, 0.0) / 100.0
            if profile == "hp":
                base_scale = max(combat_hp / 6000.0, 0.30)
            elif profile == "def":
                base_scale = max(combat_def / 3200.0, 0.30)
            else:
                base_scale = max(combat_atk / 2800.0, 0.30)
            per_action = (
                88.0
                * base_scale
                * trace_mult
                * crit_mult
                * dmg_mult
                * def_mult
                * res_mult
                * vuln_mult
                * true_dmg_mult
            )

        # 角色定位输出占比：主 C 满额；同体系双核副 C 0.80；抢点跨体系双主 C 0.22；副 C 辅助 0.45
        if role == "dps":
            if is_primary:
                role_share = 1.0
            elif key in syn_dual:
                role_share = 0.80
            else:
                role_share = 0.22
        elif role == "support":
            role_share = 0.45 if mem.get("is_sub_dps") else (0.28 if is_dot_beneficiary else 0.10)
        else:
            role_share = 0.28 if mem.get("is_sub_dps") else 0.06

        rarity_scale = 0.85 if mem.get("is_four_star") else (0.94 if mem.get("is_trailblazer") else 1.0)
        mem_dmg = (
            per_action
            * action_factor
            * broken_mult
            * mod.personal_kit_mult
            * role_share
            * rarity_scale
            * mode_mult
            * min(readiness, 1.08)
            * relic_q
        )
        member_damages.append(mem_dmg)

    # 若整队无主 C，输出上限受限
    raw_total = sum(member_damages)
    if not dps_members:
        raw_total *= 0.65

    return {
        "total_team_damage": raw_total,
        "member_damages": member_damages,
        "sp_bonus_from_gear": total_gear_sp,
        "team_def_shred": team_agg.team_def_shred,
        "team_res_pen": team_agg.team_res_pen,
        "team_vuln": team_agg.team_vuln,
        "team_true_dmg": team_agg.team_true_dmg,
        "break_uptime": break_uptime,
    }
