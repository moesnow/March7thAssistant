# coding:utf-8
"""设置页和向导的 YaaGL 环境检查卡片，外观和交互与 PlayCover 环境检查一致。"""
from app.card.adb_setting_cards import EnvironmentCheckCard
from app.tools import yaagl_service
from module.localization import tr


class YaaGLEnvironmentCard(EnvironmentCheckCard):
    def __init__(self, parent=None, *, run_checks=None, blocker=None):
        super().__init__(tr("逐项检查这台 Mac 能不能通过 YaaGL 运行，不会启动游戏，也不会操作键鼠"),
                         yaagl_service.check_titles(),
                         run_checks or yaagl_service.run_environment_checks, parent, blocker=blocker)
