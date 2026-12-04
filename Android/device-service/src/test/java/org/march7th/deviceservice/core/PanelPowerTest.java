package org.march7th.deviceservice.core;

import org.junit.Before;
import org.junit.Test;

import java.util.ArrayList;
import java.util.List;

import static org.junit.Assert.*;

public class PanelPowerTest {
    private static final Object TOKEN = new Object();
    private static final List<Integer> MODES = new ArrayList<>();

    @Before
    public void reset() {
        MODES.clear();
    }

    private PanelPower resolve(int sdk, boolean honor, Class<?> surface) throws ReflectiveOperationException {
        return PanelPower.resolve(sdk, honor, surface, Object.class, () -> {
            throw new AssertionError("must not load android_servers");
        });
    }

    @Test
    public void honorKeepsTheSafeInternalTokenOnNewAndroidVersions() throws Exception {
        for (int sdk : new int[]{29, 34, 35, 37}) {
            PanelPower panel = resolve(sdk, true, InternalSurface.class);
            panel.set(false);
            panel.set(true);
        }
        assertEquals(List.of(0, 2, 0, 2, 0, 2, 0, 2), MODES);
    }

    @Test
    public void honorCanUseEitherOfItsOtherRetainedSurfaceControlApis() throws Exception {
        resolve(35, true, BuiltInSurface.class).set(false);
        resolve(35, true, PhysicalSurface.class).set(true);
        assertEquals(List.of(0, 2, 2), MODES);
    }

    @Test
    public void unsupportedHonorNeverLoadsNativeCodeOrTouchesThePanel() {
        for (Class<?> surface : List.of(Surface.class, PartialSurface.class)) {
            ReflectiveOperationException error = assertThrows(ReflectiveOperationException.class,
                    () -> resolve(35, true, surface));
            assertTrue(error.getMessage().contains("android_servers loading skipped"));
        }
        assertTrue(MODES.isEmpty());
    }

    @Test
    public void everyTokenIsValidatedBeforeTheFirstPanelIsChanged() {
        assertThrows(IllegalStateException.class, () -> resolve(35, true, MissingTokenSurface.class));
        assertTrue(MODES.isEmpty());
    }

    @Test
    public void existingOlderAndNewerNonHonorPathsKeepWorking() throws Exception {
        resolve(29, false, InternalSurface.class).set(false);
        resolve(35, false, PhysicalSurface.class).set(true);
        int[] loads = {0};
        PanelPower panel = PanelPower.resolve(35, false, Surface.class, Object.class, () -> {
            loads[0]++;
            return PhysicalSurface.class;
        });
        panel.set(false);
        assertEquals(1, loads[0]);
        assertEquals(List.of(0, 2, 2, 0, 0), MODES);
    }

    public static class Surface {
        public static void setDisplayPowerMode(Object token, int mode) {
            assertSame(TOKEN, token);
            MODES.add(mode);
        }
    }

    public static class InternalSurface extends Surface {
        public static Object getInternalDisplayToken() { return TOKEN; }
    }

    public static class BuiltInSurface extends Surface {
        public static Object getBuiltInDisplay(int id) {
            assertEquals(0, id);
            return TOKEN;
        }
    }

    public static class PartialSurface extends Surface {
        public static Object getPhysicalDisplayToken(long id) { return TOKEN; }
    }

    public static class PhysicalSurface extends PartialSurface {
        public static long[] getPhysicalDisplayIds() { return new long[]{1, 2}; }
    }

    public static class MissingTokenSurface extends PhysicalSurface {
        public static Object getPhysicalDisplayToken(long id) { return id == 1 ? TOKEN : null; }
    }
}
