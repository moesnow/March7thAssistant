package org.march7th.deviceservice.core;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import org.json.JSONObject;
import org.junit.Test;
import org.march7th.deviceservice.protocol.FrameSequencer;
import org.march7th.deviceservice.protocol.Protocol;
import org.march7th.deviceservice.protocol.StackEntry;

import java.util.ArrayList;
import java.util.List;

public class WatchdogTest {
    private static final String PACKAGE = "example.game";
    private static final String MAIN = PACKAGE + ".Main";
    private static final String SDK = PACKAGE + "/.Login";
    private static final int TARGET = 42;

    @Test
    public void gameExitKeepsTheProcessIdentityAndTasksFromBeforeAndAtDetection() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(TARGET, PACKAGE + "/.Main");
        platform.publishFrame();
        Watchdog dog = new Watchdog(config(), platform, platform);
        dog.poll();
        long lastSeen = platform.wallTimeMs();
        platform.now += 500;
        platform.runningPid = -1;
        platform.task = null;
        dog.poll();

        JSONObject observation = platform.details("game_exited").getJSONObject("observation");
        assertEquals(123, observation.getInt("pid"));
        assertEquals(PACKAGE, observation.getString("package"));
        assertEquals(lastSeen, observation.getLong("last_seen_time_ms"));
        assertEquals("99", observation.getJSONObject("process_before").getString("start_ticks"));
        assertEquals(TARGET, observation.getJSONObject("task_before").getInt("display_id"));
        assertTrue(observation.isNull("task_at_detection"));
        assertEquals(500, observation.getJSONObject("frame").getInt("age_ms"));
        assertEquals(-1, dog.describe().getInt("pid"));
        assertTrue(platform.events.contains("task_display_changed"));
    }

    @Test
    public void failedFrameDiagnosticsCannotHideTheOriginalGameExit() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(TARGET, PACKAGE + "/.Main");
        Watchdog dog = new Watchdog(config(), platform, platform);
        dog.poll();
        platform.runningPid = -1;
        platform.task = null;
        platform.frameUnavailable = true;
        dog.poll();
        JSONObject observation = platform.details("game_exited").getJSONObject("observation");
        assertEquals(123, observation.getInt("pid"));
        assertTrue(observation.has("observation_error"));
        assertEquals(-1, dog.describe().getInt("pid"));
    }

    @Test
    public void accountSwitchInputCanExplicitlyPassActiveSdkWindow() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(TARGET, SDK);
        Watchdog dog = new Watchdog(config(), platform, platform);
        dog.poll();
        assertEquals(Protocol.E_SDK_WINDOW_ACTIVE,
                assertThrows(CommandException.class, () -> dog.checkInput(TARGET, true)).code);
        dog.checkInput(TARGET, true, true);
        dog.stop();
    }

    @Test
    public void sdkExitCancelRequiresTheSameLiveSdkTaskAndKeepsOrdinaryInputBlocked() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(TARGET, SDK);
        Watchdog dog = new Watchdog(config(), platform, platform);
        dog.poll();
        long since = dog.describe().getLong("sdk_window_since_ms");
        assertEquals(null, dog.sdkExitRecoveryProblem(TARGET, 17, SDK, since));
        assertEquals(Protocol.E_SDK_WINDOW_ACTIVE,
                assertThrows(CommandException.class, () -> dog.checkInput(TARGET, true)).code);
        assertEquals("sdk_changed", dog.sdkExitRecoveryProblem(TARGET, 17, SDK, since + 1));
        platform.setTask(0, SDK);
        assertEquals("task_changed", dog.sdkExitRecoveryProblem(TARGET, 17, SDK, since));
        platform.setTask(TARGET, PACKAGE + "/" + MAIN);
        assertEquals("task_changed", dog.sdkExitRecoveryProblem(TARGET, 17, SDK, since));
        platform.setTask(TARGET, SDK);
        platform.awake = false;
        assertEquals("device_unavailable", dog.sdkExitRecoveryProblem(TARGET, 17, SDK, since));
        dog.stop();
        assertEquals("stopped", dog.sdkExitRecoveryProblem(TARGET, 17, SDK, since));
    }

    @Test
    public void multipleMainActivitiesAllowCloudLobbyAndStreamButKeepLoginBlocked() throws Exception {
        Watchdog.Config config = Watchdog.Config.fromJson(new JSONObject()
                .put("package", PACKAGE).put("main_activity", ".Main").put("display_id", TARGET)
                .put("main_activities", new org.json.JSONArray().put(".Main").put(".Stream")));
        Fixture platform = new Fixture();
        Watchdog dog = new Watchdog(config, platform, platform);
        for (String activity : new String[]{".Main", ".Stream", ".Main"}) {
            platform.setTask(TARGET, PACKAGE + "/" + activity);
            dog.poll();
            dog.checkInput(TARGET, true);
            assertTrue(dog.describe().isNull("sdk_window"));
            assertEquals(null, dog.focusRecoveryProblem(TARGET, 17));
        }
        platform.setTask(TARGET, SDK);
        dog.poll();
        assertEquals(Protocol.E_SDK_WINDOW_ACTIVE,
                assertThrows(CommandException.class, () -> dog.checkInput(TARGET, true)).code);
        platform.now += config.manualTimeoutMs + 1;
        dog.poll();
        assertTrue(platform.events.contains("manual_action_required"));
    }

    @Test
    public void rejectsInvalidAdditionalMainActivities() throws Exception {
        for (Object value : new Object[]{".Main", new org.json.JSONArray().put(7),
                new org.json.JSONArray().put("other.package/.Main")}) {
            JSONObject request = new JSONObject().put("package", PACKAGE).put("main_activity", MAIN)
                    .put("main_activities", value);
            assertThrows(CommandException.class, () -> Watchdog.Config.fromJson(request));
        }
        assertThrows(CommandException.class, () -> Watchdog.Config.fromJson(new JSONObject()
                .put("package", PACKAGE).put("main_activities", new org.json.JSONArray().put(".Stream"))));
    }

    @Test
    public void launchGuardReadsLiveTaskEvenWhenTheLastPollSawNone() throws Exception {
        Fixture platform = new Fixture();
        Watchdog.Config config = config();
        config.displayId = TARGET;
        Watchdog dog = new Watchdog(config, platform, platform);
        dog.poll();
        assertEquals(platform.now, dog.describe().getLong("task_checked_ms"));

        platform.setTask(0, PACKAGE + "/.Main");
        assertTrue(dog.hasGameTask(PACKAGE + "/.Main", TARGET));
        assertTrue(dog.describe().isNull("task"));
        assertThrows(CommandException.class, () -> dog.hasGameTask(PACKAGE + "/.Main", 0));

        platform.task = null;
        assertFalse(dog.hasGameTask(PACKAGE + "/.Main", TARGET));
    }

    @Test
    public void moveRequestsFocusBeforeWaitingForTheFrame() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(0, PACKAGE + "/.Main");
        platform.publishFrame(); // 回迁前的帧
        platform.produceOnFocus = true;
        Watchdog dog = new Watchdog(config(), platform, platform);
        dog.poll();
        dog.poll();

        assertEquals(1, platform.focusCalls);
        assertTrue(platform.events.indexOf("task_display_changed") < platform.events.indexOf("focus_requested"));
        assertTrue(platform.events.indexOf("focus_requested") < platform.events.indexOf("move_back_succeeded"));
        assertEquals(2, platform.details("move_back_succeeded").getLong("first_frame_seq"));
        assertEquals("timestamp", platform.details("move_back_succeeded").getString("frame_boundary"));
    }

    @Test
    public void newClientsReceiveMoveAndStallTriggersWithoutADuplicateLegacyInjection() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(0, PACKAGE + "/.Main");
        platform.publishFrame();
        Watchdog.Config config = config();
        config.focusRecovery = true;
        Watchdog dog = new Watchdog(config, platform, platform);
        dog.poll();
        dog.poll();
        assertEquals(0, platform.focusCalls);
        assertEquals("move_back", platform.details("focus_recovery_needed").getString("reason"));
        assertTrue(dog.needsMoveFocus(TARGET, 17));
        assertEquals(1, dog.focusMoveGeneration());
        platform.now += config.stallMs + 1;
        dog.poll();
        assertEquals(0, platform.focusCalls);
        assertEquals(2, platform.events.stream().filter("focus_recovery_needed"::equals).count());
        platform.publishFrame();
        dog.poll();
        assertFalse(dog.needsMoveFocus(TARGET, 17));
        assertTrue(platform.events.contains("move_back_succeeded"));
    }

    @Test
    public void taskArrivalWithoutFramesTimesOutAndLaterReportsRecovery() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(0, PACKAGE + "/.Main");
        Watchdog.Config config = config();
        config.stallMs = 0;
        Watchdog dog = new Watchdog(config, platform, platform);
        dog.poll();
        dog.poll();
        platform.now += config.moveTimeoutMs + 1;
        dog.poll();
        dog.poll();

        assertEquals(1, platform.events.stream().filter("move_back_frame_timeout"::equals).count());
        assertFalse(platform.events.contains("move_back_failed"));
        assertFalse(platform.events.contains("move_back_succeeded"));
        platform.publishFrame();
        dog.poll();
        assertTrue(platform.details("move_back_succeeded").getBoolean("late_frame"));
        assertEquals(1, platform.details("move_back_succeeded").getInt("attempt"));
    }

    @Test
    public void moveRejectedByPlatformIsNotAFrameTimeout() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(0, PACKAGE + "/.Main");
        platform.rejectMove = true;
        Watchdog.Config config = config();
        config.maxMoveAttempts = 1;
        Watchdog dog = new Watchdog(config, platform, platform);
        dog.poll();
        dog.poll();
        assertTrue(platform.details("move_back_failed").getBoolean("final"));
        assertFalse(platform.events.contains("move_back_frame_timeout"));
        assertEquals(0, platform.focusCalls);
    }

    @Test
    public void moveKeepsTheOnlyFramePublishedWhileReadingTheSequence() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(0, PACKAGE + "/.Main");
        platform.publishWhileReadingSequence = true;
        Watchdog.Config config = config();
        config.autoFocus = false;
        Watchdog dog = new Watchdog(config, platform, platform);
        dog.poll();
        dog.poll();

        assertEquals(1, platform.details("move_back_succeeded").getLong("first_frame_seq"));
    }

    @Test
    public void focusWaitsWhenPowerStateChangesDuringTheMove() throws Exception {
        for (boolean locked : new boolean[] {true, false}) {
            Fixture platform = new Fixture();
            platform.setTask(0, PACKAGE + "/.Main");
            platform.lockOnMove = locked;
            platform.sleepOnMove = !locked;
            platform.produceOnFocus = true;
            Watchdog dog = new Watchdog(config(), platform, platform);
            dog.poll();
            dog.poll();

            assertEquals(0, platform.focusCalls);
            assertFalse(platform.events.contains("focus_requested"));
            assertFalse(platform.events.contains("move_back_succeeded"));

            platform.locked = false;
            platform.awake = true;
            dog.poll();
            assertEquals(1, platform.focusCalls);
            assertTrue(platform.events.contains("move_back_succeeded"));
        }
    }

    @Test
    public void waitsForMainActivityBeforeAllowingInputFocusOrMove() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(TARGET, SDK);
        platform.produceOnFocus = true;
        Watchdog.Config config = config();
        config.mainActivity = null;
        config.stallMs = 1000;
        Watchdog dog = new Watchdog(config, platform, platform);
        assertEquals(Protocol.E_MAIN_ACTIVITY_UNKNOWN,
                assertThrows(CommandException.class, () -> dog.checkInput(TARGET, true)).code);

        dog.poll();
        dog.poll();
        platform.now += config.manualTimeoutMs + 1;
        dog.poll();
        assertEquals(0, platform.focusCalls);
        assertFalse(platform.events.contains("manual_action_required"));
        assertEquals(Protocol.E_MAIN_ACTIVITY_UNKNOWN,
                assertThrows(CommandException.class, () -> dog.checkInput(TARGET, true)).code);

        platform.setTask(0, PACKAGE + "/.Main");
        dog.learnMainActivity("another.app/.Main");
        dog.poll();
        assertEquals(0, platform.moveCalls);

        dog.learnMainActivity(PACKAGE + "/.Main");
        platform.setTask(TARGET, SDK);
        dog.poll();
        assertEquals(Protocol.E_SDK_WINDOW_ACTIVE,
                assertThrows(CommandException.class, () -> dog.checkInput(TARGET, true)).code);
        assertEquals(0, platform.focusCalls);

        platform.setTask(0, PACKAGE + "/.Main");
        dog.poll();
        assertEquals(1, platform.moveCalls);
        assertEquals(1, platform.focusCalls);
        dog.checkInput(TARGET, true);
    }

    @Test
    public void launchDoesNotReplaceConfiguredMainActivity() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(TARGET, SDK);
        Watchdog dog = new Watchdog(config(), platform, platform);
        dog.learnMainActivity(SDK);
        dog.poll();

        assertEquals(MAIN, dog.describe().getString("main_activity"));
        assertEquals(Protocol.E_SDK_WINDOW_ACTIVE,
                assertThrows(CommandException.class, () -> dog.checkInput(TARGET, true)).code);
    }

    @Test
    public void sdkOnTargetBlocksInputAndAutomaticFocusUntilItCloses() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(TARGET, SDK);
        platform.publishFrame();
        platform.produceOnFocus = true;
        Watchdog.Config config = config();
        config.stallMs = 1000;
        config.manualTimeoutMs = 1200;
        Watchdog dog = new Watchdog(config, platform, platform);
        dog.poll();
        platform.now += config.manualTimeoutMs + 1;
        dog.poll();
        dog.poll();

        assertTrue(platform.events.contains("manual_action_required"));
        assertEquals(0, platform.focusCalls);
        CommandException error = assertThrows(CommandException.class, () -> dog.checkInput(TARGET, true));
        assertEquals(Protocol.E_SDK_WINDOW_ACTIVE, error.code);

        platform.setTask(TARGET, PACKAGE + "/.Main");
        dog.poll();
        dog.checkInput(TARGET, true);
        platform.now += config.stallMs + 1;
        dog.poll();
        assertTrue(platform.events.contains("sdk_window_gone"));
        assertEquals(1, platform.focusCalls);
        dog.poll();
        assertTrue(platform.events.contains("frames_resumed"));
    }

    @Test
    public void focusRecoveryUsesLiveTaskAndPowerStateForBothDeviceTypes() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(TARGET, PACKAGE + "/.Main");
        Watchdog.Config config = config();
        config.autoFocus = false;
        Watchdog dog = new Watchdog(config, platform, platform);
        dog.poll();
        assertEquals(null, dog.focusRecoveryProblem(TARGET, 17));
        platform.setTask(0, PACKAGE + "/.Main");
        assertEquals("task_changed", dog.focusRecoveryProblem(TARGET, 17));
        platform.setTask(TARGET, SDK);
        assertEquals("sdk_window", dog.focusRecoveryProblem(TARGET, 17));
        platform.setTask(TARGET, PACKAGE + "/.Main");
        platform.locked = true;
        assertEquals("device_unavailable", dog.focusRecoveryProblem(TARGET, 17));
        platform.locked = false;
        platform.awake = false;
        assertEquals("device_unavailable", dog.focusRecoveryProblem(TARGET, 17));
        platform.awake = true;
        config.autoFocus = true;
        assertEquals(null, dog.focusRecoveryProblem(TARGET, 17));
        config.autoFocus = false;
        dog.stop();
        assertEquals("stopped", dog.focusRecoveryProblem(TARGET, 17));
        assertEquals(0, platform.focusCalls);
    }

    @Test
    public void notifiesHostWithoutBlockingWheneverDeviceIsAsleep() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(TARGET, PACKAGE + "/.Main");
        platform.awake = false;
        Watchdog dog = new Watchdog(config(), platform, platform);
        // 首次 primed 时已处于息屏状态也会通知
        dog.poll();
        assertEquals(1, platform.asleepNotifications);
        // 持续息屏时再次通知，由 SideEffects 异步处理并受冷却约束
        dog.poll();
        assertEquals(2, platform.asleepNotifications);
        // 亮屏后不再触发
        platform.awake = true;
        dog.poll();
        assertEquals(2, platform.asleepNotifications);
        // 再次息屏时立刻通知并上报 device_state
        platform.awake = false;
        dog.poll();
        assertEquals(3, platform.asleepNotifications);
        assertTrue(platform.events.contains("device_state"));
    }

    @Test
    public void selectsTargetUidAndForegroundOrWindowOwnerAmongDuplicateProcessNames() throws Exception {
        Fixture platform = new Fixture();
        platform.targetUid = 10321;
        platform.setTask(TARGET, PACKAGE + "/.Main", 0);
        // 还原 NQRV-50HP：同时存在同包后台进程 21553(400)、前台进程 25178(100) 与另一用户分身 30001(100)。
        platform.candidates = List.of(
                new SystemApis.ProcessCandidate(30001, 99910321, PACKAGE, 100, "activity_manager"),
                new SystemApis.ProcessCandidate(21553, 10321, PACKAGE, 400, "activity_manager"),
                new SystemApis.ProcessCandidate(25178, 10321, PACKAGE, 100, "activity_manager"));
        platform.windowOwner = new SystemApis.ProcessCandidate(25178, 10321, PACKAGE, 100, "window_session");
        Watchdog dog = new Watchdog(config(), platform, platform);
        dog.poll();
        assertEquals(25178, dog.describe().getInt("pid"));
    }

    @Test
    public void rebindsWithoutFatalExitWhenTrackedBackgroundSiblingExitsWhilePreexistingForegroundOwnsWindow() throws Exception {
        Fixture platform = new Fixture();
        platform.targetUid = 10321;
        // 模拟启动初期先只看到后台缓存 PID 21553（无目标屏任务），之后前台 25178 已在目标屏运行很久，21553 被 OOM 回收。
        platform.candidates = List.of(new SystemApis.ProcessCandidate(21553, 10321, PACKAGE, 400, "activity_manager"));
        platform.alivePids.add(21553);
        platform.startTimeByPid.put(21553, 100_000L);
        Watchdog dog = new Watchdog(config(), platform, platform);
        dog.poll();
        assertEquals(21553, dog.describe().getInt("pid"));

        // 21553 消失的同时，早已存活的 25178 持有目标虚拟屏上的可见任务。
        platform.now += 60_000;
        platform.setTask(TARGET, PACKAGE + "/.Main", 0);
        platform.alivePids.clear();
        platform.alivePids.add(25178);
        platform.startTimeByPid.put(25178, 105_000L); // 远早于 previousSeenAt (102_000 vs 162_000 -> 提前存活)
        platform.candidates = List.of(
                new SystemApis.ProcessCandidate(25178, 10321, PACKAGE, 100, "activity_manager"),
                new SystemApis.ProcessCandidate(28538, 10321, PACKAGE, 400, "activity_manager"));
        platform.windowOwner = new SystemApis.ProcessCandidate(25178, 10321, PACKAGE, 100, "window_session");

        // 再过一个轮询让 21553 的 lastSeen 晚于 25178 启动时间（还原运行 3 分钟后后台 PID 死亡）。
        platform.alivePids.add(21553);
        platform.task = null;
        dog.poll();
        platform.now += 10_000;
        platform.setTask(TARGET, PACKAGE + "/.Main", 0);
        platform.alivePids.remove(Integer.valueOf(21553));
        dog.poll();

        assertFalse("不应将后台同名进程死亡误判为 game_exited", platform.events.contains("game_exited"));
        assertTrue(platform.events.contains("game_pid_rebound"));
        JSONObject rebound = platform.details("game_pid_rebound");
        assertEquals(21553, rebound.getInt("from_pid"));
        assertEquals(25178, rebound.getInt("to_pid"));
        assertEquals(25178, dog.describe().getInt("pid"));
    }

    @Test
    public void rebindsLiveBackgroundPidWhenTaskArrivesOnTargetDisplay() throws Exception {
        Fixture platform = new Fixture();
        platform.targetUid = 10321;
        platform.alivePids.add(21553);
        platform.candidates = List.of(new SystemApis.ProcessCandidate(21553, 10321, PACKAGE, 400, "activity_manager"));
        Watchdog dog = new Watchdog(config(), platform, platform);
        dog.poll();
        assertEquals(21553, dog.describe().getInt("pid"));

        // 21553 仍然存活，但目标虚拟屏上可见窗口由同包前台 25178 持有：自动平滑重绑，不发 game_exited。
        platform.now += 500;
        platform.setTask(TARGET, PACKAGE + "/.Main", 0);
        platform.alivePids.add(25178);
        platform.candidates = List.of(
                new SystemApis.ProcessCandidate(21553, 10321, PACKAGE, 400, "activity_manager"),
                new SystemApis.ProcessCandidate(25178, 10321, PACKAGE, 100, "activity_manager"));
        platform.windowOwner = new SystemApis.ProcessCandidate(25178, 10321, PACKAGE, 100, "window_session");
        dog.poll();

        assertFalse(platform.events.contains("game_exited"));
        assertTrue(platform.events.contains("game_pid_rebound"));
        JSONObject rebound = platform.details("game_pid_rebound");
        assertEquals(21553, rebound.getInt("from_pid"));
        assertEquals(25178, rebound.getInt("to_pid"));
        assertEquals("verified_target_window_owner", rebound.getString("reason"));
        assertEquals(25178, dog.describe().getInt("pid"));
    }

    @Test
    public void realForegroundCrashAndFreshRestartStillEmitsGameExited() throws Exception {
        Fixture platform = new Fixture();
        platform.targetUid = 10321;
        platform.setTask(TARGET, PACKAGE + "/.Main", 0);
        platform.alivePids.add(25178);
        platform.startTimeByPid.put(25178, 90_000L);
        platform.candidates = List.of(new SystemApis.ProcessCandidate(25178, 10321, PACKAGE, 100, "activity_manager"));
        platform.windowOwner = new SystemApis.ProcessCandidate(25178, 10321, PACKAGE, 100, "window_session");
        Watchdog dog = new Watchdog(config(), platform, platform);
        dog.poll();
        long previousSeen = platform.wallTimeMs();

        // 25178 真实崩溃后新起 29000（启动时间晚于 previousSeen）。
        platform.now += 500;
        platform.alivePids.clear();
        platform.alivePids.add(29000);
        platform.startTimeByPid.put(29000, previousSeen + 200);
        platform.candidates = List.of(new SystemApis.ProcessCandidate(29000, 10321, PACKAGE, 100, "activity_manager"));
        platform.windowOwner = new SystemApis.ProcessCandidate(29000, 10321, PACKAGE, 100, "window_session");
        dog.poll();

        assertTrue(platform.events.contains("game_exited"));
        assertTrue(platform.events.contains("game_started"));
        assertEquals(29000, dog.describe().getInt("pid"));
    }

    @Test
    public void transientEmptyCmdlineWithLiveStatAndActivityRecordDoesNotTriggerFalseExit() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(TARGET, PACKAGE + "/.Main");
        platform.alivePids.add(123);
        platform.candidates = List.of(new SystemApis.ProcessCandidate(123, 10321, PACKAGE, 100, "activity_manager"));
        Watchdog dog = new Watchdog(config(), platform, platform);
        dog.poll();

        // cmdline 暂时读空，但 /proc/stat 仍为 S 且 ActivityManager 仍报告该 PID。
        platform.alivePids.clear();
        platform.statStateByPid.put(123, "S");
        dog.poll();
        assertFalse(platform.events.contains("game_exited"));

        // 真正进入僵死态 Z 后正常上报退出。
        platform.statStateByPid.put(123, "Z");
        platform.candidates = List.of();
        platform.runningPid = -1;
        dog.poll();
        assertTrue(platform.events.contains("game_exited"));
    }

    @Test
    public void moveBackCircuitBreakerStopsSigkillPingPongLoopAfterPrimaryPullCrash() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(TARGET, PACKAGE + "/.Main");
        platform.alivePids.add(1001);
        Watchdog dog = new Watchdog(config(), platform, platform);
        dog.poll(); // 已在目标屏正常运行主界面

        // 用户无 SDK 弹窗直接把游戏拉到主屏 display 0。
        platform.now += 2000;
        platform.setTask(0, PACKAGE + "/.Main");
        dog.poll();
        assertEquals(1, platform.moveCalls);
        assertEquals(false, platform.details("task_display_changed").getBoolean("after_sdk"));

        // 回迁后 800ms 星铁跨屏自杀重启，新任务落回 display 0（还原 KFAV-406J / GPVM-3JXY / Z8MF-T61Z）。
        platform.now += 800;
        platform.alivePids.clear();
        platform.alivePids.add(1002);
        platform.runningPid = 1002;
        platform.setTask(0, PACKAGE + "/.Main");
        dog.poll();

        assertEquals(1, platform.moveCalls); // 熔断后不再重复回迁
        assertTrue(platform.events.contains("game_exited"));
        assertEquals("after_move_back", platform.details("game_exited").getJSONObject("observation").getString("exit_context"));
        assertTrue(platform.events.contains("move_back_failed"));
        JSONObject failed = platform.details("move_back_failed");
        assertTrue(failed.getBoolean("final"));
        assertEquals("game_exited_after_move_back", failed.getString("reason"));
        assertTrue(failed.getBoolean("pulled_to_primary"));
    }

    @Test
    public void directPrimaryPullExitRecordsPulledToPrimaryContext() throws Exception {
        Fixture platform = new Fixture();
        platform.setTask(TARGET, PACKAGE + "/.Main");
        platform.alivePids.add(1001);
        Watchdog dog = new Watchdog(config(), platform, platform);
        dog.poll();

        platform.now += 2000;
        platform.setTask(0, PACKAGE + "/.Main");
        platform.alivePids.clear();
        platform.runningPid = -1;
        dog.poll();

        assertTrue(platform.events.contains("game_exited"));
        assertEquals("pulled_to_primary_display",
                platform.details("game_exited").getJSONObject("observation").getString("exit_context"));
    }

    @Test
    public void parsesWindowOwnerPidAndUidForTargetDisplay() {
        String dump = ""
                + "  Window #0 Window{aaa u0 example.game/example.game.Main}:\n"
                + "    mDisplayId=0 rootTaskId=10 mSession=Session{111 21553:10321}\n"
                + "    mOwnerUid=10321 taskId=10 isVisible=false mHasSurface=false\n"
                + "  Window #1 Window{bbb u0 example.game/example.game.Main}:\n"
                + "    mDisplayId=31 rootTaskId=209 mSession=Session{222 25178:10321}\n"
                + "    mOwnerUid=10321 taskId=209 isVisible=true mHasSurface=true\n";
        SystemApis.ProcessCandidate owner = SystemApis.parseWindowOwner(dump, PACKAGE, 31, 209);
        assertEquals(25178, owner.pid);
        assertEquals(10321, owner.uid);
        assertEquals(0, owner.userId);
        assertEquals("window_session", owner.source);
    }

    private static Watchdog.Config config() {
        Watchdog.Config config = new Watchdog.Config();
        config.packageName = PACKAGE;
        config.mainActivity = MAIN;
        config.autoFocus = true;
        config.settlePolls = 1;
        return config;
    }

    private static final class Fixture implements Watchdog.Platform, Watchdog.Host {
        final FrameSequencer frames = new FrameSequencer();
        final List<String> events = new ArrayList<>();
        final List<JSONObject> eventFields = new ArrayList<>();
        StackEntry task;
        long now = 2000;
        int focusCalls;
        int moveCalls;
        int asleepNotifications;
        boolean produceOnFocus;
        boolean rejectMove;
        boolean publishWhileReadingSequence;
        boolean lockOnMove;
        boolean sleepOnMove;
        boolean locked;
        boolean awake = true;
        int runningPid = 123;
        int targetUid = -1;
        final java.util.Set<Integer> alivePids = new java.util.HashSet<>();
        final java.util.Map<Integer, Long> startTimeByPid = new java.util.HashMap<>();
        final java.util.Map<Integer, String> statStateByPid = new java.util.HashMap<>();
        List<SystemApis.ProcessCandidate> candidates = List.of();
        SystemApis.ProcessCandidate windowOwner;
        boolean frameUnavailable;

        Fixture() {
            frames.setActive(true);
        }

        void setTask(int display, String top) {
            setTask(display, top, -1);
        }

        void setTask(int display, String top, int userId) {
            task = new StackEntry(display == TARGET ? 9 : 8, display, true, top, userId);
            task.taskIds.add(17);
            task.taskNames.add(PACKAGE + "/.Main");
        }

        void publishFrame() {
            now += 2;
            frames.publish(nanoTime() - 1, nanoTime(), now);
        }

        JSONObject details(String event) {
            assertTrue("missing event " + event, events.contains(event));
            return eventFields.get(events.indexOf(event));
        }

        @Override
        public long elapsedMs() {
            return now;
        }

        @Override
        public long nanoTime() {
            return now * 1_000_000L;
        }

        @Override
        public boolean interactive() {
            return awake;
        }

        @Override
        public boolean keyguardLocked() {
            return locked;
        }

        @Override
        public String processName(int pid) {
            if (!alivePids.isEmpty() || !candidates.isEmpty() || !statStateByPid.isEmpty()) {
                return alivePids.contains(pid) ? PACKAGE : null;
            }
            return pid == runningPid ? PACKAGE : null;
        }

        @Override
        public int findProcess(String packageName) {
            return runningPid;
        }

        @Override
        public int packageUid(String packageName, int userId) {
            return targetUid;
        }

        @Override
        public List<SystemApis.ProcessCandidate> runningProcesses(String packageName) {
            return candidates;
        }

        @Override
        public SystemApis.ProcessCandidate windowOwner(String packageName, int displayId, int taskId) {
            return windowOwner;
        }

        @Override
        public String processStatState(int pid) {
            return statStateByPid.get(pid);
        }

        @Override
        public long wallTimeMs() { return now + 100_000; }

        @Override
        public JSONObject processIdentity(int pid) throws Exception {
            JSONObject obj = new JSONObject().put("pid", pid).put("name", PACKAGE).put("start_ticks", "99");
            Long startMs = startTimeByPid.get(pid);
            if (startMs != null) {
                obj.put("start_time_ms", startMs.longValue());
            }
            return obj;
        }

        @Override
        public String inspectorMode() {
            return "hidden";
        }

        @Override
        public List<StackEntry> stacks() {
            return task == null ? List.of() : List.of(task);
        }

        @Override
        public void move(int stackId, int displayId) {
            if (rejectMove) {
                throw new IllegalStateException("move rejected");
            }
            moveCalls++;
            setTask(displayId, PACKAGE + "/.Main");
            locked = lockOnMove;
            awake = !sleepOnMove;
        }

        @Override
        public void emit(String type, JSONObject fields) {
            events.add(type);
            eventFields.add(fields);
        }

        @Override
        public int currentDisplayId() {
            return TARGET;
        }

        @Override
        public long latestSeq() {
            if (publishWhileReadingSequence) {
                publishWhileReadingSequence = false;
                publishFrame();
            }
            return frames.latest();
        }

        @Override
        public FrameSequencer.Frame latestFrame(int displayId) {
            if (frameUnavailable) throw new IllegalStateException("frame reader released");
            return displayId == TARGET ? frames.current() : null;
        }

        @Override
        public void launch(String component, int displayId) {
            throw new AssertionError("the test does not relaunch the game");
        }

        @Override
        public boolean focusDisplay(int displayId) {
            assertEquals(TARGET, displayId);
            assertEquals(TARGET, task.displayId);
            focusCalls++;
            if (produceOnFocus) {
                publishFrame();
            }
            return true;
        }

        @Override
        public void onDeviceAsleep() {
            asleepNotifications++;
        }
    }

    @Test
    public void staleHiddenTaskAllowedOnlyForInvisibleOffDisplayEmptyTask() throws Exception {
        Fixture platform = new Fixture();
        Watchdog.Config config = config();
        config.displayId = TARGET;
        Watchdog dog = new Watchdog(config, platform, platform);
        dog.poll();

        // 历史 Recents 空壳任务：在 display 0、不可见、无 topActivity。
        StackEntry stale = new StackEntry(39, 0, false, null);
        stale.taskIds.add(39);
        stale.taskNames.add(PACKAGE + "/.Main");
        platform.task = stale;
        assertTrue(Watchdog.isStaleHiddenTask(stale, TARGET));
        assertTrue(dog.hasGameTask(PACKAGE + "/.Main", TARGET, false));
        assertFalse(dog.hasGameTask(PACKAGE + "/.Main", TARGET, true));

        // 保护：只要有 topActivity（主界面或 SDK）或可见或在目标屏，都不视为可跳过空壳。
        platform.setTask(0, PACKAGE + "/.Main");
        assertFalse(Watchdog.isStaleHiddenTask(platform.task, TARGET));
        assertTrue(dog.hasGameTask(PACKAGE + "/.Main", TARGET, true));

        platform.setTask(0, SDK);
        assertFalse(Watchdog.isStaleHiddenTask(platform.task, TARGET));
        assertTrue(dog.hasGameTask(PACKAGE + "/.Main", TARGET, true));

        StackEntry hiddenOnTarget = new StackEntry(40, TARGET, false, null);
        hiddenOnTarget.taskIds.add(40);
        hiddenOnTarget.taskNames.add(PACKAGE + "/.Main");
        platform.task = hiddenOnTarget;
        assertFalse(Watchdog.isStaleHiddenTask(hiddenOnTarget, TARGET));
        assertTrue(dog.hasGameTask(PACKAGE + "/.Main", TARGET, true));
    }

    @Test
    public void coldRestartBeforeLaunchProtectsStreamingAndTargetVisibleTasks() throws Exception {
        Fixture platform = new Fixture();
        Watchdog.Config config = config();
        config.displayId = TARGET;
        Watchdog dog = new Watchdog(config, platform, platform);
        String stream = PACKAGE + "/.Stream";

        // 实体屏大厅旧进程 -> 应该先冷停再冷启动到虚拟屏。
        platform.setTask(0, PACKAGE + "/.Main");
        assertTrue(dog.shouldColdRestartBeforeLaunch(PACKAGE, TARGET, stream));

        // 已经在串流页 -> 绝不能打断。
        platform.setTask(0, stream);
        assertFalse(dog.shouldColdRestartBeforeLaunch(PACKAGE, TARGET, stream));

        // 已经在目标虚拟屏正常可见 -> 无需冷停。
        platform.setTask(TARGET, PACKAGE + "/.Main");
        assertFalse(dog.shouldColdRestartBeforeLaunch(PACKAGE, TARGET, stream));

        // 无运行进程 -> 无需冷停。
        platform.task = null;
        platform.runningPid = -1;
        assertFalse(dog.shouldColdRestartBeforeLaunch(PACKAGE, TARGET, stream));
    }

    @Test
    public void launchAndStopCommandsIncludeExplicitUserWhenResolved() {
        String[] withUser = DeviceService.buildStartActivityCommand("pkg/.Main", 6, true, 0);
        assertEquals(java.util.Arrays.asList(
                "cmd", "activity", "start-activity", "--user", "0", "-W", "--display", "6",
                "-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER", "-n", "pkg/.Main"),
                java.util.Arrays.asList(withUser));

        String[] fallback = DeviceService.buildStartActivityCommand("pkg/.Main", 6, false, -1);
        assertEquals(java.util.Arrays.asList(
                "cmd", "activity", "start-activity", "--display", "6",
                "-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER", "-n", "pkg/.Main"),
                java.util.Arrays.asList(fallback));

        assertEquals(java.util.Arrays.asList("cmd", "activity", "force-stop", "--user", "0", "pkg"),
                java.util.Arrays.asList(DeviceService.buildStopAppCommand("pkg", 0)));
        assertEquals(java.util.Arrays.asList("cmd", "activity", "force-stop", "pkg"),
                java.util.Arrays.asList(DeviceService.buildStopAppCommand("pkg", -1)));
    }

    @Test
    public void virtualManualTimeoutAppliesOnlyToTargetVirtualDisplay() throws Exception {
        Fixture platform = new Fixture();
        Watchdog.Config config = config();
        config.displayId = TARGET;
        config.manualTimeoutMs = 15000;
        config.virtualManualTimeoutMs = 60000;
        Watchdog dog = new Watchdog(config, platform, platform);

        // 虚拟屏上的 SDK 窗口受 virtualManualTimeoutMs=60s 兜底，16s 不误报。
        platform.setTask(TARGET, SDK);
        dog.poll();
        platform.now += 16000;
        dog.poll();
        assertFalse(platform.events.contains("manual_action_required"));

        // 达到 60s 硬上限后兜底上报。
        platform.now += 45000;
        dog.poll();
        assertTrue(platform.events.contains("manual_action_required"));

        // 实体屏 display 0 上的 SDK 窗口仍保持 15s 快速上报。
        platform.events.clear();
        platform.setTask(0, PACKAGE + "/.OtherSdk");
        dog.poll();
        platform.now += 16000;
        dog.poll();
        assertTrue(platform.events.contains("manual_action_required"));
    }
}
