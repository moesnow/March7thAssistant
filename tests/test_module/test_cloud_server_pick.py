"""「排队最少」选服的纯文本解析和推进步骤，不连设备。"""
from types import SimpleNamespace

from module.game.adb_cloud import (CloudAppStartup, _Node as Node, _Text, _format_wait, _node_rows,
                                    _node_status_level, _queue_short, _queue_wait)


def row(text, left, top, right, bottom):
    return _Text(text, left, top, right, bottom)


def node_page(*nodes):
    """nodes 是 (名称, 延迟, 状态) 三元组，按行排下去。"""
    rows = [row("节点选择", 600, 30, 660, 55)]
    for index, (name, latency, status) in enumerate(nodes):
        top = 120 + index * 80
        rows.append(row(name, 100, top, 160, top + 25))
        rows.append(row(f"{latency}ms", 300, top, 350, top + 25))
        rows.append(row(status, 800, top, 840, top + 25))
    return rows


def queue_dialog(minutes):
    return [
        row("请选择排队队列", 500, 20, 780, 50),
        row("星云币时长快速通道队列", 200, 100, 600, 125),
        row("预计等待1分钟", 200, 130, 400, 155),
        row("普通队列", 200, 300, 320, 325),
        row(f"预计等待{minutes}分钟", 200, 330, 480, 355),
    ]


class Inputs:
    """只记下滑动方向，不碰设备。"""

    def __init__(self):
        self.drags = []

    def mouse_drag(self, start_x, start_y, end_x, end_y, duration=0.5, end_pause=0.0, repeats=1):
        self.drags.append((start_y, end_y))
        return True


def picker():
    server = object.__new__(CloudAppStartup)
    server.config = SimpleNamespace(cloud_game_server_mode="shortest_queue")
    server.node_plan = None
    server.repeat_seq = 0
    server.deadline = float("inf")
    server.steps = []
    def click(action, item, inputs):
        server.steps.append(action)
        return True
    server._click = click
    server.node_unread = 0
    return server


def test_node_rows_pair_each_line():
    rows = node_page(("节点1", 18, "空闲"), ("节点2", 45, "少量"), ("节点3", 120, "多"))

    assert [(node.name, node.latency, node.status) for node in _node_rows(rows)] == [
        ("节点1", 18, "空闲"), ("节点2", 45, "少量"), ("节点3", 120, "多")]


def test_node_rows_drop_lines_without_latency():
    rows = [row("节点7", 100, 120, 160, 145), row("空闲", 800, 120, 840, 145)]

    assert _node_rows(rows) == []


def test_a_line_without_a_status_is_still_clickable():
    """OCR 漏了状态字也不能把整行丢掉，按非空闲算，照样点开量排队。"""
    rows = [row("节点7", 100, 120, 160, 145), row("30ms", 300, 120, 350, 145)]

    parsed = _node_rows(rows)
    assert [(node.name, node.status) for node in parsed] == [("节点7", "非空闲")]
    assert parsed[0].point == ((100 + 160) / 2, (120 + 145) / 2)


def test_click_point_follows_the_node_name_not_the_status():
    """点哪儿只认节点名那一块的坐标，状态文字改多宽都不影响。"""
    rows = [row("节点5", 100, 300, 180, 325), row("88ms", 300, 300, 350, 325), row("爆满", 900, 300, 980, 325)]

    assert _node_rows(rows)[0].point == ((100 + 180) / 2, (300 + 325) / 2)


def test_queue_wait_ignores_the_fast_lane_above():
    assert _queue_wait(queue_dialog(30)) == 30 * 60


def test_queue_wait_accepts_a_single_line():
    rows = [row("普通队列预计等待8分钟", 200, 300, 600, 325)]

    assert _queue_wait(rows) == 8 * 60


def test_queue_wait_uses_the_upper_bound_of_a_range():
    rows = [row("普通队列", 200, 300, 320, 325), row("预估排队时间30~40分钟", 200, 330, 480, 355)]

    assert _queue_wait(rows) == 40 * 60


def test_scan_measures_every_node_and_picks_the_shortest():
    server, inputs = picker(), Inputs()
    nodes = node_page(("节点1", 45, "少量"), ("节点2", 120, "多"))

    server._pick_server(nodes, inputs)               # 认出节点页，开始扫描
    assert server.node_plan["stage"] == "scan"
    server._pick_server(nodes, inputs)               # 点开节点1
    server._pick_server(queue_dialog(20), inputs)    # 读到 20 分钟，按返回
    server._pick_server(nodes, inputs)               # 框关掉
    server._pick_server(nodes, inputs)               # 点开节点2
    server._pick_server(queue_dialog(2), inputs)     # 读到 2 分钟
    server._pick_server(nodes, inputs)               # 框关掉
    assert server.node_plan["waits"] == {"节点1": 20 * 60, "节点2": 2 * 60}

    for _ in range(7):                               # 翻到上限，收工并挑目标
        server._pick_server(nodes, inputs)

    assert server.node_plan["stage"] in ("locate", "enter")
    assert server.node_plan["target"].name == "节点2"


def test_nodes_below_the_fold_are_found_by_swiping():
    server, inputs = picker(), Inputs()
    page1 = node_page(("节点1", 45, "少量"))
    page2 = node_page(("节点2", 90, "多"))

    server._pick_server(page1, inputs)
    server._pick_server(page1, inputs)
    server._pick_server(queue_dialog(15), inputs)
    server._pick_server(page1, inputs)
    server._pick_server(page1, inputs)               # 这一页没东西了，往下翻
    assert inputs.drags and inputs.drags[-1][0] > inputs.drags[-1][1]

    server._pick_server(page2, inputs)               # 新的一页，认出节点2
    assert [node.name for node in server.node_plan["nodes"]] == ["节点1", "节点2"]
    server._pick_server(page2, inputs)               # 点开节点2
    server._pick_server(queue_dialog(3), inputs)     # 读到 3 分钟
    server._pick_server(page2, inputs)
    for _ in range(7):
        server._pick_server(page2, inputs)

    assert server.node_plan["stage"] in ("locate", "enter")
    assert server.node_plan["target"].name == "节点2"


