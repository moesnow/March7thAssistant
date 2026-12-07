package org.march7th.deviceservice;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.json.JSONObject;
import org.junit.Test;

import java.util.concurrent.TimeUnit;

public class RequestTraceTest {
    private static long ms(long value) {
        return TimeUnit.MILLISECONDS.toNanos(value);
    }

    @Test
    public void describesWhereARequestIsStuck() throws Exception {
        JSONObject frame = new JSONObject().put("id", 12).put("cmd", "frame").put("timeout_ms", 1000);
        RequestTrace trace = new RequestTrace(frame, ms(100));
        assertEquals("cmd=frame id=12 handling for 900 ms", trace.describe(ms(1000)));

        trace.handled(ms(8600), 2_764_800);
        assertEquals("cmd=frame id=12 handled in 8500 ms, writing 2764800 B for 400 ms", trace.describe(ms(9000)));

        trace.written(ms(8610));
        assertEquals("cmd=frame id=12 handled in 8500 ms, wrote 2764800 B in 10 ms, 390 ms ago", trace.describe(ms(9000)));
        assertEquals("cmd=frame id=12 handled in 8500 ms, wrote 2764800 B in 10 ms", trace.describe(ms(8610)));
        assertTrue(trace.slow());
    }

    @Test
    public void slowMeansPastTheRequestsOwnWaitBudget() throws Exception {
        RequestTrace launch = new RequestTrace(new JSONObject().put("id", 3).put("cmd", "launch").put("timeout_ms", 15000), 0);
        launch.handled(ms(9000), 0);
        assertFalse("还没写回的不算", launch.slow());
        launch.written(ms(9001));
        assertFalse(launch.slow());

        JSONObject events = new JSONObject().put("id", 4).put("cmd", "events");
        RequestTrace quick = new RequestTrace(events, 0);
        quick.handled(ms(1500), 10);
        quick.written(ms(1501));
        assertFalse(quick.slow());

        RequestTrace stalled = new RequestTrace(events, 0);
        stalled.handled(ms(4200), 10);
        stalled.written(ms(4201));
        assertTrue(stalled.slow());
    }

    @Test
    public void toleratesHeadersWithoutCommandOrId() {
        RequestTrace trace = new RequestTrace(new JSONObject(), 0);
        assertEquals("cmd=? id=null handling for 5 ms", trace.describe(ms(5)));
    }
}
