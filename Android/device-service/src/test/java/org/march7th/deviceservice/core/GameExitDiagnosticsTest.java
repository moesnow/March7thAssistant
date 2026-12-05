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
        int[] reasons = {3, 4, 5, 6, 9, 13, 14, 2, 10, 1, 0, 16};
        String[] expected = {"system_kill", "crash", "crash", "anr", "system_kill", "system_kill",
                "system_kill", "signaled", "user_requested", "self_exit", "unknown", "system_change"};
        for (int i = 0; i < reasons.length; i++) {
            Fixture source = new Fixture();
            source.records.put(record(reasons[i]));
            try (GameExitDiagnostics diagnostics = new GameExitDiagnostics(source)) {
                JSONObject result = diagnostics.collect(observation(), 1000);
                assertEquals(expected[i], category(result));
                assertEquals("system detail", result.getJSONObject("assessment").getJSONObject("exit_info").getString("description"));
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

    private static class Fixture implements GameExitDiagnostics.Source {
        JSONObject process = new JSONObject();
        JSONArray records = new JSONArray();
        JSONArray running = new JSONArray();
        JSONObject lateRecord;
        int queries;
        boolean failSecondHistory;
        boolean unsupported;
        boolean denied;
        boolean hang;

        @Override public long now() { return 1600; }
        @Override public JSONObject process(int pid) { return process; }
        @Override public JSONArray runningProcesses(String packageName) { return running; }
        @Override public void pause() { }

        @Override
        public JSONObject exitHistory(String packageName, int pid) throws Exception {
            assertEquals(PACKAGE, packageName);
            assertEquals(123, pid);
            queries++;
            if (hang) new CountDownLatch(1).await();
            if (denied || (failSecondHistory && queries == 2)) throw new SecurityException("DUMP denied");
            if (unsupported) return new JSONObject().put("status", "unsupported").put("sdk", 29);
            JSONArray values = new JSONArray(records.toString());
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