def test_an_idle_node_on_a_later_page_wins_without_being_measured():
    server, inputs = picker(), Inputs()
    page1 = node_page(("节点1", 45, "少量"))
    page2 = node_page(("节点2", 18, "空闲"))

    server._pick_server(page1, inputs)
    server._pick_server(page1, inputs)
    server._pick_server(queue_dialog(15), inputs)
    server._pick_server(page1, inputs)
    server._pick_server(page1, inputs)
    server._pick_server(page2, inputs)
    server._pick_server(page2, inputs)               # 空闲，不用点开
    for _ in range(7):
        server._pick_server(page2, inputs)

    assert server.node_plan["stage"] in ("locate", "enter")
    assert server.node_plan["target"].name == "节点2"
    assert server.node_plan["waits"] == {"节点1": 15 * 60}


def test_queue_dialog_that_never_closes_gives_up_the_scan():
    server, inputs = picker(), Inputs()
    nodes = node_page(("节点1", 45, "少量"))

    server._pick_server(nodes, inputs)
    server._pick_server(nodes, inputs)
    server._pick_server(queue_dialog(20), inputs)
    for _ in range(4):
        server._pick_server(queue_dialog(20), inputs)

    assert server.node_plan is None


def test_unreadable_measurements_still_pick_by_status():
    server, inputs = picker(), Inputs()
    nodes = node_page(("节点1", 45, "少量"))

    server._pick_server(nodes, inputs)
    server._pick_server(nodes, inputs)
    server._pick_server([row("请选择排队队列", 500, 20, 780, 50)], inputs)
    server._pick_server(nodes, inputs)
    for _ in range(7):
        server._pick_server(nodes, inputs)

    assert server.node_plan["target"].name == "节点1"


def test_idle_node_on_the_first_page_stops_the_scan():
    server, inputs = picker(), Inputs()
    nodes = node_page(("节点1", 45, "少量"), ("节点2", 61, "空闲"))

    server._pick_server(nodes, inputs)                # 一帧读完、选定并点掉

    assert server.node_plan["stage"] == "enter"
    assert server.node_plan["target"].name == "节点2"
    assert inputs.drags == []
    assert server.steps[-1] == "node_select"


def test_bootstrap_measures_the_default_node_without_tapping_the_countdown():
    """倒计时期间点按钮不生效，等它自己进队列，别去点那个带秒数的。"""
    server, inputs = picker(), Inputs()
    nodes = node_page(("节点1", 52, "少量"), ("节点2", 61, "空闲"))
    nodes.append(row("进入游戏(7s)", 480, 620, 800, 660))

    server._pick_server(nodes, inputs)
    assert server.node_plan["stage"] == "bootstrap_queue"
    assert server.node_plan["default"] == "节点1"
    assert server.steps == []                       # 一下都不点，等倒计时自己走

    # 倒计时刚走完、画面还停在节点页，这时候不能急着判定
    clean = node_page(("节点1", 52, "少量"), ("节点2", 61, "空闲"))
    server._pick_server(clean, inputs)
    assert server.node_plan["stage"] == "bootstrap_queue"

    # 队列框里读到 15 分钟，记在默认节点头上，然后关掉
    server._pick_server(queue_dialog(15), inputs)
    assert server.node_plan["waits"] == {"节点1": 15 * 60}
    assert server.steps[-1].startswith("close_queue")
    assert server.node_plan["stage"] == "scan"

    # 回到节点页，这一轮没有倒计时，从容挑空闲节点
    server._pick_server(clean, inputs)              # 收尾确认队列框已经关掉
    server._pick_server(clean, inputs)
    assert server.node_plan["stage"] == "enter"
    assert server.node_plan["target"].name == "节点2"


def test_bootstrap_gives_up_when_the_game_starts_directly(monkeypatch):
    import module.game.adb_cloud as adb_cloud

    clock = [100.0]
    monkeypatch.setattr(adb_cloud.time, "monotonic", lambda: clock[0])
    server, inputs = picker(), Inputs()
    nodes = node_page(("节点1", 18, "空闲"))
    nodes.append(row("进入游戏(7s)", 480, 620, 800, 660))

    server._pick_server(nodes, inputs)
    assert server.node_plan["stage"] == "bootstrap_queue"

    clock[0] += 11
    game_screen = [row("点击任意处开始游戏", 400, 300, 800, 340)]
    server._pick_server(game_screen, inputs)

    assert server.node_plan is None



def test_locate_falls_back_when_the_target_never_shows_up():
    server, inputs = picker(), Inputs()
    server.node_plan = {"stage": "locate", "target": Node("节点9", 10, "少量", (100, 100)), "up": 0, "finds": 0}

    empty = node_page()
    for _ in range(20):
        server._pick_server(empty, inputs)

    assert server.node_plan is None


def test_shortest_queue_mode_reads_the_configuration():
    assert picker().server_mode == "shortest_queue"


def test_default_configuration_stays_on_the_old_flow():
    server = object.__new__(CloudAppStartup)
    server.config = SimpleNamespace()

    assert server.server_mode == "default"


def test_node_rows_accept_the_new_crowded_status():
    """云 App 4.7 起占用状态的文案改成「拥挤」，这一行不能整行丢掉。"""
    rows = node_page(("节点2", 215, "拥挤"), ("节点4", 121, "拥挤"), ("节点1", 198, "拥挤"))

    parsed = _node_rows(rows)
    assert [(node.name, node.latency, node.status) for node in parsed] == [
        ("节点2", 215, "拥挤"), ("节点4", 121, "拥挤"), ("节点1", 198, "拥挤")]


def test_only_idle_counts_as_idle():
    """四种状态只分两档：空闲和非空闲，少量/拥挤/爆满都一样要点开量。"""
    rows = node_page(("节点1", 18, "空闲"), ("节点2", 45, "少量"),
                     ("节点3", 120, "拥挤"), ("节点4", 88, "爆满"))

    assert [(node.name, _node_status_level(node.status)) for node in _node_rows(rows)] == [
        ("节点1", 0), ("节点2", 1), ("节点3", 1), ("节点4", 1)]


