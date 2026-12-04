package org.march7th.deviceservice.core;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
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

    private static final class Fixture implements GameExitDiagnostics.Source {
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
}
