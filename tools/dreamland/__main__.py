"""源码调试入口：`uv run python -m tools.dreamland`。"""
from __future__ import annotations

import argparse
import sys

from tools.dreamland import (
    EpilogueWalkRequired,
    PrerequisiteRequired,
    enter_dreamland,
    fast_input,
    prepare_game,
    run_flow,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="二相乐园游梦记（「嗯呢」乐园交响！）源码运行入口")
    parser.add_argument("--max-minutes", type=int, default=90, help="最长运行时长（分钟）")
    parser.add_argument("--entry-only", action="store_true", help="仅测试进入活动主界面")
    parser.add_argument("--skip-story", action="store_true", help="本次自动跳过活动剧情与过场")
    args = parser.parse_args(argv)

    def echo(msg: str) -> None:
        print(msg, flush=True)

    if args.skip_story:
        from module.config import cfg

        cfg.set_value("dreamland_skip_story", True)

    prepare_game()
    with fast_input():
        try:
            if args.entry_only:
                kind = enter_dreamland(echo=echo)
                echo(f"入口测试完成，当前界面：{kind}")
                return 0
            completed = run_flow(max_minutes=args.max_minutes, echo=echo)
            return 0 if completed else 1
        except EpilogueWalkRequired as err:
            echo(f"[需要手动跑图] {err}")
            return 2
        except PrerequisiteRequired as err:
            echo(f"[需要手动完成前置] {err}")
            return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