def test_crowded_nodes_are_measured_instead_of_skipped():
    server, inputs = picker(), Inputs()
    nodes = node_page(("节点2", 215, "拥挤"), ("节点4", 121, "拥挤"))

    server._pick_server(nodes, inputs)               # 认出节点页，开始扫描
    server._pick_server(nodes, inputs)               # 拥挤，点开量排队
    assert server.node_plan["arming"] == "节点2"

    server._pick_server(queue_dialog(25), inputs)    # 读到 25 分钟，关掉队列框
    server._pick_server(nodes, inputs)               # 框关掉
    server._pick_server(nodes, inputs)               # 点开节点4
    server._pick_server(queue_dialog(3), inputs)     # 读到 3 分钟
    server._pick_server(nodes, inputs)

    for _ in range(7):
        server._pick_server(nodes, inputs)

    assert server.node_plan["target"].name == "节点4"


def test_unknown_short_status_still_counts_as_busy():
    """以后再换文案（比如「爆满」），只要延迟右边是短中文就当成占用。"""
    rows = [row("节点3", 100, 120, 160, 145), row("88ms", 300, 120, 350, 145), row("爆满", 800, 120, 840, 145)]

    assert _node_rows(rows)[0].status == "爆满"


def test_enter_waits_a_beat_then_taps_enter_manually(monkeypatch):
    """倒计时在 bootstrap 阶段消掉了，选完节点必须自己点一次进入游戏。"""
    import module.game.adb_cloud as adb_cloud

    clock = [1000.0]
    monkeypatch.setattr(adb_cloud.time, "monotonic", lambda: clock[0])
    server, inputs = picker(), Inputs()
    server.node_plan = {
        "stage": "enter", "target": Node("节点3", 40, "拥挤", (120, 300)),
        "clicked": False, "clicked_at": 0.0, "entered_at": 0.0, "entry_retries": 0,
        "entered": False, "enter_seq": 0, "close_seq": 0,
    }
    nodes = node_page(("节点3", 40, "拥挤"))
    nodes.append(row("进入游戏", 480, 620, 800, 660))

    server._pick_server(nodes, inputs)            # 点节点
    assert server.steps[-1] == "node_select"
    server._pick_server(nodes, inputs)            # 同一时刻，还不能点进入游戏
    assert server.steps[-1] == "node_select"

    clock[0] += 0.15
    server._pick_server(nodes, inputs)            # 过了 0.1 秒，手动点进入游戏
    assert server.steps[-1].startswith("node_enter")
    assert server.node_plan["stage"] == "launch"

    clock[0] += 3
    server._pick_server([row("正在进入游戏", 500, 300, 760, 340)], inputs)   # 画面离开节点页
    assert server.node_plan is None


def test_enter_taps_again_when_the_first_tap_is_swallowed(monkeypatch):
    import module.game.adb_cloud as adb_cloud

    clock = [1000.0]
    monkeypatch.setattr(adb_cloud.time, "monotonic", lambda: clock[0])
    server, inputs = picker(), Inputs()
    server.node_plan = {
        "stage": "enter", "target": Node("节点3", 40, "拥挤", (120, 300)),
        "clicked": False, "clicked_at": 0.0, "entered_at": 0.0, "entry_retries": 0,
        "entered": False, "enter_seq": 0, "close_seq": 0,
    }
    nodes = node_page(("节点3", 40, "拥挤"))
    nodes.append(row("进入游戏", 480, 620, 800, 660))

    server._pick_server(nodes, inputs)
    clock[0] += 0.15
    server._pick_server(nodes, inputs)
    assert sum(step.startswith("node_enter") for step in server.steps) == 1

    clock[0] += 2.1                              # 还停在节点页，说明点丢了
    server._pick_server(nodes, inputs)
    assert sum(step.startswith("node_enter") for step in server.steps) == 2

    clock[0] += 2.1
    server._pick_server(nodes, inputs)
    assert sum(step.startswith("node_enter") for step in server.steps) == 3

    clock[0] += 2.1
    assert server._pick_server(nodes, inputs) is False
    assert server.node_plan is None


def test_measuring_a_node_taps_enter_before_the_queue_dialog(monkeypatch):
    """点节点只是选中，队列框要点一次「进入游戏」才弹，中间留 0.1 秒。"""
    import module.game.adb_cloud as adb_cloud

    clock = [1000.0]
    monkeypatch.setattr(adb_cloud.time, "monotonic", lambda: clock[0])
    server, inputs = picker(), Inputs()
    nodes = node_page(("节点2", 70, "少量"))
    nodes.append(row("进入游戏", 480, 620, 800, 660))
    server.node_plan = {
        "stage": "scan", "nodes": [], "names": set(), "waits": {}, "done": set(),
        "scrolls": 0, "target": None, "clicked": False, "clicked_at": 0.0, "default": None,
        "arming": None, "read": False, "back_tries": 0, "up": 0, "finds": 0,
        "entered_at": 0.0, "entry_retries": 0, "entered": False, "enter_seq": 0, "close_seq": 0,
    }

    server._pick_server(nodes, inputs)            # 扫到节点2，点开它
    assert server.steps[-1] == "node_measure_节点2"

    server._pick_server(nodes, inputs)            # 同一时刻，不能抢着点
    assert sum(step.startswith("node_enter") for step in server.steps) == 0

    clock[0] += 0.15
    server._pick_server(nodes, inputs)            # 过了 0.1 秒，手动点进入游戏
    assert server.steps[-1].startswith("node_enter")
    assert server.node_plan["entered"] is True

    server._pick_server(queue_dialog(4), inputs)  # 弹框，读到 4 分钟
    assert server.node_plan["waits"] == {"节点2": 4 * 60}
    assert server.steps[-1].startswith("close_queue")


