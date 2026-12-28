"""二相乐园游梦记（「嗯呢」乐园交响！）活动自动化包。"""
from tools.dreamland.entry import enter_dreamland
from tools.dreamland.flow import run_flow
from tools.dreamland.io import (
    EpilogueWalkRequired,
    GameUnavailable,
    PrerequisiteRequired,
    fast_input,
    game_screen_ready,
    prepare_game,
)

__all__ = [
    "EpilogueWalkRequired",
    "GameUnavailable",
    "PrerequisiteRequired",
    "enter_dreamland",
    "fast_input",
    "game_screen_ready",
    "prepare_game",
    "run_flow",
]
