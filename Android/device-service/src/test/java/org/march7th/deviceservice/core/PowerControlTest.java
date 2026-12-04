package org.march7th.deviceservice.core;

import org.junit.Test;

import java.lang.reflect.Method;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertThrows;

public class PowerControlTest {
    public static final class Android12PowerManager {
        int displayId = -1;
        long time = -1;
        int event = -1;
        int flags = -1;
        int wakeReason = -1;
        String wakeDetails;
        String wakePackage;

        // 干扰重载：如果用 getMethods() 无序遍历，可能错选成无参或错误签名的重载
        public void userActivity(String decoy) {
            throw new AssertionError("decoy overload must not be selected");
        }

        public void userActivity(int displayId, long time, int event, int flags) {
            this.displayId = displayId;
            this.time = time;
            this.event = event;
            this.flags = flags;
        }

        public void userActivity(long time, int event, int flags) {
            throw new AssertionError("Android 12+ should prefer 4-arg userActivity");
        }

        public void wakeUp(long time, String decoy) {
            throw new AssertionError("decoy wakeUp overload must not be selected");
        }

        public void wakeUp(long time, int reason, String details, String opPackageName) {
            this.time = time;
            this.wakeReason = reason;
            this.wakeDetails = details;
            this.wakePackage = opPackageName;
        }
    }

    public static final class Android10PowerManager {
        long time = -1;
        int event = -1;
        int flags = -1;
        String wakeDetails;
        String wakePackage;

        public void userActivity(int decoy) {
            throw new AssertionError("decoy overload must not be selected");
        }

        public void userActivity(long time, int event, int flags) {
            this.time = time;
            this.event = event;
            this.flags = flags;
        }

        public void wakeUp(long time, String details, String opPackageName) {
            this.time = time;
            this.wakeDetails = details;
            this.wakePackage = opPackageName;
        }
    }

    public static final class UnsupportedPowerManager {
        public void userActivity(String onlyDecoy) {
        }

        public void wakeUp(int onlyDecoy) {
        }
    }

    @Test
    public void resolvesAndInvokesFourArgUserActivityAndWakeUp() throws Exception {
        Android12PowerManager pm = new Android12PowerManager();
        Method ua = PowerControl.resolveUserActivity(Android12PowerManager.class);
        assertEquals(4, ua.getParameterTypes().length);
        PowerControl.invokeUserActivity(pm, ua, 12345L, 1);
        assertEquals(0, pm.displayId);
        assertEquals(12345L, pm.time);
        assertEquals(0, pm.event);
        assertEquals(1, pm.flags);

        Method wake = PowerControl.resolveWakeUp(Android12PowerManager.class);
        assertEquals(4, wake.getParameterTypes().length);
        PowerControl.invokeWakeUp(pm, wake, 67890L, PowerControl.WAKE_REASON_APPLICATION, "m7a:keep_awake", "com.android.shell");
        assertEquals(67890L, pm.time);
        assertEquals(PowerControl.WAKE_REASON_APPLICATION, pm.wakeReason);
        assertEquals("m7a:keep_awake", pm.wakeDetails);
        assertEquals("com.android.shell", pm.wakePackage);
    }

    @Test
    public void fallsBackToThreeArgSignaturesOnOlderAndroid() throws Exception {
        Android10PowerManager pm = new Android10PowerManager();
        Method ua = PowerControl.resolveUserActivity(Android10PowerManager.class);
        assertEquals(3, ua.getParameterTypes().length);
        PowerControl.invokeUserActivity(pm, ua, 5555L, 0);
        assertEquals(5555L, pm.time);
        assertEquals(0, pm.event);
        assertEquals(0, pm.flags);

        Method wake = PowerControl.resolveWakeUp(Android10PowerManager.class);
        assertEquals(3, wake.getParameterTypes().length);
        PowerControl.invokeWakeUp(pm, wake, 9999L, PowerControl.WAKE_REASON_APPLICATION, "m7a:keep_awake", "com.android.shell");
        assertEquals(9999L, pm.time);
        assertEquals("m7a:keep_awake", pm.wakeDetails);
        assertEquals("com.android.shell", pm.wakePackage);
    }

    @Test
    public void rejectsIncompatibleOverloads() {
        assertThrows(NoSuchMethodException.class, () -> PowerControl.resolveUserActivity(UnsupportedPowerManager.class));
        assertThrows(NoSuchMethodException.class, () -> PowerControl.resolveWakeUp(UnsupportedPowerManager.class));
    }
}