def scan_plan():
    return {
        "stage": "scan", "nodes": [], "names": set(), "waits": {}, "done": set(),
        "scrolls": 0, "target": None, "clicked": False, "clicked_at": 0.0, "default": None,
        "arming": None, "read": False, "back_tries": 0, "up": 0, "finds": 0,
        "entered_at": 0.0, "entry_retries": 0, "entered": False, "enter_seq": 0, "close_seq": 0,
    }


def short_queue_dialog():
    return [
        row("请选择排队队列", 500, 20, 780, 50),
        row("普通队列", 200, 300, 320, 325),
        row("预计等待<30秒", 200, 330, 480, 355),
    ]


def test_a_queue_under_a_minute_goes_straight_in():
    """不到一分钟的普通队列直接进，没必要再挨个量节点。"""
    server, inputs = picker(), Inputs()
    nodes = node_page(("节点2", 70, "少量"))
    nodes.append(row("进入游戏(7s)", 480, 620, 800, 660))

    server._pick_server(nodes, inputs)              # 等倒计时
    assert server.node_plan["stage"] == "bootstrap_queue"

    server._pick_server(short_queue_dialog(), inputs)
    assert server.steps[-1] == "short_queue"
    assert server.node_plan is None


def test_entering_the_game_directly_ends_the_pick(monkeypatch):
    """少量也可能秒进，没弹队列框就直接进游戏，这时候挑节点已经没意义。"""
    import module.game.adb_cloud as adb_cloud

    clock = [1000.0]
    monkeypatch.setattr(adb_cloud.time, "monotonic", lambda: clock[0])
    server, inputs = picker(), Inputs()
    nodes = node_page(("节点2", 70, "少量"))
    nodes.append(row("进入游戏(7s)", 480, 620, 800, 660))

    server._pick_server(nodes, inputs)
    clock[0] += 1
    server._pick_server(nodes, inputs)
    assert server.node_plan["stage"] == "bootstrap_queue"

    clock[0] += 4
    game = [row("点击任意处开始游戏", 400, 300, 800, 340)]
    assert server._pick_server(game, inputs) is False
    assert server.node_plan is None


def test_the_topmost_idle_node_wins():
    """好几个空闲的时候点最上面那个，不按延迟挑。"""
    server, inputs = picker(), Inputs()
    server.node_plan = scan_plan()
    page = node_page(("节点1", 90, "空闲"), ("节点2", 20, "空闲"))

    server._pick_server(page, inputs)
    assert server.node_plan["target"].name == "节点1"


def test_retest_and_network_error_buttons_can_be_tapped_again_and_again():
    """重新测速、好的 会反复出现，点四次以上也不能被限流挡住。"""
    server, inputs = picker(), Inputs()
    server.node_plan = None

    for _ in range(5):
        server._tap_repeat("retest", row("重新测速", 500, 400, 700, 440), inputs)

    assert len(server.steps) == 5
    assert len(set(server.steps)) == 5


def test_the_fast_lane_under_a_minute_does_not_count():
    """快速通道那里永远是 <15秒，那是付费队列，不能当成普通队列也快了。"""
    rows = [
        row("请选择排队队列", 500, 20, 780, 50),
        row("星云币时长快速通道队列", 200, 100, 600, 125),
        row("预计等待<15秒", 200, 130, 400, 155),
        row("普通队列", 200, 300, 320, 325),
        row("预计等待>30分钟", 200, 340, 480, 365),
    ]

    assert _queue_short(rows) is False


def test_a_short_normal_queue_counts_even_with_extra_text_between():
    rows = [
        row("星云币时长快速通道队列", 200, 100, 600, 125),
        row("预计等待<15秒", 200, 130, 400, 155),
        row("普通队列", 200, 300, 320, 325),
        row("此队列优先消耗免费时长进入游戏", 200, 330, 700, 355),
        row("预计等待<50秒", 200, 360, 480, 385),
    ]

    assert _queue_short(rows) is True


def test_no_normal_queue_line_means_not_short():
    rows = [row("星云币时长快速通道队列", 200, 100, 600, 125), row("预计等待<15秒", 200, 130, 400, 155)]

    assert _queue_short(rows) is False


def test_queue_wait_skips_the_hint_line_between_title_and_time():
    """普通队列和「预计等待」之间隔着一行说明，跨度大一点也得读到。"""
    rows = [
        row("请选择排队队列", 500, 20, 780, 50),
        row("普通队列", 200, 300, 320, 325),
        row("此队列优先消耗免费时长进入游戏", 200, 330, 700, 355),
        row("预计等待>30分钟", 200, 420, 480, 445),
    ]

    assert _queue_wait(rows) > 30 * 60
    assert _queue_wait(rows) < 31 * 60
    assert _queue_short(rows) is False


def test_over_thirty_minutes_is_strictly_longer_than_a_range_ending_at_thirty():
    """「>30 分钟」和「20~30 分钟」不能算等长，后者按上限 30 分钟算，前者要排在它后面。"""
    over = [row("普通队列", 200, 300, 320, 325), row("预计等待>30分钟", 200, 330, 480, 355)]
    rng = [row("普通队列", 200, 300, 320, 325), row("预估排队时间20~30分钟", 200, 330, 480, 355)]

    assert _queue_wait(rng) == 30 * 60
    assert _queue_wait(over) > _queue_wait(rng)


def test_a_range_ending_at_thirty_beats_an_open_ended_over_thirty():
    server, inputs = picker(), Inputs()
    server.node_plan = scan_plan()
    server.node_plan["nodes"] = [
        Node("节点1", 30, "拥挤", (120, 300)),
        Node("节点2", 90, "拥挤", (120, 380)),
    ]
    server.node_plan["waits"] = {"节点1": _queue_wait(
        [row("普通队列", 200, 300, 320, 325), row("预计等待>30分钟", 200, 330, 480, 355)]),
        "节点2": _queue_wait(
        [row("普通队列", 200, 300, 320, 325), row("预估排队时间20~30分钟", 200, 330, 480, 355)])}

    server._decide_target(server.node_plan)
    assert server.node_plan["target"].name == "节点2"


