# coding:utf-8
"""设置 → 关于 →「AI 助手」：复制给 AI 助手的提示词。"""
import os
from pathlib import Path

from module.config import cfg
from module.localization import tr
from utils import paths

# 随包发布的 AI Agent 使用说明（Skill），相对程序目录
SKILL_DIR = os.path.join("assets", "agent", "skills", "march7th-assistant")


def build_agent_prompt(install_dir=None) -> str:
    """带上本机安装目录与版本，让 AI 助手直接读取随包发布的使用说明（Skill）。"""
    bundle = paths.bundle_path()
    use_bundle = False
    if bundle is not None:
        if install_dir is None:
            use_bundle = True
        else:
            try:
                resolved = Path(install_dir).resolve()
                use_bundle = resolved in (bundle.resolve(), paths.resource_dir().resolve())
            except OSError:
                use_bundle = False

    if use_bundle:
        display_install_dir = str(bundle)
        skill_dir = os.path.join(str(paths.resource_dir()), SKILL_DIR)
    else:
        display_install_dir = os.path.abspath(install_dir or ".")
        skill_dir = os.path.join(display_install_dir, SKILL_DIR)

    prompt = tr(
        "我在这台电脑上安装了「三月七小助手」（崩坏：星穹铁道自动化工具），版本 {version}，安装目录：{install_dir}\n"
        "请先阅读 {skill_file} ，按其中的说明帮我操作它；如果当前无法访问本机文件或处于云端沙箱，请先提醒我切换到桌面端的本地模式。\n"
        "如果你支持 Skill（技能），请把文件夹 {skill_dir} 复制到你会加载的用户级技能目录"
        "（支持 ~/.agents/skills/ 时优先放这里，否则放到你自己的技能目录），以后就不需要我再提供这段说明。"
    ).format(
        version=cfg.version,
        install_dir=display_install_dir,
        skill_file=os.path.join(skill_dir, "SKILL.md"),
        skill_dir=skill_dir,
    )
    if use_bundle:
        extra = tr("命令行入口：{cli_path}，数据目录：{data_dir}").format(
            cli_path=paths.cli_executable_path(),
            data_dir=paths.data_dir(),
        )
        return f"{prompt}\n{extra}"
    return prompt
