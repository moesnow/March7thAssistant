import os
import sys

# 桌面分身子会话入口：极轻量保活外壳直接驻留；任务执行器立即隐藏控制台窗口。
if sys.platform == "win32" and len(sys.argv) >= 2:
    if sys.argv[1] == "--desktop-twin-shell":
        from utils.desktop_twin_shell import run_shell_host
        sys.exit(run_shell_host())
    if "--desktop-twin-session" in sys.argv[1:]:
        from utils.desktop_twin_shell import _hide_console_window
        _hide_console_window()

import argparse
from contextlib import contextmanager, nullcontext
from utils.paths import init_process_paths
# 将当前工作目录设置为程序所在的目录，确保无论从哪里执行，其工作目录都正确设置为程序本身的位置，避免路径错误。
init_process_paths(__file__)

from utils.console import ensure_utf8_output

# 输出流固定成 UTF-8：非 UTF-8 环境（cp1252 / cp936 / cp932 的控制台或管道）下打印中文会直接抛
# UnicodeEncodeError；而且 GUI 的内嵌日志（app/content/run_controller.py）现在也按 UTF-8 解码子进程输出。
ensure_utf8_output()

from utils.dpi import configure_dpi_awareness
from utils.tasks import AVAILABLE_TASKS, CLI_ONLY_TASKS, HOST_TASKS, UNSUPPORTED_TASK, task_is_supported


configure_dpi_awareness()

# 任务完成后操作的可选值（与 assets/config/config.example.yaml 的 after_finish 一致）
from utils.runs import AFTER_FINISH_CHOICES


def _run_ocr_self_check(image_path: str) -> dict:
    """在当前进程内执行 OpenCC 与双引擎 OCR 自检，并返回结构化结果。"""
    from PIL import Image
    from opencc import OpenCC
    from module.logger import log
    from module.ocr.ocr import OCR, OCR_MODE_OPENVINO_CPU

    converted = OpenCC("t2s").convert("崩壞：星穹鐵道")
    if converted != "崩坏：星穹铁道":
        raise RuntimeError(f"OpenCC 自检异常：{converted!r}")

    with Image.open(image_path) as img:
        sample_img = img.convert("RGB")

    engines = []
    for label, force_cpu, force_onnx in (
        ("default", False, False),
        ("onnx_cpu", True, True),
    ):
        checker = OCR(logger=log)
        try:
            checker.instance_ocr(force_cpu=force_cpu, force_onnx=force_onnx)
            result = checker.recognize_multi_lines(sample_img) or []
            text = "".join(item[1][0] for item in result if item and len(item) >= 2 and item[1])
            engines.append({
                "label": label,
                "resolved_mode": checker._resolved_mode,
                "using_openvino": checker._resolved_mode == OCR_MODE_OPENVINO_CPU,
                "text": text,
            })
        finally:
            checker.exit_ocr()

    return {"opencc": converted, "engines": engines}