def test_all_nodes_over_thirty_minutes_picks_the_lowest_latency():
    """高峰期一片 >30 分钟，时间分不出高低，就按延迟挑。"""
    server, inputs = picker(), Inputs()
    server.node_plan = scan_plan()
    server.node_plan["nodes"] = [
        Node("节点1", 90, "拥挤", (120, 300)),
        Node("节点2", 40, "拥挤", (120, 380)),
        Node("节点3", 70, "拥挤", (120, 460)),
    ]
    server.node_plan["waits"] = {"节点1": 1800, "节点2": 1800, "节点3": 1800}

    server._decide_target(server.node_plan)
    assert server.node_plan["target"].name == "节点2"


def test_swiping_a_page_that_never_changes_stops_early():
    """一屏就五个节点时，划了画面没变，立刻判定到底，不再空翻六次。"""
    server, inputs = picker(), Inputs()
    server.node_plan = scan_plan()
    server.node_plan["done"] = {"节点1", "节点2"}
    page = node_page(("节点1", 90, "拥挤"), ("节点2", 60, "拥挤"))

    server._pick_server(page, inputs)                 # 两个都量过了，开始翻
    assert server.node_plan["scrolls"] == 1
    assert server.node_plan["page_sig"] == ("节点1", "节点2")

    server._pick_server(page, inputs)                 # 翻完还是这一页
    assert server.node_plan["at_end"] is True

    server._pick_server(page, inputs)                 # 不再翻，直接挑目标
    assert server.node_plan["at_end"] is True
    assert server.node_plan["scrolls"] == 1


def test_fast_queue_skips_server_picking():
    """勾了付费时长走快速通道时，不该再去量节点。"""
    server = object.__new__(CloudAppStartup)
    server.config = SimpleNamespace(cloud_game_use_paid_time=True, cloud_game_server_mode="shortest_queue")
    server.paid_time = 113
    server.pass_active = False
    assert server.fast_queue is True


def test_fast_queue_off_when_no_paid_time_left():
    server = object.__new__(CloudAppStartup)
    server.config = SimpleNamespace(cloud_game_use_paid_time=True, cloud_game_server_mode="shortest_queue")
    server.paid_time = 0
    server.pass_active = False
    assert server.fast_queue is False


def test_active_pass_alone_also_counts_as_fast_queue():
    server = object.__new__(CloudAppStartup)
    server.config = SimpleNamespace(cloud_game_use_paid_time=False, cloud_game_server_mode="shortest_queue")
    server.paid_time = None
    server.pass_active = True
    assert server.fast_queue is True


def test_an_omitted_status_is_never_treated_as_idle():
    """OCR 漏状态字时补的「非空闲」含「空闲」两个字，不能拿 in 判定，否则被当成空闲。"""
    assert _node_status_level("空闲") == 0
    assert _node_status_level("非空闲") == 1
    assert _node_status_level("少量") == 1


def test_unreadable_node_list_falls_back_to_the_default_entry():
    """节点页一直读不出延迟时，重试几帧就放弃优选，把画面交回默认流程。"""
    server, inputs = picker(), Inputs()
    nodes = [row("节点选择", 600, 30, 660, 55), row("节点1", 100, 120, 160, 145)]

    assert server._pick_server(nodes, inputs) is True
    assert server._pick_server(nodes, inputs) is True
    assert server._pick_server(nodes, inputs) is False
    assert server.node_plan is None


def test_queue_dialog_during_selection_goes_back_to_the_original_flow():
    """选服途中自己弹到排队框时，清掉计划，让原来的队列处理接手。"""
    server, inputs = picker(), Inputs()
    server.node_plan = scan_plan()

    assert server._pick_server(queue_dialog(5), inputs) is False
    assert server.node_plan is None


def test_enter_stage_without_enter_button_gives_up(monkeypatch):
    import module.game.adb_cloud as adb_cloud

    clock = [1000.0]
    monkeypatch.setattr(adb_cloud.time, "monotonic", lambda: clock[0])
    server, inputs = picker(), Inputs()
    server.node_plan = {
        "stage": "enter", "target": Node("节点3", 40, "拥挤", (120, 300)),
        "clicked": False, "clicked_at": 0.0, "entered_at": 0.0, "entry_retries": 0,
        "entered": False, "enter_seq": 0, "close_seq": 0,
    }
    rows = node_page(("节点3", 40, "拥挤"))       # 没有「进入游戏」按钮

    server._pick_server(rows, inputs)             # 先点目标节点
    clock[0] += 0.15
    assert server._pick_server(rows, inputs) is True
    clock[0] += 13                                # 一直等不到入口
    assert server._pick_server(rows, inputs) is False
    assert server.node_plan is None


def test_undelivered_node_click_does_not_advance_the_scan():
    """点按没送达时，不把这个节点记成已处理，也不开始量排队。"""
    server, inputs = picker(), Inputs()
    server.node_plan = scan_plan()
    server._click = lambda *args: False
    nodes = node_page(("节点2", 70, "少量"))

    assert server._pick_server(nodes, inputs) is True
    assert "节点2" not in server.node_plan["done"]
    assert server.node_plan["arming"] is None


def test_swipe_is_not_sent_after_the_startup_deadline():
    """过了启动截止时间不再翻页，也不占翻页次数。"""
    server, inputs = picker(), Inputs()
    server.deadline = 0.0
    server.node_plan = scan_plan()
    server.node_plan["done"] = {"节点1", "节点2"}
    page = node_page(("节点1", 90, "拥挤"), ("节点2", 60, "拥挤"))

    assert server._pick_server(page, inputs) is True
    assert server.node_plan["scrolls"] == 0
    assert inputs.drags == []


def test_the_default_node_is_not_measured_twice():
    """默认节点量到等待时间后记进 done，扫描阶段不再量一次。"""
    server, inputs = picker(), Inputs()
    nodes = node_page(("节点1", 52, "少量"), ("节点2", 61, "少量"))
    nodes.append(row("进入游戏(7s)", 480, 620, 800, 660))

    server._pick_server(nodes, inputs)            # 等倒计时
    server._pick_server(queue_dialog(15), inputs)
    assert server.node_plan["waits"] == {"节点1": 15 * 60}
    assert server.node_plan["done"] == {"节点1"}


