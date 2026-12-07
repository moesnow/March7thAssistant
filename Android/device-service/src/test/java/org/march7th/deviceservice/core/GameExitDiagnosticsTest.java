package org.march7th.deviceservice.core;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertSame;
import static org.junit.Assert.assertTrue;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

public class GameExitDiagnosticsTest {
    private static final String PACKAGE = "example.game";

    private static JSONObject process(String ticks) throws Exception {
        return new JSONObject().put("pid", 123).put("name", PACKAGE).put("start_ticks", ticks)
                .put("state", "S").put("status", "ok");
    }

    private static JSONObject observation() throws Exception {
        return new JSONObject().put("pid", 123).put("package", PACKAGE)
                .put("last_seen_time_ms", 1000).put("detected_time_ms", 1500)
                .put("process_before", process("99"));
    }

    private static JSONObject record(int reason) throws Exception {
        return new JSONObject().put("pid", 123).put("name", PACKAGE).put("timestamp_ms", 1400)
                .put("reason", reason).put("status", 9).put("description", "system detail");
    }

    private static String category(JSONObject result) throws Exception {
        return result.getJSONObject("assessment").getString("category");
    }

    @Test
    public void systemReasonsKeepCrashKillAndAmbiguousSignalsSeparate() throws Exception {
        int[] reasons = {3, 4, 5, 6, 9, 13, 14, 2, 10, 11, 1, 0, 16};
        String[] expected = {"system_kill", "crash", "crash", "anr", "system_kill", "system_kill",
                "system_kill", "signaled", "force_stop_or_user_requested", "user_stopped", "self_exit", "unknown", "system_change"};
        for (int i = 0; i < reasons.length; i++) {
            Fixture source = new Fixture();
            source.records.put(record(reasons[i]));
            try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
                JSONObject result = diagnostics.collect(observation(), 1000);
                assertEquals("reason " + reasons[i], expected[i], category(result));
                assertEquals("system detail", result.getJSONObject("assessment").getJSONObject("exit_info").getString("description"));
                assertEquals(reasons[i], result.getJSONObject("assessment").getInt("reason"));
            }
        }
    }

    @Test
    public void ignoresOldDeathsReusedPidsAndOtherProcesses() throws Exception {
        Fixture source = new Fixture();
        source.records.put(record(4).put("timestamp_ms", 999));
        source.records.put(record(4).put("pid", 124));
        source.records.put(record(4).put("name", PACKAGE + ":service"));
        source.records.put(record(4).put("timestamp_ms", 4000));
        try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
            JSONObject result = diagnostics.collect(observation(), 1000);
            assertEquals("unknown", category(result));
            assertFalse(result.getJSONObject("assessment").has("exit_info"));
            assertEquals(4, result.getJSONArray("exit_history_checks").getJSONObject(0).getJSONArray("records").length());
        }
    }

    @Test
    public void unchangedProcessIdentityProvesTheDetectionWasFalseButNewIdentityDoesNot() throws Exception {
        Fixture source = new Fixture();
        source.process = process("99");
        try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
            assertEquals("detection_false_positive", category(diagnostics.collect(observation(), 1000)));
            source.process = process("100");
            assertEquals("unknown", category(diagnostics.collect(observation(), 1000)));
            source.process = process("99").put("state", "Z");
            assertEquals("unknown", category(diagnostics.collect(observation(), 1000)));
        }
    }

    @Test
    public void restartedGameIsNotReportedAsAFalseDetection() throws Exception {
        Fixture source = new Fixture();
        source.running.put(new JSONObject().put("pid", 456).put("name", PACKAGE));
        try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
            assertEquals("process_restarted", category(diagnostics.collect(observation(), 1000)));
        }
    }

    @Test
    public void conflictingEvidenceStaysUnknownInsteadOfGuessingCrashOrFalseDetection() throws Exception {
        Fixture source = new Fixture();
        source.records.put(record(4));
        source.process = process("99");
        try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
            JSONObject result = diagnostics.collect(observation(), 1000);
            assertEquals("unknown", category(result));
            assertEquals("conflicting_process_and_exit_evidence", result.getJSONObject("assessment").getString("basis"));
            assertTrue(result.getJSONObject("assessment").has("exit_info"));
        }
    }

    @Test
    public void retriesLateSystemRecordsAndKeepsTheFirstRecordIfTheSecondQueryFails() throws Exception {
        Fixture source = new Fixture();
        source.lateRecord = record(5);
        try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
            JSONObject result = diagnostics.collect(observation(), 1000);
            assertEquals("crash", category(result));
            assertEquals(2, result.getJSONArray("process_checks").length());
            assertEquals(0, result.getJSONArray("exit_history_checks").getJSONObject(0).getJSONArray("records").length());
        }
        source = new Fixture();
        source.records.put(record(3));
        source.failSecondHistory = true;
        try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
            JSONObject result = diagnostics.collect(observation(), 1000);
            assertEquals("system_kill", category(result));
            assertEquals("unavailable", result.getJSONArray("exit_history_checks").getJSONObject(1).getString("status"));
        }
    }

    @Test
    public void unsupportedOrDeniedSystemQueriesStayUnknownAndKeepTheirErrors() throws Exception {
        Fixture source = new Fixture();
        source.unsupported = true;
        try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
            JSONObject result = diagnostics.collect(observation(), 1000);
            assertEquals("unknown", category(result));
            assertEquals("unsupported", result.getJSONArray("exit_history_checks").getJSONObject(0).getString("status"));
            source.unsupported = false;
            source.denied = true;
            result = diagnostics.collect(observation(), 1000);
            assertEquals("unknown", category(result));
            assertTrue(result.getJSONArray("exit_history_checks").getJSONObject(0).getString("error").contains("denied"));
        }
    }

    @Test(timeout = 10000)
    public void consecutiveCollectionsKeepTheirEvidenceWhenThePreviousCallHasReturned() throws Exception {
        Fixture source = new Fixture();
        try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
            for (int i = 0; i < 1000; i++) {
                JSONObject result = diagnostics.collect(observation(), 1000);
                assertEquals("collection " + i, "ok", result.getString("status"));
                assertEquals(2, result.getJSONArray("exit_history_checks").length());
            }
        }
    }

    @Test(timeout = 10000)
    public void uninterruptibleQueryBoundsLaterWaitsAndRecoversWithoutRunningExpiredRequests() throws Exception {
        BlockingFixture source = new BlockingFixture();
        try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
            assertEquals("timeout", diagnostics.collect(observation(), 300).getString("status"));
            assertTrue(source.entered.await(1, TimeUnit.SECONDS));
            for (int i = 0; i < 3; i++) {
                long started = System.nanoTime();
                JSONObject result = diagnostics.collect(observation(), 100);
                assertEquals("timeout", result.getString("status"));
                assertEquals(0, result.getJSONArray("process_checks").length());
                assertTrue(TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started) < 1000);
            }
            source.release.countDown();
            JSONObject result = diagnostics.collect(observation(), 1000);
            assertEquals("ok", result.getString("status"));
            assertEquals(2, result.getJSONArray("exit_history_checks").length());
            assertEquals(3, source.queries); // 卡住的一次和恢复后的两次，过期的等待请求不再执行。
        } finally {
            source.release.countDown();
        }
    }

    @Test
    public void hangingSystemQueryHasABudgetAndPreservesEarlierProcessEvidence() throws Exception {
        Fixture source = new Fixture();
        source.hang = true;
        try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
            long started = System.nanoTime();
            JSONObject result = diagnostics.collect(observation(), 100);
            assertEquals("timeout", result.getString("status"));
            assertEquals(1, result.getJSONArray("process_checks").length());
            assertEquals("unknown", category(result));
            assertTrue(TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started) < 1000);
        }
    }

    @Test
    public void secondaryQueryCompletingSameTimestampReasonReplacesUnknownH328D7CV() throws Exception {
        // 还原 H328-D7CV：同 PID、同 timestamp，第一次 reason=0/status=0，第二次补全为 reason=2/status=9。
        Fixture source = new Fixture();
        source.records.put(record(0).put("status", 0).put("description", JSONObject.NULL).put("timestamp_ms", 1400));
        source.secondRecords = new JSONArray().put(record(2).put("status", 9).put("description", JSONObject.NULL).put("timestamp_ms", 1400));
        try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
            JSONObject result = diagnostics.collect(observation(), 1000);
            JSONObject assessment = result.getJSONObject("assessment");
            assertEquals("signaled", assessment.getString("category"));
            assertEquals(2, assessment.getInt("reason"));
            assertEquals(9, assessment.getInt("status"));
            assertEquals(2, assessment.getJSONObject("exit_info").getInt("reason"));
        }
    }

    @Test
    public void conflictingNonZeroReasonsAtSameTimestampStayUnknownAndPreserveBoth() throws Exception {
        Fixture source = new Fixture();
        source.records.put(record(3).put("timestamp_ms", 1400));
        source.secondRecords = new JSONArray().put(record(4).put("timestamp_ms", 1400));
        try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
            JSONObject result = diagnostics.collect(observation(), 1000);
            JSONObject assessment = result.getJSONObject("assessment");
            assertEquals("unknown", assessment.getString("category"));
            assertEquals("conflicting_exit_history_records", assessment.getString("basis"));
            assertTrue(assessment.getBoolean("reason_conflict"));
            assertEquals(3, assessment.getJSONObject("exit_info").getInt("reason"));
            assertEquals(4, assessment.getJSONObject("conflicting_exit_info").getInt("reason"));
        }
    }

    @Test
    public void nearLastSeenForceStopMatchesWhenBoundedByProcessStartTimeAndRejectsReusedOldPid() throws Exception {
        // 还原 PDRB-6X7R(-420ms)、HBNZ-3WB8(-55ms)、63RY-MGP1(-107ms)、2MCQ-7707(-305ms)。
        long[] deltas = {-55L, -107L, -305L, -420L};
        for (long delta : deltas) {
            Fixture source = new Fixture();
            source.records.put(new JSONObject().put("pid", 123).put("name", PACKAGE)
                    .put("timestamp_ms", 10000L + delta).put("reason", 10).put("status", 0)
                    .put("description", "[FORCE STOP] stop " + PACKAGE + " due to com.vivo.abe"));
            JSONObject obs = new JSONObject().put("pid", 123).put("package", PACKAGE)
                    .put("last_seen_time_ms", 10000L).put("detected_time_ms", 10500L)
                    .put("process_before", process("99").put("start_time_ms", 5000L));
            source.nowMs = 10600L;
            try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
                JSONObject result = diagnostics.collect(obs, 1000);
                JSONObject assessment = result.getJSONObject("assessment");
                assertEquals("delta " + delta, "system_force_stop", assessment.getString("category"));
                assertEquals("near_last_seen_exit_record", assessment.getString("basis"));
                assertEquals(delta, assessment.getLong("delta_from_last_seen_ms"));
                assertEquals("vivo_abe", assessment.getString("caller_hint"));
            }
        }

        // PID 复用负例：退出记录早于当前进程启动时间（即使只比 lastSeen 早 100ms）也必须拒绝。
        Fixture reused = new Fixture();
        reused.nowMs = 10600L;
        reused.records.put(new JSONObject().put("pid", 123).put("name", PACKAGE)
                .put("timestamp_ms", 9900L).put("reason", 10).put("status", 0)
                .put("description", "[FORCE STOP] stop " + PACKAGE + " due to com.vivo.abe"));
        JSONObject freshObs = new JSONObject().put("pid", 123).put("package", PACKAGE)
                .put("last_seen_time_ms", 10000L).put("detected_time_ms", 10500L)
                .put("process_before", process("200").put("start_time_ms", 9950L));
        try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(reused)) {
            JSONObject result = diagnostics.collect(freshObs, 1000);
            assertEquals("unknown", category(result));
            assertFalse(result.getJSONObject("assessment").has("exit_info"));
        }
    }

    @Test
    public void vendorForceStopDescriptionsAndOriginOsCallerPidAreClassifiedWithoutBlamingUser() throws Exception {
        String[][] cases = {
                {"[FORCE STOP] stop example.game due to com.vivo.abe", "system_force_stop", "vivo_abe"},
                {"[FORCE STOP] stop example.game due to com.vivo.pem", "system_force_stop", "vivo_pem"},
                {"[FORCE STOP] stop example.game due to WithOutCancelNoti", "system_force_stop", "vivo_without_cancel_noti"},
                {"stop example.game due to MiuiMemoryService(vis-activity)", "system_force_stop", "miui_memory_service"},
                {"stop example.game due to from pid 1553 iAwareF[SystemManager] 603873ms", "system_force_stop", "honor_system_manager"},
                {"[FORCE STOP] stop example.game due to forceStopPackageByUid 1000pid 5258", "system_force_stop", "system_uid_1000"},
                {"[FORCE STOP] stop example.game due to single-cleaner", "force_stop_or_user_requested", "recent_or_cleaner"},
        };
        for (String[] entry : cases) {
            Fixture source = new Fixture();
            source.records.put(record(10).put("description", entry[0]));
            if (entry[0].contains("5258")) {
                source.caller = new JSONObject().put("pid", 5258).put("name", "com.vivo.abe").put("uid", 1000).put("status", "ok");
            } else if (entry[0].contains("1553")) {
                source.caller = new JSONObject().put("pid", 1553).put("name", "com.hihonor.systemmanager").put("uid", 1000).put("status", "ok");
            }
            try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
                JSONObject result = diagnostics.collect(observation(), 1000);
                JSONObject assessment = result.getJSONObject("assessment");
                assertEquals(entry[0], entry[1], assessment.getString("category"));
                if (entry[0].contains("5258")) {
                    // 解析到调用方进程 com.vivo.abe 后直接细化为 vivo_abe。
                    assertEquals("vivo_abe", assessment.getString("caller_hint"));
                    assertEquals(5258, source.lastCallerPid);
                    assertEquals("com.vivo.abe", assessment.getJSONObject("caller_process").getString("name"));
                } else {
                    assertEquals(entry[0], entry[2], assessment.getString("caller_hint"));
                }
            }
        }
    }

    @Test
    public void forwardsTargetUserIdAndParsesProcStatusMemInfoAndStartWallTime() throws Exception {
        Fixture source = new Fixture();
        source.records.put(record(3));
        source.environment = new JSONObject().put("meminfo", new JSONObject().put("mem_available_kb", 512000L));
        JSONObject obs = observation().put("target_user_id", 999);
        try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
            JSONObject result = diagnostics.collect(obs, 1000);
            assertEquals(999, source.lastUserId);
            assertEquals(512000L, result.getJSONObject("environment").getJSONObject("meminfo").getLong("mem_available_kb"));
        }

        JSONObject parsed = GameExitDiagnostics.parseProcStatus("Name:\tgame\nPPid:\t777\nUid:\t99910321\t99910321\t99910321\t99910321\n", new JSONObject());
        assertEquals(99910321, parsed.getInt("uid"));
        assertEquals(999, parsed.getInt("user_id"));
        assertEquals(777, parsed.getInt("ppid"));

        JSONObject mem = GameExitDiagnostics.parseMemInfo("MemTotal:       16384000 kB\nMemAvailable:    1234567 kB\nSwapFree:        4096 kB\n");
        assertEquals(16384000L, mem.getLong("mem_total_kb"));
        assertEquals(1234567L, mem.getLong("mem_available_kb"));
        assertEquals(4096L, mem.getLong("swap_free_kb"));

        assertEquals(1700000005000L, GameExitDiagnostics.estimateProcessStartWallMs("500", 100L, 1700000010000L, 10000L));
        assertEquals(5258, GameExitDiagnostics.extractCallerPid("[FORCE STOP] stop a due to forceStopPackageByUid 1000pid 5258", 123));
        assertEquals(2411, GameExitDiagnostics.extractCallerPid("remove-task callingPid:2411", 123));
        assertEquals(-1, GameExitDiagnostics.extractCallerPid("exit_self_123_10373", 123));
    }

    private static class Fixture implements GameExitDiagnostics.Source {
        long nowMs = 1600;
        JSONObject process = new JSONObject();
        JSONArray records = new JSONArray();
        JSONArray secondRecords;
        JSONArray running = new JSONArray();
        JSONObject lateRecord;
        JSONObject caller;
        JSONObject environment;
        int lastUserId = -1;
        int lastCallerPid = -1;
        int queries;
        boolean failSecondHistory;
        boolean unsupported;
        boolean denied;
        boolean hang;

        @Override public long now() { return nowMs; }
        @Override public JSONObject process(int pid) { return process; }
        @Override public JSONArray runningProcesses(String packageName) { return running; }
        @Override public void pause() { }

        @Override
        public JSONObject callerProcess(int pid) {
            lastCallerPid = pid;
            return caller;
        }

        @Override
        public JSONObject environmentSnapshot(String packageName, int userId, int remainingMs) {
            return environment;
        }

        @Override
        public JSONObject exitHistory(String packageName, int pid, int userId) throws Exception {
            lastUserId = userId;
            return exitHistory(packageName, pid);
        }

        @Override
        public JSONObject exitHistory(String packageName, int pid) throws Exception {
            assertEquals(PACKAGE, packageName);
            assertEquals(123, pid);
            queries++;
            if (hang) new CountDownLatch(1).await();
            if (denied || (failSecondHistory && queries == 2)) throw new SecurityException("DUMP denied");
            if (unsupported) return new JSONObject().put("status", "unsupported").put("sdk", 29);
            JSONArray base = (secondRecords != null && queries == 2) ? secondRecords : records;
            JSONArray values = new JSONArray(base.toString());
            if (lateRecord != null && queries == 2) values.put(lateRecord);
            return new JSONObject().put("status", "ok").put("records", values);
        }
    }

    private static final class BlockingFixture extends Fixture {
        final CountDownLatch entered = new CountDownLatch(1);
        final CountDownLatch release = new CountDownLatch(1);
        private Thread queryThread;

        @Override
        public JSONObject exitHistory(String packageName, int pid) throws Exception {
            if (queryThread == null) queryThread = Thread.currentThread();
            assertSame(queryThread, Thread.currentThread());
            entered.countDown();
            boolean interrupted = false;
            try {
                while (true) {
                    try {
                        release.await();
                        break;
                    } catch (InterruptedException e) {
                        interrupted = true; // 模拟不响应中断的系统查询。
                    }
                }
                return super.exitHistory(packageName, pid);
            } finally {
                if (interrupted) Thread.currentThread().interrupt();
            }
        }
    }
}