def parse_args():
    """解析命令行参数"""
    def _cli_example_command():
        from utils import paths
        if paths.is_macos_app_bundle():
            return 'm7a'
        if getattr(sys, 'frozen', False) and sys.platform != 'win32':
            name = os.path.basename(sys.executable)
            return f'"{name}"' if ' ' in name else name
        if sys.platform != 'win32':
            return 'python main.py'
        return 'March7th Assistant.exe'

    cli_cmd = _cli_example_command()
    agent_hint = (
        '脚本与 AI Agent 可直接调用 m7a，说明见 assets/agent/skills/march7th-assistant/SKILL.md\n'
        if sys.platform != 'win32'
        else '脚本与 AI Agent 请使用不需要管理员权限的 m7a.exe（参数相同），说明见 assets/agent/skills/march7th-assistant/SKILL.md\n'
    )
    parser = argparse.ArgumentParser(
        prog='m7a' if sys.platform == 'darwin' and getattr(sys, 'frozen', False) else 'March7th Assistant',
        description='三月七小助手 - 崩坏：星穹铁道自动化工具 (CLI)',
        epilog='更多信息请访问: https://m7a.top\n'
               f'运行自定义流程: {cli_cmd} --workflow-name "流程名称"\n'
               + agent_hint +
               '退出码: 0 成功 / 1 失败 / 2 参数错误 / 3 需先在图形界面完成首次使用确认 / '
               '4 已有任务在运行 / 5 未获得管理员权限 / 6 任务被停止',
        add_help=False,
        formatter_class=argparse.RawDescriptionHelpFormatter
    )

    # 位置参数组
    positional = parser.add_argument_group('位置参数')
    positional.add_argument(
        'task',
        nargs='?',
        choices=[*AVAILABLE_TASKS, *CLI_ONLY_TASKS],
        metavar='TASK',
        help='要执行的任务名称（可选，不指定则执行完整运行）'
    )

    # 可选参数组
    optional = parser.add_argument_group('可选参数')
    optional.add_argument(
        '--no-run-immediately',
        action='store_true',
        help='禁用立即运行'
    )
    optional.add_argument(
        '-h', '--help',
        action='help',
        help='显示此帮助信息并退出'
    )
    optional.add_argument(
        '-l', '--list',
        action='store_true',
        help='列出所有可用的任务'
    )
    optional.add_argument(
        '--list-workflows',
        action='store_true',
        help='列出所有可用的流程'
    )
    optional.add_argument(
        '--workflow-name',
        metavar='NAME',
        help='按名称运行流程（用 --list-workflows 查看可用名称）'
    )
    optional.add_argument(
        '--workflow-step-path',
        metavar='PATH',
        help='仅执行指定步骤路径，例如 0/1/2'
    )

    # 脚本与 AI Agent 参数组：查询类参数无需管理员权限，运行类参数只影响本次运行、不修改配置
    agent = parser.add_argument_group('脚本与 AI Agent')
    agent.add_argument(
        '--status',
        action='store_true',
        help='输出安装、配置与运行状态（JSON，无需管理员权限）'
    )
    agent.add_argument(
        '--version',
        action='store_true',
        help='显示版本号并退出'
    )
    agent.add_argument(
        '--json',
        action='store_true',
        help='以 JSON 输出结果（用于 --list、--list-workflows、--follow、--control、--report 与任务运行）'
    )
    agent.add_argument('--report', nargs='?', const='latest', metavar='RUN_ID',
                       help='上报一次已结束的运行（省略 RUN_ID 或用 latest 选择最近一次，无需管理员权限）')
    agent.add_argument('--report-note', default='', metavar='TEXT', help='上报问题时的补充说明')
    agent.add_argument('--report-no-frames', action='store_true', help='上报问题时不附截图')
    agent.add_argument(
        '--non-interactive',
        action='store_true',
        help='非交互模式：任何情况下都不等待按回车'
    )
    agent.add_argument(
        '--after-finish',
        metavar='ACTION',
        choices=AFTER_FINISH_CHOICES,
        help='仅本次运行生效的完成后操作，不修改配置（' + ' / '.join(AFTER_FINISH_CHOICES) + '）'
    )
    agent.add_argument(
        '--force',
        action='store_true',
        help='已有任务在运行时仍然执行（默认拒绝，避免两个自动化进程同时操作游戏）'
    )
    agent.add_argument(
        '--detach',
        action='store_true',
        help='以管理员身份启动任务后立即返回运行编号，不等待结束（仅在未提权时生效）'
    )
    agent.add_argument(
        '--follow',
        metavar='RUN_ID',
        help='跟随某次运行的输出直到结束，退出码与该运行一致（RUN_ID 可用 latest）'
    )
    agent.add_argument(
        '--control',
        nargs=2,
        metavar=('RUN_ID', 'ACTION'),
        help='向运行中的任务发送 pause / resume / stop，轮流运行另支持 skip（RUN_ID 可用 current）'
    )
    # 内部参数：未提权入口把任务交给管理员进程时传入的运行编号
    agent.add_argument('--account', metavar='UID/名称/all', help='指定本地账号或全部参与轮流的账号')
    agent.add_argument('--account-timeout', type=int, default=8 * 60 * 60, help=argparse.SUPPRESS)
    agent.add_argument('--run-id', help=argparse.SUPPRESS)
    # 内部参数：由免 UAC 计划任务启动时最小化自身窗口（计划任务无法指定窗口状态）
    agent.add_argument('--minimize-console', action='store_true', help=argparse.SUPPRESS)

    optional.add_argument("--desktop-twin-session", nargs=4, help=argparse.SUPPRESS)
    optional.add_argument("--data-dir", help="指定数据文件夹（直接使用，不迁移）")
    optional.add_argument("--data-session", help=argparse.SUPPRESS)
    from module.overview.plan import PAGE_RETRY_STEPS, STEPS, STEP_NAMES
    optional.add_argument('--retry-step', choices=sorted(STEP_NAMES.keys() - {'prepare'}), help=argparse.SUPPRESS)
    optional.add_argument('--page-task', choices=('activity', 'reward', 'echo', 'assets', 'daily', 'challenge'), help=argparse.SUPPRESS)
    optional.add_argument('--startup-task', action='store_true', help=argparse.SUPPRESS)
    optional.add_argument('--scheduled', action='store_true', help=argparse.SUPPRESS)
    optional.add_argument('--self-check-ocr', metavar='IMAGE_PATH', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.account is not None and (not args.account.strip() or any(ord(c) < 32 for c in args.account)):
        parser.error("--account 需要有效的 UID 或名称")
    if args.account_timeout <= 0:
        parser.error("--account-timeout 必须大于零")
    if args.page_task and (args.task != "routine" or args.workflow_name):
        parser.error("--page-task 只能与 routine 一起使用")
    allowed_steps = PAGE_RETRY_STEPS.get(args.page_task, ()) if args.page_task else STEPS
    if args.retry_step and args.retry_step not in allowed_steps:
        parser.error("--retry-step 必须是当前任务支持重试的步骤")
    if args.retry_step and (args.task != "routine" or args.workflow_name):
        parser.error("--retry-step 只能与 routine 一起使用")
    if sys.platform == "win32" and getattr(args, "desktop_twin_session", None):
        from utils.desktop_twin import SESSION_ENV, SessionContext
        from utils.desktop_twin_diagnostics import record_startup_error

        try:
            _ctx = SessionContext.from_args(args.desktop_twin_session)
            _ctx.check()
        except Exception as error:
            record_startup_error(args, "校验分身任务会话", error)
            print(f"桌面分身校验失败：{error}", flush=True)
            sys.exit(1)
        os.environ[SESSION_ENV] = " ".join(_ctx.as_args())
        os.environ["MARCH7TH_NON_INTERACTIVE"] = "1"
        os.environ["MARCH7TH_GUI_STARTED"] = "true"
    from utils import paths
    from utils.data_migration import initialize
    initialize(override=args.data_dir, session=args.data_session)

    # AI 助手里已安装的 Skill 副本跟随小助手更新（仅打包版；不输出内容，不影响下面查询类命令的结果）
    from utils.agent_skill import sync_installed_skills
    if not paths.readonly_role() and not os.environ.get("MARCH7TH_DESKTOP_TWIN") and not args.desktop_twin_session:
        sync_installed_skills()

    # 查询类命令只读配置：可能由未提权的 m7a.exe 调用，安装目录不一定可写
    if args.list or args.list_workflows or args.self_check_ocr:
        os.environ["MARCH7TH_CONFIG_READONLY"] = "1"

    # 处理 --version 参数
    if args.version:
        from utils.cli_entry import read_version
        print(read_version())
        sys.exit(0)

    # 内部自检：在当前进程内验证 OCR（OpenVINO + ONNX Runtime）与 OpenCC 初始化和离线推理
    if args.self_check_ocr:
        import json
        print(json.dumps(_run_ocr_self_check(args.self_check_ocr), ensure_ascii=True))
        sys.exit(0)

    # 处理 --list 参数
    if args.list:
        from module.localization import load_language
        from utils.tasks import task_display_names, tasks_for_listing

        load_language()
        names = task_display_names(tasks_for_listing(include_cli=True))
        if args.json:
            import json
            print(json.dumps([{"id": task_id, "name": name} for task_id, name in names.items()], ensure_ascii=True))
            sys.exit(0)
        print("\n可用的任务列表:")
        print("-" * 40)
        for task_id, task_name in names.items():
            print(f"  {task_id:<20} {task_name}")
        print("-" * 40)
        print("\n使用示例:")
        print(f"  启动并执行完整运行:     {cli_cmd} main")
        print(f"  执行每日实训:           {cli_cmd} daily")
        sys.exit(0)

    # 处理 --list-workflows 参数
    if args.list_workflows:
        if args.json:
            # 工作流模块初始化及读取过程可能输出日志，结构化结果只写入 stdout。
            from contextlib import redirect_stdout
            with redirect_stdout(sys.stderr):
                from module.workflow import list_workflow_names
                names = list_workflow_names()
        else:
            from module.workflow import list_workflow_names
            names = list_workflow_names()
        if args.json:
            import json
            print(json.dumps({"workflows": names}, ensure_ascii=True))
            sys.exit(0)
        print("\n可用的流程列表:")
        print("-" * 40)
        if names:
            for name in names:
                print(f"  {name}")
        else:
            print("  （暂无流程，请先在图形界面的流程编排中创建）")
        print("-" * 40)
        print("\n使用示例:")
        print(f'  运行流程:       {cli_cmd} --workflow-name "流程名称"')
        print(f'  运行指定步骤:   {cli_cmd} --workflow-name "流程名称" --workflow-step-path 0/1')
        sys.exit(0)

    # 查询类命令：无需管理员权限，不运行任务
    if args.report is not None:
        from utils.cli_entry import report_command
        sys.exit(report_command(args.report, note=args.report_note,
                                include_frames=not args.report_no_frames, json_output=args.json))

    if args.status:
        from utils.cli_entry import print_status
        sys.exit(print_status())

    if args.follow:
        from utils.cli_entry import follow_command
        sys.exit(follow_command(args.follow, json_output=args.json))

    if args.control:
        from utils.cli_entry import control_command
        sys.exit(control_command(args.control[0], args.control[1], json_output=args.json))

    if args.task and args.workflow_name:
        parser.error('不能同时指定 TASK 和 --workflow-name')

    if args.workflow_step_path and not args.workflow_name:
        parser.error('--workflow-step-path 需要配合 --workflow-name 使用')

    from utils.runs import is_valid_run_id
    if args.run_id is not None and not is_valid_run_id(args.run_id):
        parser.error('--run-id 格式无效')

    return args


args = parse_args()

desktop_twin_context = None
if sys.platform == "win32" and getattr(args, "desktop_twin_session", None):
    from utils.desktop_twin import SESSION_ENV, SessionContext
    from utils.desktop_twin_diagnostics import record_startup_error

    try:
        desktop_twin_context = SessionContext.from_args(args.desktop_twin_session)
        desktop_twin_context.check()
    except Exception as error:
        record_startup_error(args, "校验分身任务会话", error)
        print(f"桌面分身校验失败：{error}", flush=True)
        sys.exit(1)
    os.environ[SESSION_ENV] = " ".join(desktop_twin_context.as_args())
    os.environ["MARCH7TH_NON_INTERACTIVE"] = "1"
    os.environ["MARCH7TH_GUI_STARTED"] = "true"
elif sys.platform == "win32" and os.environ.get("MARCH7TH_DESKTOP_TWIN"):
    from utils.desktop_twin import SessionContext

    try:
        desktop_twin_context = SessionContext.from_environment()
        desktop_twin_context.check()
    except Exception as error:
        print(f"桌面分身校验失败：{error}", flush=True)
        sys.exit(1)
if desktop_twin_context and (args.force or args.task == "app_update"):
    print("请在主桌面执行程序更新或强制运行", flush=True)
    sys.exit(2)

from module.accounts.runtime import configure_worker
configure_worker("workflow" if args.workflow_name else args.task or "main", args.account)

# 仅本次运行生效的覆盖项：写入当前进程的环境变量，复用配置模块的环境变量覆盖机制，不改动 config.yaml
if args.non_interactive:
    os.environ["MARCH7TH_NON_INTERACTIVE"] = "1"
if args.after_finish:
    os.environ["MARCH7TH_AFTER_FINISH"] = args.after_finish


import atexit
import base64
import time

# ADB 自检通过设备端服务执行，无需 Windows 管理员权限。
adb_check_only = args.task == "adb_check" and not args.workflow_name
requires_admin = not adb_check_only

if sys.platform == 'win32':
    from utils.admin import is_user_admin
    if requires_admin and not is_user_admin():
        from unittest.mock import patch

        with patch.dict(os.environ, {"MARCH7TH_CONFIG_READONLY": "1"}):
            from module.config import cfg
            from module.config.platform import InvalidGameConnection, get_control_backend, get_ui_profile

        requested = "workflow" if args.workflow_name else args.task or "main"
        try:
            backend = get_control_backend(cfg)
            get_ui_profile(cfg)
            requires_admin = task_is_supported(requested, cfg) and not (
                (requested == "screen_test" and backend == "adb")
                or (requested in ("kitchen", "dreamland") and backend == "cloud")
            )
        except InvalidGameConnection:
            requires_admin = False  # 由运行记录入口报告无效配置，无需提权。
    # 带 --run-id 的是入口转交出来的管理员进程：即使没拿到管理员权限也不能再转交一次，否则会不断重复启动自己
    if requires_admin and not is_user_admin() and not args.run_id:
        # 未提权（终端、脚本或 AI Agent 通过 m7a.exe 调用，或源码运行）：把任务交给管理员进程执行，
        # 同时在当前终端跟随输出，结束后返回任务的真实退出码
        from utils.cli_entry import run_task_elevated
        sys.exit(run_task_elevated(sys.argv[1:], json_output=args.json, detach=args.detach))

# 由免 UAC 计划任务启动的管理员进程：与 UAC 启动的窗口一致，最小化且不抢焦点（输出已转发到调用方的终端）
if args.minimize_console:
    from utils.console import minimize_console_window
    minimize_console_window()

from utils.cli_entry import read_version
from utils.console import is_gui_started, is_docker_started, is_non_interactive
from utils.runs import (RunSession, EXIT_OK, EXIT_FAILED, EXIT_FIRST_RUN_REQUIRED, EXIT_BUSY, EXIT_ELEVATION_FAILED,
                        EXIT_STOPPED, STATUS_BLOCKED, STATUS_INTERRUPTED, STATUS_STOPPED, LOCK_BUSY, LOCK_FORCED, LOCK_UNAVAILABLE,
                        INVOKER_DESKTOP_TWIN, describe_run, exit_code_of)


def _run_invoker():
    """本次运行的发起方（写入运行记录与匿名统计）。"""
    if desktop_twin_context:
        return INVOKER_DESKTOP_TWIN
    if is_gui_started():
        return "gui"
    if is_docker_started():
        return "docker"
    if args.run_id:
        return "entry"  # 由未提权的入口（m7a.exe / 源码 main.py）转交给管理员进程
    if is_non_interactive():
        return "non_interactive"
    return "cli"


# 运行记录：分配运行编号并捕获完整输出（必须在导入日志模块之前），结束时写入结果
run_session = RunSession.begin(
    run_id=args.run_id,
    task=None if args.workflow_name else (args.task or "main"),
    workflow=args.workflow_name,
    workflow_step_path=args.workflow_step_path,
    argv=sys.argv[1:],
    invoker=_run_invoker(),
    retry_step=args.retry_step,
    trigger=('startup' if args.startup_task else 'scheduled' if args.scheduled else 'manual' if is_gui_started()
             else 'ai' if os.getenv('M7A_RUN_TRIGGER') == 'ai' else None),
    version=read_version(),
)
if args.page_task:
    run_session.update_record(page_task=args.page_task)
run_session.print_json = args.json
if desktop_twin_context:
    run_session.record["windows_session_id"] = desktop_twin_context.session.session_id
    run_session.record["windows_session_logon_time"] = desktop_twin_context.session.logon_time

if sys.platform == 'win32' and requires_admin and not is_user_admin():
    # 入口转交的管理员进程却没有管理员权限（例如免 UAC 运行的计划任务被改成了不以最高权限运行）：
    # 不执行任务，把原因写进运行记录，入口会照常转告调用方
    _message = "没有获得管理员权限，任务未运行。如果开启了免 UAC 运行，请在图形界面「设置 → 高级」中关闭后重新开启"
    print(_message, flush=True)
    run_session.note(error=_message)
    run_session.finish(EXIT_ELEVATION_FAILED)
    sys.exit(EXIT_ELEVATION_FAILED)

from module.config import cfg
from module.config.platform import (
    InvalidGameConnection, ProfileAssetNotFoundError, TouchProfileInputError,
    get_control_backend, get_ui_profile, is_touch_device, pin_game_connection,
)


def _report_invalid_connection(error):
    print(str(error), file=sys.stderr, flush=True)
    run_session.note(status=STATUS_BLOCKED, reason="invalid_game_connection", error=str(error))


try:
    get_control_backend(cfg)
    get_ui_profile(cfg)
except InvalidGameConnection as error:
    _report_invalid_connection(error)
    run_session.finish(EXIT_FAILED)
    sys.exit(EXIT_FAILED)

def _start_desktop_twin_watcher(context, control_file, *, rotation_parent=False):
    """监控宿主与分身连接；断开或宿主退出时通知任务或轮流父进程协作式停止。"""
    import threading
    from utils.pause import COMMAND_STOP, write_command

    def _watch():
        while True:
            time.sleep(1.0)
            try:
                info = context.check(require_active=False)
                active = bool(info.active)
            except Exception:
                active = False
            if not active:
                if (rotation_parent or pause_ctl.enabled) and control_file:
                    try:
                        write_command(control_file, COMMAND_STOP)
                    except OSError:
                        pass
                else:
                    log.warning("桌面分身已断开或宿主已退出，停止当前分身任务")
                    restore_temporary_graphics(final=True, blocking=False)
                    run_session.note(status=STATUS_STOPPED, reason="desktop_twin_disconnected",
                                     error="桌面分身已断开或宿主已退出")
                    run_session.finish(EXIT_STOPPED)
                    os._exit(EXIT_STOPPED)
                return

    thread = threading.Thread(target=_watch, name="M7ADesktopTwinWatch", daemon=True)
    thread.start()
    return thread


from module.accounts.runtime import AccountError, begin_account_run

try:
    if args.account == "all" or os.getenv("M7A_ROTATION_PARENT"):
        from module.accounts.rotation import join_parent, rotate
        if args.account == "all":
            if desktop_twin_context:
                _start_desktop_twin_watcher(
                    desktop_twin_context,
                    run_session.record.get("control_file"),
                    rotation_parent=True,
                )
            rotation_code = rotate(run_session, cfg, args)
            run_session.finish(rotation_code)
            sys.exit(rotation_code)
        join_parent(run_session)
    begin_account_run(cfg, args.account, "workflow" if args.workflow_name else args.task or "main", run_session)
    if not args.workflow_name and not (args.page_task or args.retry_step) and (args.task or "main") in ("main", "routine"):
        from utils.runs import publish_full_plan
        try:
            publish_full_plan(cfg, touch=get_ui_profile(cfg).name == "touch_720",
                              backend=get_control_backend(cfg), task=args.task or "main")
        except (ValueError, TypeError, KeyError, OSError) as error:
            print(f"暂时无法预览运行步骤（{type(error).__name__}），将按实际执行更新", flush=True)
except AccountError as error:
    print(str(error), flush=True)
    run_session.note(error=str(error), reason=error.reason)
    from module.accounts.messages import notify_account_error
    notify_account_error(run_session, args.account, error)
    run_session.finish(error.exit_code)
    sys.exit(error.exit_code)
except (KeyboardInterrupt, Exception) as error:
    code = EXIT_STOPPED if isinstance(error, KeyboardInterrupt) else EXIT_FAILED
    print(f"账号数据暂时无法读取（{type(error).__name__}），本次任务已停止", flush=True)
    run_session.note(error="无法准备本次账号运行，请检查账号数据", reason="account_switch_failed")
    run_session.finish(code)
    sys.exit(code)

from module.logger import log
import logging
logging.getLogger("March7thAssistant").addHandler(run_session.error_log_handler())
from module.notification import notif
from module.telemetry import telemetry
from module.notification.notification import NotificationLevel

from module.localization import load_language, tr

# 初始化界面语言（CLI 界面输出与后续 tr() 使用；日志按约定固定中文原文）
load_language()
from module.ocr import ocr
from module.workflow import WorkflowRunner, load_workflow_execution_payload, describe_available_workflows
from utils.screenshot_util import save_error_screenshot

import tasks.game as game
from module.game import cloud_game
from module.game.adb_transport import AdbError
from module.game.adb_status import publish_status
from tasks.game import GameStartupUnavailable, adb_check
from module.game.cloud import CloudGamePaidTimeExhaustedError, CloudGameZeroDurationError
from tasks.base.task_steps import GameRecoveryError
import tasks.reward as reward
import tasks.challenge as challenge
import tasks.version as version
import tasks.version.app_update as app_update_task

from tasks.daily.daily import Daily
from tasks.daily.fight import Fight
from tasks.power.power import Power
from tasks.weekly.universe import Universe
from tasks.daily.redemption import Redemption
from tasks.weekly.currency_wars import CurrencyWars
from tasks.weekly.divergent_universe import DivergentUniverse
from tasks.weekly.unknowable import UnknowableDomain
from tasks.base.genshin_starRail_fps_unlocker import Genshin_StarRail_fps_unlocker
from tasks.base import screen_test
from tasks import character_export


from utils.console import pause_on_error, pause_on_success, pause_always, is_docker_started
from utils.pause import pause_ctl, RunStopRequested, STOP_GRACE_SECONDS
from module.automation import auto
from utils.tasks import PAUSABLE_TASKS
from utils.temporary_graphics import recover_temporary_graphics, restore_temporary_graphics
from utils.windows_power import task_power_request

telemetry.init(
    enabled=cfg.get_value("telemetry_enable", True),
    telemetry_id=cfg.get_value("telemetry_id", ""),
    telemetry_secret=cfg.get_value("telemetry_secret", ""),
    version=cfg.version,
)
telemetry.track_feature("run_invoker", run_session.record["invoker"])

# 安装登记：供 AI Agent / 脚本查找本机的小助手安装位置
if not adb_check_only and not is_docker_started():
    try:
        from utils.install_registry import register_install
        register_install(cfg.version)
    except Exception:
        pass

# 会操控游戏或替换程序文件的任务：同一时间只允许一个在运行
EXCLUSIVE_ACTIONS = PAUSABLE_TASKS | {
    "game", "game_update", "game_pre_download", "app_update", "adb_check", "kitchen", "dreamland",
}


def _force_stop():
    """收到停止指令后任务迟迟走不到卡点（例如长时间等待）：写入结果后强制结束进程。"""
    log.error(f"任务未能在 {STOP_GRACE_SECONDS} 秒内停在安全位置，强制结束进程")
    run_session.note(status=STATUS_STOPPED, reason="forced_stop", error="已按停止指令强制结束")
    restore_temporary_graphics(final=True, blocking=False)
    run_session.finish(EXIT_STOPPED)
    os._exit(EXIT_STOPPED)


pause_ctl.on_stop_timeout = _force_stop


if desktop_twin_context and not os.getenv("M7A_ROTATION_PARENT"):
    _start_desktop_twin_watcher(desktop_twin_context, run_session.record.get("control_file"))


def ensure_exclusive_run():
    """取得运行锁：已有任务在操控游戏时不再启动第二个自动化进程（--force 可显式越过）。"""
    if run_session.account_prepared:
        return
    result = run_session.acquire_lock(force=args.force)
    if result.status == LOCK_BUSY:
        log.error(f"已有任务正在运行：{describe_run(result.holder)}，本次未执行。请等待其结束后再试，确需同时运行请加 --force")
        pause_on_error()
        sys.exit(EXIT_BUSY)
    if result.status == LOCK_UNAVAILABLE:
        if desktop_twin_context:
            log.error(f"无法取得桌面分身运行锁：{result.error}")
            sys.exit(EXIT_FAILED)
        # 锁文件读写失败只说明无法判断，不等于有任务在运行：照常执行（与引入运行锁之前一致），结果写入运行记录
        log.warning(f"运行锁不可用（{result.error}），无法确认是否已有其他任务在运行，本次照常执行")
    elif result.status == LOCK_FORCED:
        log.warning(f"已按 --force 继续执行，忽略正在运行的{describe_run(result.holder)}")


def first_run():
    if not is_docker_started() and not cfg.get_value(base64.b64decode("YXV0b191cGRhdGU=").decode("utf-8")):
        gui_name = "March7th Assistant.app" if sys.platform == "darwin" else "March7th Launcher"
        log.error(f"首次使用请先打开图形界面 {gui_name}，阅读并确认免责声明")
        pause_always()
        sys.exit(EXIT_FIRST_RUN_REQUIRED)


@contextmanager
def _game_connection(task_id):
    from utils.memory_diagnostics import reset_memory_context
    reset_memory_context()
    with pin_game_connection(cfg) as (backend, profile):
        if task_id == "main" and not task_is_supported(task_id, cfg):
            raise GameStartupUnavailable(tr(UNSUPPORTED_TASK))
        if task_id not in HOST_TASKS:
            game.prepare_game_connection(backend, profile.name)
        if is_touch_device(backend) and task_id not in HOST_TASKS:
            controller = game.get_game_controller(backend)
            # 设备状态面板只读取 ADB 设备端服务。
            with publish_status(controller, run_session) if backend == "adb" else nullcontext():
                try:
                    yield
                finally:
                    # 出错或被停止时也要关闭云·星穹铁道；官服和 PlayCover 只结束连接，保留游戏。
                    controller.finish_run()
        else:
            if "adb_status_endpoint" in run_session.record:
                run_session.record.pop("adb_status_endpoint")
                run_session.update_record()
            recover_temporary_graphics(log)
            try:
                yield
            finally:
                restore_temporary_graphics(final=True)


def run_main_actions(no_run_immediately=False):
    from utils.runs import effective_after_finish, publish_progress, register_failure_screenshot
    is_first_run = no_run_immediately
    while True:
        if is_first_run:
            is_first_run = False
            game.after_finish_is_loop()
            continue
        if cfg.notify_merge:
            notif.start_batch()
        telemetry.track_task_start("main")
        main_start_time = time.time()
        with _game_connection("main"):
            try:
                publish_progress(phase="prepare", current_step=None, steps=[], login_required=None,
                                 screenshot=None, screenshot_step=None, frames=[])
                version.start()
                publish_progress(phase="launch")
                game.start()
                challenge.auto_sync_presets()
                from utils.runs import publish_full_plan
                publish_full_plan(cfg, touch=get_ui_profile(cfg).name == "touch_720", backend=get_control_backend(cfg))
                publish_progress(phase="execute")
                if get_ui_profile(cfg).name == "touch_720":
                    from tasks.touch import rewards

                    success = rewards.routine(full_run=True)
                else:
                    success = Daily.start()
                publish_progress(phase="finish")
                telemetry.track_task_complete("main", success is not False, time.time() - main_start_time)
                if success is False:
                    if effective_after_finish(cfg.after_finish) == "Loop" and not is_gui_started():
                        run_session.update_record(last_failed_round={
                            "error": run_session.last_error, "screenshot": run_session.record.get("screenshot"),
                            "screenshot_step": run_session.record.get("screenshot_step"),
                            "frames": list(run_session.record.get("frames", ())),
                        })
                        game.after_finish_is_loop()
                        continue
                    notif.flush_batch()
                    if effective_after_finish(cfg.after_finish) != "Loop":
                        # 任务链已走完，普通步骤失败仍执行完成后操作，但保留失败退出码。
                        game.stop(False, success=False)
                    return False
                game.stop(True)
            except CloudGameZeroDurationError as e:
                telemetry.track_task_complete("main", False, time.time() - main_start_time)
                # 时长为 0 时重启也无法恢复：循环模式等到下次定时再运行，避免容器反复重启并推送通知
                if not game.wait_after_cloud_zero_duration(e):
                    raise
            except GameRecoveryError as error:
                telemetry.track_task_complete("main", False, time.time() - main_start_time)
                register_failure_screenshot(error.screenshot, error=str(error), kind="recovery")
                if effective_after_finish(cfg.after_finish) != "Loop" or is_gui_started():
                    notif.flush_batch()
                    raise
                release_input()
                message = cfg.notify_template["ErrorOccurred"].format(error=error)
                log.error(message)
                run_session.update_record(last_failed_round={
                    "reason": error.reason, "error": str(error), "screenshot": error.screenshot,
                    "frames": list(run_session.record.get("frames", ())),
                })
                notif.notify(content=getattr(error, "notification_message", None) or message,
                             image=error.screenshot, level=NotificationLevel.ERROR)
                game.after_finish_is_loop(preserve_game=error.preserve_game and get_control_backend(cfg) == "local")
            except Exception:
                telemetry.track_task_complete("main", False, time.time() - main_start_time)
                notif.flush_batch()
                raise


def run_sub_task(action, task_override=None):
    from utils.runs import effective_after_finish, observe_step, publish_progress

    publish_progress(phase="launch")
    # 不兼容无窗口模式的任务仅覆盖本次启动方式，不修改用户配置。
    visible_cloud_tasks = {"fight", "universe"}
    success = True
    if action not in ("currencywarstemp", "divergenttemp", "unknowabletemp"):
        game.start(headless=False if action in visible_cloud_tasks else None)
        if action not in ("screen_test", "character_export", "preset_sync"):
            challenge.auto_sync_presets()
    else:
        task_power_request.acquire(log)
        backend = get_control_backend(cfg)
        if action == "divergenttemp":
            if backend == "cloud" and not cloud_game.start_game_process():
                raise ConnectionError("启动或连接浏览器失败")
            game.switch_to_game()
        elif backend == "cloud":
            if not game.connect_to_running_cloud_game():
                raise GameStartupUnavailable("连续无法连接正在运行的云游戏，请检查会话后继续任务")
        else:
            game.prepare_local_takeover()

    def _run_loop_task_with_telemetry(task_id, task_fn):
        from utils.memory_diagnostics import reset_memory_context
        while True:
            reset_memory_context()
            pause_ctl.checkpoint()
            telemetry.track_task_start(task_id)
            task_start_time = time.time()
            try:
                success = bool(task_fn())
                telemetry.track_task_complete(task_id, success, time.time() - task_start_time)
            except Exception:
                telemetry.track_task_complete(task_id, False, time.time() - task_start_time)
                raise

    def currencywars(mode=None):
        war = CurrencyWars()
        if mode == "loop":
            _run_loop_task_with_telemetry("currencywarsloop", lambda: war.start(loop=True))
        else:
            return war.start(resume=mode == "temp")

    def divergent(mode=None):
        universe = DivergentUniverse()
        if mode == "loop":
            _run_loop_task_with_telemetry("divergentloop", universe.start)
        elif mode == "temp":
            return universe.start(resume=True)
        else:
            return universe.start()

    sub_tasks = {
        "routine": Daily.routine,
        "daily": Daily.run_standalone,
        "power": Power.run,
        "currencywars": lambda: currencywars(),
        "currencywarsloop": lambda: currencywars("loop"),
        "currencywarstemp": lambda: currencywars("temp"),
        "divergent": lambda: divergent(),
        "divergentloop": lambda: divergent("loop"),
        "divergenttemp": lambda: divergent("temp"),
        "unknowable": lambda: UnknowableDomain().start(),
        "unknowabletemp": lambda: UnknowableDomain().start(resume=True),
        "fight": Fight.start,
        "screen_test": screen_test.run,
        "character_export": character_export.run,
        "preset_sync": challenge.sync_presets,
        "universe": lambda: Universe.start(category="universe"),
        "forgottenhall": lambda: challenge.start("memoryofchaos"),
        "purefiction": lambda: challenge.start("purefiction"),
        "apocalyptic": lambda: challenge.start("apocalyptic"),
        "redemption": Redemption.start
    }
    publish_progress(phase="execute")
    task = task_override or sub_tasks.get(action)
    if task:
        if action != "routine":
            task = observe_step(action, task)
        if action in ("currencywarsloop", "divergentloop"):
            task()
        else:
            telemetry.track_task_start(action)
            task_start_time = time.time()
            try:
                result = task()
                success = result is not False
                telemetry.track_task_complete(action, success, time.time() - task_start_time)
            except Exception:
                telemetry.track_task_complete(action, False, time.time() - task_start_time)
                raise
    publish_progress(phase="finish")
    if action not in ("screen_test", "character_export", "preset_sync"):
        if success:
            game.stop(False)
        elif effective_after_finish(cfg.after_finish) == "Exit":
            # 失败时仅响应显式退出游戏，不执行成功后的系统操作或循环等待。
            game.get_game_controller().stop_game()
    return success


def run_sub_task_gui(action):
    gui_tasks = {
        "universe_gui": Universe.gui,
        "fight_gui": Fight.gui
    }
    task = gui_tasks.get(action)
    if task and not task():
        pause_always()
    sys.exit(0)


def run_sub_task_update(action):
    update_tasks = {
        "universe_update": Universe.update,
        "fight_update": Fight.update,
        "mobileui_update": Genshin_StarRail_fps_unlocker.update
    }
    task = update_tasks.get(action)
    if task:
        task()
    pause_always()
    sys.exit(0)


def run_notify_action():
    from utils.christmas import notification_logo

    notif.notify(content=cfg.notify_template['TestMessage'], image=str(notification_logo()), level=NotificationLevel.ALL)
    pause_always()
    sys.exit(0)


def run_workflow_action(workflow_name: str, workflow_step_path=None):
    # 先校验用户输入（名称/步骤路径），再做游戏窗口检查与切换：
    # 名称错误不应要求游戏在运行才能得到反馈
    try:
        workflow = load_workflow_execution_payload(workflow_name, workflow_step_path)
    except ValueError:
        # 名称/步骤路径错误属于用户输入问题：给出可用流程清单，不走异常通知/截图
        step_hint = f"（步骤路径：{workflow_step_path}）" if workflow_step_path else ""
        log.error(
            f"未找到流程「{workflow_name}」或步骤路径无效{step_hint}"
            f"；可用流程：{describe_available_workflows()}（使用 --list-workflows 查看）"
        )
        sys.exit(1)
    ensure_exclusive_run()
    task_power_request.acquire(log)
    # 与流程编排启动语义一致：游戏未启动或无法切换到游戏窗口时直接报错终止，
    # 避免按键/点击打进当前聚焦的其它窗口（定时任务、命令行直跑均在此收口）
    if not game.ensure_game_ready():
        sys.exit(1)
    runner = WorkflowRunner(
        log_callback=lambda message: print(message, flush=True),
        mirror_to_project_log=False,
    )
    return runner.run(workflow)


def main(action=None, no_run_immediately=False, workflow_name=None, workflow_step_path=None):
    task_id = "workflow" if workflow_name else action or "main"
    supported = task_is_supported(task_id, cfg)
    step = run_session.record.get("retry_step") if task_id == "routine" else None
    step_name = None
    if isinstance(step, str):
        # 设备可能在用户发起重试后改变。连接游戏前再校验一次具体步骤。
        from module.overview.plan import STEP_NAMES, retry_step_supported
        supported = supported and retry_step_supported(step, cfg)
        step_name = STEP_NAMES.get(step)
    if not supported:
        title = workflow_name or tr(step_name or (AVAILABLE_TASKS | CLI_ONLY_TASKS).get(task_id, task_id))
        message = f"{tr(UNSUPPORTED_TASK)}（{title}）"
        run_session.note(status="blocked", reason="unsupported_backend", error=message)
        log.warning(message)
        return False

    # A completed retry must not prepare a connection or trigger post-run actions.
    if isinstance(step, str):
        from module.overview import plan

        try:
            touch = get_ui_profile(cfg).name == "touch_720"
        except InvalidGameConnection:
            # Keep the existing error handling for an invalid connection.
            pass
        else:
            state = plan.completed_retry_state(step, cfg, touch=touch, page=run_session.record.get("page_task"))
            if state is not None:
                from module.overview.cards import STATUS_TEXT

                task, reason = step_name, STATUS_TEXT[state]
                message = f"{tr('未执行')}「{tr(task)}」：{tr(reason)}"
                run_session.note(status="blocked", reason="retry_already_completed", error=message)
                log.info(f"未执行「{task}」：{reason}")
                return False

    try:
        if task_id == "main":
            return _run_action(action, no_run_immediately, workflow_name, workflow_step_path)
        # 完整运行逐轮管理连接，独立任务则在退出前清理本次连接。
        with _game_connection(task_id):
            return _run_action(action, no_run_immediately, workflow_name, workflow_step_path)
    finally:
        # 任务失败时也更新核对过的登录，正常结束时 game.stop 已经做过。
        game.renew_login(cfg)
        task_power_request.release(log)


def _run_action(action=None, no_run_immediately=False, workflow_name=None, workflow_step_path=None):
    from utils.runs import publish_progress

    touch = get_ui_profile(cfg).name == "touch_720"
    touch_tasks = {"routine", "daily", "power"}
    backend = get_control_backend(cfg)
    first_run()
    # 启动暂停控制器（仅在 GUI 注入了 MARCH7TH_CONTROL_FILE 时生效，其余场景惰性关闭）
    pause_ctl.start()
    telemetry.track_startup(backend)

    if workflow_name:
        publish_progress(phase="execute")
        return run_workflow_action(workflow_name, workflow_step_path)

    if (action or "main") in EXCLUSIVE_ACTIONS:
        ensure_exclusive_run()

    if action == "adb_check":
        if backend != "adb":
            raise AdbError("backend_required", tr("ADB 自检需要设置 control_backend: adb"))
        publish_progress(phase="execute")
        task_power_request.acquire(log)
        return adb_check.run(game.get_game_controller("adb"))

    if action == "dreamland":
        from tools.dreamland import (
            EpilogueWalkRequired,
            PrerequisiteRequired,
            enter_dreamland,
            fast_input,
            game_screen_ready,
            run_flow,
        )

        publish_progress(phase="launch")
        game.start(screen_ready=game_screen_ready, preserve_cloud_session=True)
        publish_progress(phase="execute")
        telemetry.track_task_start(action)
        task_start_time = time.time()
        try:
            with fast_input():
                enter_dreamland(timeout=90, echo=log.info)
                completed = run_flow(max_minutes=90, echo=log.info)
        except (EpilogueWalkRequired, PrerequisiteRequired) as error:
            telemetry.track_task_complete(action, False, time.time() - task_start_time)
            log.warning(str(error))
            run_session.note(reason=error.reason, error=str(error))
            return False
        except Exception:
            telemetry.track_task_complete(action, False, time.time() - task_start_time)
            raise
        if not completed:
            telemetry.track_task_complete(action, False, time.time() - task_start_time)
            message = "二相乐园游梦记尚有部分限时项未自动清完，请检查活动内「限时奖励」进度"
            log.warning(message)
            run_session.note(error=message)
            return False
        telemetry.track_task_complete(action, True, time.time() - task_start_time)
        return True

    if action == "kitchen":
        from pathlib import Path

        from tools.kitchen import kitchen_samples
        from tools.kitchen_entry import enter_kitchen
        from tools.kitchen_flow import fast_input, game_screen_ready, run_flow
        from utils.paths import logs_dir

        publish_progress(phase="launch")
        game.start(screen_ready=game_screen_ready, preserve_cloud_session=True)
        publish_progress(phase="execute")
        debug_dir = os.environ.get("M7A_KITCHEN_SAMPLE_DIR")
        sample_dir = Path(debug_dir) if debug_dir else Path(logs_dir()) / "kitchen"
        # 进度经日志模块输出，图形界面才能显示时间和级别；只打印纯文本时两列都是空的。
        with kitchen_samples(progress=bool(debug_dir)), fast_input():
            enter_kitchen(sample_dir / "entry", wait_for_game=60, echo=log.info)
            completed = run_flow(sample_dir, max_minutes=120, wait_for_game=60, echo=log.info)
        if not completed:
            # 主线已完成，但「神的甜品店」营业一轮没有自动完成：按未完成结束，不能记成成功。
            message = "欢闹厨房主线已完成，但未能自动完成「神的甜品店」营业一轮，请手动和幻太子对话后营业一轮"
            log.warning(message)
            run_session.note(error=message)
            return False
        return True

    # 完整运行
    if action is None or action == "main":
        return run_main_actions(no_run_immediately)

    # 子任务
    elif action in ["routine", "daily", "power", "currencywars", "currencywarsloop", "currencywarstemp", "divergent", "divergentloop", "divergenttemp", "unknowable", "unknowabletemp", "fight", "universe", "forgottenhall", "purefiction", "apocalyptic", "redemption", "screen_test", "character_export", "preset_sync"]:
        page_task = run_session.record.get("page_task")
        retry_step = run_session.record.get("retry_step")
        if action == "routine" and isinstance(page_task, str):
            from tasks.page_actions import run_page
            from module.task_catalog import BY_ID
            if touch and not BY_ID[page_task].touch:
                log.warning("触屏模式不支持此项任务")
                return False
            if page_task == "challenge" and not any(cfg.get_value(switch, False) for switch in BY_ID["challenge"].switches):
                log.warning("逐光捡金未启用任何模式，请至少启用混沌回忆、虚构叙事或末日幻影中的一个模式")
                return False
            return run_sub_task(action, task_override=lambda: run_page(page_task, cfg, touch=touch, retry_step=retry_step))
        if action == "routine" and isinstance(retry_step, str):
            if touch:
                from tasks.touch import rewards

                return run_sub_task(action, task_override=lambda: rewards.routine(full_run=True, only=retry_step))
            return run_sub_task(action, task_override=lambda: Daily.start(only=retry_step))
        if touch and action in touch_tasks:
            from tasks.touch import power, rewards

            touch_actions = {
                "daily": rewards.run_daily_training,
                "power": power.run_standalone,
                "routine": rewards.routine,
            }
            return run_sub_task(action, task_override=touch_actions[action])
        return run_sub_task(action)

    publish_progress(phase="launch" if action == "game" else "execute")
    # 子任务 原生图形界面
    if action in ["universe_gui", "fight_gui"]:
        run_sub_task_gui(action)

    # 子任务 更新项目
    elif action in ["universe_update", "fight_update", "mobileui_update"]:
        run_sub_task_update(action)

    elif action == "game":
        game.start(optimize_graphics=False)
        challenge.auto_sync_presets()

    elif action == "app_update":
        app_update_task.start()

    elif action == "game_update":
        game.update_via_launcher()

    elif action == "game_pre_download":
        game.pre_download_via_launcher()

    elif action == "notify":
        run_notify_action()

    else:
        log.error(f"未知任务: {action}")
        pause_on_error()
        sys.exit(1)


def release_input(close=False):
    """释放（或关闭）输入后端持有的键鼠；清理失败只记录，不能改变本次运行的结束方式。"""
    try:
        if close:
            auto.close_input()
        elif auto.input_handler is not None:
            auto.input_handler.release_all()
    except Exception as e:
        log.warning(f"输入清理失败: {e}")


# 程序结束时的处理器
def exit_handler():
    """注册程序退出时的处理函数，用于清理输入、OCR和调试资源."""
    release_input(close=True)
    try:
        pause_ctl.stop()
    except Exception as e:
        log.warning(f"输入清理失败: {e}")
    telemetry.shutdown()
    ocr.exit_ocr()
    # 清理调试叠加层
    try:
        auto.shutdown_debug()
    except Exception:
        pass


if __name__ == "__main__":
    # 外层负责把任何方式的退出（sys.exit、异常、正常返回）写入运行记录并释放运行锁
    try:
        try:
            atexit.register(exit_handler)
            args.no_run_immediately = args.no_run_immediately or cfg.get_value("no_run_immediately", False)
            if args.workflow_name:
                result = main(
                    no_run_immediately=args.no_run_immediately,
                    workflow_name=args.workflow_name,
                    workflow_step_path=args.workflow_step_path,
                )
            elif args.task:
                result = main(action=args.task, no_run_immediately=args.no_run_immediately)
            else:
                result = main(no_run_immediately=args.no_run_immediately)
            if result is False:
                # 任务链正常返回失败。异常退出也会返回 1，不能只靠退出码判断是否部分完成。
                run_session.note(steps_finished=True)
                sys.exit(1)
        except KeyboardInterrupt:
            release_input(close=True)
            run_session.note(status=STATUS_INTERRUPTED, error="手动强制停止")
            log.error("发生错误: 手动强制停止")
            pause_on_error()
            sys.exit(1)
        except RunStopRequested as e:
            # 外部停止指令（图形界面停止按钮或 --control <运行编号> stop）：不再发出任何键鼠操作，
            # 也不按错误处理（不截图、不推送）
            release_input(close=True)
            connection = getattr(e, "game_connection", None)
            if connection and connection[0] == "cloud" and args.task not in HOST_TASKS:
                cloud_game.preserve_running_browser()
            try:
                pause_ctl.stop()
            except Exception as e:
                log.warning(f"输入清理失败: {e}")
            run_session.note(status=STATUS_STOPPED)
            log.warning("任务已按停止指令结束")
            sys.exit(EXIT_STOPPED)
        except CloudGamePaidTimeExhaustedError as error:
            release_input()
            run_session.note(error=str(error), reason="cloud_game_paid_time_exhausted")
            notif.flush_batch()
            sys.exit(EXIT_FAILED)
        except InvalidGameConnection as error:
            _report_invalid_connection(error)
            sys.exit(EXIT_FAILED)
        except (AdbError, ProfileAssetNotFoundError, TouchProfileInputError) as e:
            release_input()
            run_session.note(error=str(e))
            log.error(str(e))
            sys.exit(EXIT_FAILED)
        except Exception as e:
            release_input()
            from module.accounts.runtime import AccountError
            if isinstance(e, AccountError):
                run_session.note(reason=e.reason, error=str(e))
                log.error(str(e))
                from module.accounts.messages import notify_account_error
                notify_account_error(run_session, args.account, e)
                sys.exit(e.exit_code)
            telemetry.track_error(type(e).__name__, str(e))
            from utils.memory_diagnostics import task_error_message
            message = task_error_message(e, log)
            formatted = cfg.notify_template['ErrorOccurred'].format(error=message)
            log.error(formatted)
            terminal = isinstance(e, GameRecoveryError)
            connection = getattr(e, "game_connection", None)
            with pin_game_connection(cfg, connection=connection) if connection else nullcontext():
                if terminal and get_control_backend(cfg) == "cloud":
                    cloud_game.preserve_running_browser()
                if terminal:
                    from utils.runs import register_failure_screenshot
                    screenshot_path = e.screenshot
                    register_failure_screenshot(screenshot_path, error=message, kind="recovery")
                else:
                    screenshot_path = save_error_screenshot(log, error=message, kind="exception")
            run_session.note(error=message, screenshot=screenshot_path, reason=e.reason if terminal else None)
            # 合并模式下先发送已收集的通知
            notif.flush_batch()
            # 发送通知，如果有截图则附带截图
            notify_kwargs = {
                'content': getattr(e, "notification_message", None) or formatted,
                'level': NotificationLevel.ERROR
            }
            if screenshot_path:
                notify_kwargs['image'] = screenshot_path
            notif.notify(**notify_kwargs)
            if not terminal:
                pause_on_error()
            sys.exit(EXIT_FAILED)
    except SystemExit as e:
        run_session.finish(exit_code_of(e))
        raise
    except BaseException as e:
        run_session.note(error=f"{type(e).__name__}: {e}")
        run_session.finish(EXIT_FAILED)
        raise
    else:
        run_session.finish(EXIT_OK)
