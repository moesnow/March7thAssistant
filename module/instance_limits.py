"""Game power cost and maximum waves per challenge."""
GOLDEN_CALYX = "拟造花萼（金）"
CRIMSON_CALYX = "拟造花萼（赤）"
STAGNANT_SHADOW = "凝滞虚影"
CAVERN = "侵蚀隧洞"
ECHO = "历战余响"
ORNAMENT = "饰品提取"
INSTANCE_LIMITS = {
    GOLDEN_CALYX: (10, 24), CRIMSON_CALYX: (10, 24), STAGNANT_SHADOW: (30, 8),
    CAVERN: (40, 6), ECHO: (30, 3), ORNAMENT: (40, 6),
}
RENAMED_ECHO = ("蛀星的旧靥", "蛀星的旧魇")


def normalize_renamed_instance_value(key, value):
    """3.2 关卡更名。读取与对比时兼容旧名称，不修改入参和用户文件。"""
    old_echo, new_echo = RENAMED_ECHO
    if key == "instance_names" and isinstance(value, dict) and value.get(ECHO) == old_echo:
        return {**value, ECHO: new_echo}
    if key == "power_plan" and isinstance(value, list):
        if any(isinstance(row, list) and len(row) >= 2 and row[0] == ECHO and row[1] == old_echo for row in value):
            return [
                [row[0], new_echo, *row[2:]]
                if isinstance(row, list) and len(row) >= 2 and row[0] == ECHO and row[1] == old_echo
                else row
                for row in value
            ]
    if key == "instance_teams" and isinstance(value, list):
        if any(isinstance(rule, dict) and rule.get("instance_name") == old_echo for rule in value):
            return [
                {**rule, "instance_name": new_echo}
                if isinstance(rule, dict) and rule.get("instance_name") == old_echo
                else rule
                for rule in value
            ]
    return value