def test_the_countdown_keeps_waiting_instead_of_starting_the_scan(monkeypatch):
    """倒计时没走完就继续等它自己进队列，别在半路开始选服。"""
    import module.game.adb_cloud as adb_cloud

    clock = [1000.0]
    monkeypatch.setattr(adb_cloud.time, "monotonic", lambda: clock[0])
    server, inputs = picker(), Inputs()
    nodes = node_page(("节点1", 52, "少量"), ("节点2", 61, "少量"))
    nodes.append(row("进入游戏(7s)", 480, 620, 800, 660))

    server._pick_server(nodes, inputs)
    assert server.node_plan["stage"] == "bootstrap_queue"

    clock[0] += 5                                  # 过了缓冲三秒，但倒计时还在走
    assert server._pick_server(nodes, inputs) is True
    assert server.node_plan["stage"] == "bootstrap_queue"


def test_a_seen_node_is_refreshed_when_the_next_ocr_shows_it_idle():
    """首帧漏读状态先按非空闲记，之后同一节点刷成空闲时得能翻过来，不能被旧缓存拖住。"""
    server, inputs = picker(), Inputs()
    page1 = node_page(("节点1", 45, "少量"))
    page1 += [row("节点2", 100, 200, 160, 225), row("90ms", 300, 200, 350, 225)]
    page2 = node_page(("节点1", 45, "少量"), ("节点2", 90, "空闲"))

    server._pick_server(page1, inputs)               # 开始扫，点开节点1
    server._pick_server(queue_dialog(15), inputs)    # 节点1 量到 15 分钟
    server._pick_server(page2, inputs)               # 框关掉
    server._pick_server(page2, inputs)               # 回列表，节点2 现在明写空闲

    by_name = {node.name: node for node in server.node_plan["nodes"]}
    assert by_name["节点2"].status == "空闲"
    assert server.node_plan["target"].name == "节点2"


def test_swipe_failures_have_their_own_limit():
    """翻页一直没送达不能再原地重试四次，到上限就用已量到的结果选。"""
    server, inputs = picker(), Inputs()
    server.node_plan = scan_plan()
    server.node_plan["nodes"] = [Node("节点1", 45, "少量", (120, 120))]
    server.node_plan["names"] = {"节点1"}
    server.node_plan["done"] = {"节点1"}
    server.node_plan["waits"] = {"节点1": 10 * 60}

    class NoSwipe(Inputs):
        def mouse_drag(self, *args, **kwargs):
            return False

    inputs = NoSwipe()
    nodes = node_page(("节点1", 45, "少量"))
    for _ in range(3):
        assert server._pick_server(nodes, inputs) is True
    assert server.node_plan["target"].name == "节点1"
    assert server.node_plan["scrolls"] == 0


def test_enter_taps_that_never_deliver_stop_measuring_that_node(monkeypatch):
    """进入游戏按钮一直点不出去（设备失焦之类），别死在这一个节点上，跳过它。"""
    import module.game.adb_cloud as adb_cloud

    clock = [1000.0]
    monkeypatch.setattr(adb_cloud.time, "monotonic", lambda: clock[0])
    server, inputs = picker(), Inputs()
    server.node_plan = scan_plan()
    nodes = node_page(("节点2", 70, "少量")) + [row("进入游戏", 480, 620, 800, 660)]

    server._pick_server(nodes, inputs)               # 点开节点2
    assert server.node_plan["arming"] == "节点2"

    def click(action, item, inputs):
        server.steps.append(action)
        return not action.startswith("node_enter")

    server._click = click
    clock[0] += 0.2
    for _ in range(3):
        server._pick_server(nodes, inputs)
    assert server.node_plan["arming"] is None
    assert sum(step.startswith("node_enter") for step in server.steps) == 3


def test_enter_stage_gives_up_when_the_tap_never_delivers(monkeypatch):
    """选完节点后进入游戏一直点不出去，三次就交回默认流程，不拖到启动总超时。"""
    import module.game.adb_cloud as adb_cloud

    clock = [1000.0]
    monkeypatch.setattr(adb_cloud.time, "monotonic", lambda: clock[0])
    server, inputs = picker(), Inputs()
    server.node_plan = {
        "stage": "enter", "target": Node("节点3", 40, "拥挤", (120, 300)),
        "clicked": True, "clicked_at": 1000.0, "entered_at": 0.0, "entry_retries": 0,
        "entered": False, "enter_seq": 0, "close_seq": 0, "enter_fail": 0,
    }
    rows = node_page(("节点3", 40, "拥挤")) + [row("进入游戏", 480, 620, 800, 660)]

    server._click = lambda *args: False
    clock[0] += 0.2
    assert server._pick_server(rows, inputs) is True
    assert server._pick_server(rows, inputs) is True
    assert server._pick_server(rows, inputs) is False
    assert server.node_plan is None


def test_locate_click_must_be_delivered_before_entering(monkeypatch):
    """跨页回找时点选没送达，不能直接标记成已选中。"""
    import module.game.adb_cloud as adb_cloud

    clock = [1000.0]
    monkeypatch.setattr(adb_cloud.time, "monotonic", lambda: clock[0])
    server, inputs = picker(), Inputs()
    server.node_plan = {
        "stage": "locate", "target": Node("节点2", 40, "少量", (120, 300)),
        "up": 0, "finds": 0, "clicked": False, "clicked_at": 0.0,
    }
    page = node_page(("节点2", 40, "少量"))
    server._click = lambda *args: False

    assert server._pick_server(page, inputs) is True
    assert server.node_plan["stage"] == "locate"
    assert server.node_plan["clicked"] is False


