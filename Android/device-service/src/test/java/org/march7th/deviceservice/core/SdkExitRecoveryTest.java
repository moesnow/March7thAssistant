package org.march7th.deviceservice.core;

import org.json.JSONObject;
import org.junit.Test;
import java.util.function.BooleanSupplier;
import static org.junit.Assert.*;

public class SdkExitRecoveryTest {
    private static class Host implements SdkExitRecovery.Host {
        long now = 2000;
        int inputs;
        String problem;
        Runnable beforeInput = () -> {};
        public long now() { return now; }
        public String problem() { return problem; }
        public boolean tap(BooleanSupplier allowed) {
            beforeInput.run();
            if (!allowed.getAsBoolean()) return false;
            inputs++;
            return true;
        }
    }

    @Test
    public void limitsOneEpisodeAndDoesNotReplayACancelAttempt() throws Exception {
        SdkExitRecovery recovery = new SdkExitRecovery();
        Host host = new Host();
        assertTrue(recovery.cancel("sdk-1", 10, 15000, host).getBoolean("attempted"));
        host.now += 1500;
        assertFalse(recovery.cancel("sdk-1", 10, 15000, host).getBoolean("attempted"));
        assertTrue(recovery.cancel("sdk-1", 11, 15000, host).getBoolean("attempted"));
        host.now += 1500;
        assertTrue(recovery.cancel("sdk-1", 12, 15000, host).getBoolean("attempted"));
        host.now += 1500;
        assertEquals("exhausted", recovery.cancel("sdk-1", 13, 15000, host).getString("status"));
        assertEquals(3, host.inputs);
        assertTrue(recovery.cancel("sdk-2", 14, 15000, host).getBoolean("attempted"));
    }

    @Test
    public void rechecksContextDeadlineAndStopAfterWaitingForTheInputLock() throws Exception {
        for (String block : new String[]{"sdk_changed", "task_changed", "display_changed", "stopped", "deadline"}) {
            SdkExitRecovery recovery = new SdkExitRecovery();
            Host host = new Host();
            host.beforeInput = () -> {
                if (block.equals("deadline")) host.now = 15000;
                else host.problem = block;
            };
            JSONObject result = recovery.cancel("sdk-1", 10, 15000, host);
            assertFalse(result.toString(), result.getBoolean("attempted"));
            assertEquals(block, result.getString("status"));
            assertEquals(0, host.inputs);
        }
    }

    @Test
    public void aSlowContextQueryCannotExtendTheDeadline() throws Exception {
        Host host = new Host() {
            public String problem() { now = 16000; return null; }
        };
        JSONObject result = new SdkExitRecovery().cancel("sdk-1", 10, 15000, host);
        assertFalse(result.getBoolean("attempted"));
        assertEquals("deadline", result.getString("status"));
        assertEquals(0, host.inputs);
    }
}