def test_bootstrap_does_not_credit_the_wait_to_the_row_below():
    """首行名称读到了、延迟漏了时，不能把下一行当默认节点，排队时间也不能记到它头上。"""
    server, inputs = picker(), Inputs()
    rows = [
        row("节点选择", 600, 30, 660, 55),
        row("节点1", 100, 120, 160, 145),             # 名称在，延迟没读出来
        row("节点2", 100, 200, 160, 225),
        row("61ms", 300, 200, 350, 225),
        row("少量", 800, 200, 840, 225),
        row("进入游戏(7s)", 480, 620, 800, 660),
    ]

    server._pick_server(rows, inputs)
    assert server.node_plan["default"] == "节点1"
    assert server.node_plan["stage"] == "bootstrap_queue"

    server._pick_server(queue_dialog(15), inputs)
    assert server.node_plan["waits"] == {}
    assert "节点2" not in server.node_plan["done"]


def test_bootstrap_skips_measuring_when_the_top_node_is_unconfirmed():
    """没有倒计时又确认不了最上面那个节点，就不去点进入游戏，直接开始扫节点。"""
    server, inputs = picker(), Inputs()
    rows = [
        row("节点选择", 600, 30, 660, 55),
        row("节点1", 100, 120, 160, 145),
        row("节点2", 100, 200, 160, 225),
        row("61ms", 300, 200, 350, 225),
        row("少量", 800, 200, 840, 225),
        row("进入游戏", 480, 620, 800, 660),
    ]

    server._pick_server(rows, inputs)
    assert server.node_plan["stage"] in ("scan", "enter")
    assert not any(step.startswith("node_enter") for step in server.steps)


def test_a_pending_queue_dialog_close_is_retried_instead_of_dropping_the_plan():
    """读完等待时间、叉还没点到的下一帧，先接着关框，不能当成「途中弹框」把计划丢掉。"""
    server, inputs = picker(), Inputs()
    server.node_plan = scan_plan()
    nodes = node_page(("节点1", 45, "少量"))

    def click(action, item, inputs):
        server.steps.append(action)
        return not action.startswith("close_queue")

    server._click = click
    server._pick_server(nodes, inputs)               # 点开节点1
    server._pick_server(queue_dialog(20), inputs)    # 读到 20 分钟，叉没点到
    assert server.node_plan["waits"] == {"节点1": 20 * 60}
    assert server.node_plan["closing"] is True

    assert server._pick_server(queue_dialog(20), inputs) is True
    assert server.node_plan is not None
    assert sum(step.startswith("close_queue") for step in server.steps) == 2

    assert server._pick_server(queue_dialog(20), inputs) is True
    assert server.node_plan is not None
    assert server._pick_server(queue_dialog(20), inputs) is False   # 关三次还没关掉才作罢
    assert server.node_plan is None


def test_scan_hands_a_foreign_screen_back_to_the_normal_flow():
    """扫描途中画面变成网络失败弹窗时不能按节点页盲滑；空帧则先等下一帧。"""
    server, inputs = picker(), Inputs()
    server.node_plan = scan_plan()

    popup = [row("网络连接失败", 500, 300, 700, 340), row("重试", 600, 400, 680, 440)]
    assert server._pick_server(popup, inputs) is False
    assert server.node_plan is not None
    assert inputs.drags == []

    assert server._pick_server([], inputs) is True
    assert inputs.drags == []


def test_regular_read_interval_stays_at_two_seconds():
    """普通大厅识别还是两秒一帧，别把等待免费时长数值的窗口改窄了。"""
    import module.game.adb_cloud as adb_cloud

    assert adb_cloud._CLOUD_READ_INTERVAL == 2
    assert adb_cloud._NODE_PICK_INTERVAL == 0.2


def test_under_fifteen_seconds_logs_the_lower_bound_not_an_upper_bound():
    """「<15 秒」内部按 14.5 排，日志里得写 <15，不能显示成 >14。"""
    wait = _queue_wait(short_queue_dialog())
    assert wait == 29.5
    assert _format_wait(wait) == "<30"
    over = _queue_wait([row("普通队列", 200, 300, 320, 325), row("预计等待>30分钟", 200, 330, 480, 355)])
    assert _format_wait(over) == ">1800"


def test_an_empty_ocr_frame_does_not_forget_a_pending_dialog_close():
    """读完等待时间、叉还没点到，中间插一帧空 OCR，下一帧队列框还在时还得接着关。"""
    server, inputs = picker(), Inputs()
    server.node_plan = scan_plan()
    nodes = node_page(("节点1", 45, "少量"))

    def click(action, item, inputs):
        server.steps.append(action)
        return not action.startswith("close_queue")

    server._click = click
    server._pick_server(nodes, inputs)               # 点开节点1
    server._pick_server(queue_dialog(20), inputs)    # 读到 20 分钟，叉没点到
    assert server.node_plan["closing"] is True
    assert server._pick_server([], inputs) is True   # 空 OCR 帧
    assert server.node_plan is not None
    assert server.node_plan["closing"] is True

    assert server._pick_server(queue_dialog(20), inputs) is True
    assert server.node_plan is not None
    assert sum(step.startswith("close_queue") for step in server.steps) == 2


def test_node_measure_clicks_that_never_deliver_stop_the_scan():
    """点节点一直没送达时也要有上限，别原地重试到启动总超时。"""
    server, inputs = picker(), Inputs()
    server._click = lambda *args: False
    nodes = node_page(("节点1", 45, "少量"))

    assert server._pick_server(nodes, inputs) is True
    assert server._pick_server(nodes, inputs) is True
    assert server._pick_server(nodes, inputs) is False
    assert server.node_plan is None


def test_locate_does_not_click_the_enter_button_on_a_partial_frame(monkeypatch):
    """回找目标时只认出「进入游戏」的残缺帧不能点，否则进的是刚量过的那个节点。"""
    import module.game.adb_cloud as adb_cloud

    server = CloudAppStartup(SimpleNamespace(cloud_game_server_mode="shortest_queue"), 60, float("inf"))
    server.node_plan = {
        "stage": "locate", "target": Node("节点1", 30, "少量", (120, 300)),
        "up": 0, "finds": 0, "clicked": False, "clicked_at": 0.0,
    }
    frame = [row("进入游戏", 480, 620, 800, 660)]
    monkeypatch.setattr(adb_cloud, "_read_text", lambda image: frame)
    clicked = []
    server._click = lambda action, item, inputs: clicked.append(action) or True

    assert server.handle(object(), Inputs()) is True
    assert clicked == []
    assert server.node_plan is not None
    assert server.node_plan["stage"] == "locate"


def _real_click_server(monkeypatch):
    """带真实 _click 的选服对象，模拟时钟 + 鼠标点击会报告派发了但没送达。"""
    import module.game.adb_cloud as adb_cloud
    from module.automation import input_base

    clock = [1000.0]
    monkeypatch.setattr(adb_cloud.time, "monotonic", lambda: clock[0])
    server = CloudAppStartup(SimpleNamespace(cloud_game_server_mode="shortest_queue"), 60, float("inf"))
    clicked = []

    class StubInputs:
        def mouse_click(self, *point):
            clicked.append(point)
            input_base.record_input_dispatch(clock[0])
            return False

        def mouse_drag(self, *args, **kwargs):
            return True

    return server, StubInputs(), clock, clicked


def test_click_cooldown_frames_do_not_burn_the_select_budget(monkeypatch):
    """点目标节点派发了但没送达，5 秒冷却内的帧不算失败，别把定位计划提前清掉。"""
    server, inputs, clock, clicked = _real_click_server(monkeypatch)
    server.node_plan = {
        "stage": "locate", "target": Node("节点1", 30, "少量", (130, 232)),
        "up": 0, "finds": 0, "clicked": False, "clicked_at": 0.0,
    }
    page = node_page(("节点1", 30, "少量"))

    assert server._pick_server(page, inputs) is True      # 真去点了，没送达
    assert server.node_plan["select_fail"] == 1
    assert server._pick_server(page, inputs) is True      # 冷却中，不再派发
    assert server._pick_server(page, inputs) is True
    assert server.node_plan is not None
    assert server.node_plan["select_fail"] == 1
    assert len(clicked) == 1

    clock[0] += 6                                         # 冷却结束，再点一次仍没送达
    assert server._pick_server(page, inputs) is True
    assert server.node_plan["select_fail"] == 2
    assert len(clicked) == 2

    clock[0] += 6
    assert server._pick_server(page, inputs) is False     # 第三次真派发没送达才放弃
    assert server.node_plan is None


def test_click_cooldown_frames_do_not_burn_the_measure_budget(monkeypatch):
    """量测点节点时冷却帧同样不算失败：不能因为冷却把节点失败预算耗光。"""
    server, inputs, clock, clicked = _real_click_server(monkeypatch)
    server.node_plan = scan_plan()
    page = node_page(("节点1", 45, "少量"))

    assert server._pick_server(page, inputs) is True
    assert server.node_plan["node_fail"] == 1
    for _ in range(4):                                    # 冷却期内的帧
        assert server._pick_server(page, inputs) is True
    assert server.node_plan is not None
    assert server.node_plan["node_fail"] == 1
    assert len(clicked) == 1


def test_same_screen_first_click_failure_is_counted_and_gives_up_cleanly(monkeypatch):
    """目标就在当前屏、首次点按没送达，也要记 select_fail，三次后交回默认选服，不能让 _click 抛错。"""
    server, inputs, clock, clicked = _real_click_server(monkeypatch)
    server.node_plan = scan_plan()
    server.node_plan["nodes"] = [Node("节点1", 45, "空闲", (130, 232))]
    server.node_plan["names"] = {"节点1"}
    server.node_plan["done"] = {"节点1"}
    page = node_page(("节点1", 45, "空闲"))

    frame = server._pick_server(page, inputs)        # 同屏直点，没送达
    assert frame is True
    assert server.node_plan["select_fail"] == 1
    assert server.node_plan["stage"] == "locate"

    for _ in range(4):                               # 5 秒冷却内的帧不耗预算
        clock[0] += 1
        assert server._pick_server(page, inputs) is True
        assert server.node_plan["select_fail"] == 1
    clock[0] += 2
    assert server._pick_server(page, inputs) is True  # 第二次真派发没送达
    assert server.node_plan["select_fail"] == 2
    clock[0] += 6
    assert server._pick_server(page, inputs) is False  # 第三次没送达 → 干净退出，不是抛异常
    assert server.node_plan is None
    assert len(clicked) == 3


def test_abandoned_pick_stays_abandoned_on_the_same_node_page():
    """放弃本轮优选后，同一张节点页的下一帧不能再重开选服，要把画面让给默认流程。"""
    server, inputs = picker(), Inputs()
    nodes = node_page(("节点1", 45, "少量"))
    server._click = lambda *args: False

    assert server._pick_server(nodes, inputs) is True   # 建计划并第一次派发，没送达
    assert server._pick_server(nodes, inputs) is True   # 第二次没送达
    assert server._pick_server(nodes, inputs) is False  # 第三次放弃
    assert server.node_plan is None
    assert server.node_pick_off is True

    # 同一张节点页的下一帧：不再重建计划，交回默认流程。
    assert server._pick_server(nodes, inputs) is False
    assert server.node_plan is None

    # 空 OCR 帧也不能解锁。
    assert server._pick_server([], inputs) is False
    assert server.node_pick_off is True

    # 真的离开节点页之后才解锁。
    assert server._pick_server([row("进入游戏", 480, 620, 800, 660)], inputs) is False
    assert server.node_pick_off is False


def test_a_pick_abandoned_for_unreadable_nodes_does_not_restart(monkeypatch):
    """连续读不到节点延迟放弃后，同一张节点页下一帧不重新开始，交回默认流程。"""
    server, inputs = picker(), Inputs()
    rows = [row("节点选择", 600, 30, 660, 55), row("节点1", 100, 120, 160, 145)]

    assert server._pick_server(rows, inputs) is True
    assert server._pick_server(rows, inputs) is True
    assert server._pick_server(rows, inputs) is False
    assert server.node_pick_off is True

    assert server._pick_server(rows, inputs) is False
    assert server.node_plan is None
    assert server.node_pick_off is True
