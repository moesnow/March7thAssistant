package org.march7th.deviceservice.core;

import org.json.JSONObject;
import org.junit.Test;
import org.march7th.deviceservice.Cleanup;
import org.march7th.deviceservice.protocol.Protocol;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.PrintWriter;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

public class SideEffectsTest {
    public static final class FakeSurfaceControl {
        static boolean failOff;
        static final List<Integer> modes = new ArrayList<>();

        public static Object getInternalDisplayToken() {
            return "token-0";
        }

        public static void setDisplayPowerMode(Object token, int mode) {
            if (mode == 0 && failOff) {
                throw new RuntimeException("panel off rejected");
            }
            modes.add(mode);
        }
    }

    private static final class FakePlatform implements SideEffects.Platform {
        long now = 10_000L;
        boolean interactive = true;
        boolean keyguardLocked;
        boolean failPrepare;
        boolean failUserActivity;
        boolean failWakeUp;
        boolean failWakeupKey;
        boolean wakeUpTurnsInteractive = true;
        boolean wakeupKeyTurnsInteractive = true;
        int prepareCalls;
        int userActivityCalls;
        int lastFlags = -1;
        int wakeUpCalls;
        int wakeupKeyCalls;

        @Override
        public long elapsedMs() {
            return now;
        }

        @Override
        public boolean interactive() {
            return interactive;
        }

        @Override
        public boolean keyguardLocked() {
            return keyguardLocked;
        }

        @Override
        public void prepareUserActivity() throws ReflectiveOperationException {
            prepareCalls++;
            if (failPrepare) {
                throw new NoSuchMethodException("missing userActivity");
            }
        }

        @Override
        public void userActivity(int flags) throws ReflectiveOperationException {
            userActivityCalls++;
            lastFlags = flags;
            if (failUserActivity) {
                throw new ReflectiveOperationException("userActivity denied");
            }
        }

        @Override
        public void wakeUp() throws ReflectiveOperationException {
            wakeUpCalls++;
            if (failWakeUp) {
                throw new ReflectiveOperationException("wakeUp denied");
            }
            if (wakeUpTurnsInteractive) {
                interactive = true;
            }
        }

        @Override
        public boolean injectWakeupKey() throws CommandException {
            wakeupKeyCalls++;
            if (failWakeupKey) {
                throw new CommandException(Protocol.E_INJECT_FAILED, "key inject failed");
            }
            if (wakeupKeyTurnsInteractive) {
                interactive = true;
            }
            return true;
        }

        @Override
        public PanelPower panelPower() throws ReflectiveOperationException {
            return PanelPower.resolve(33, false, FakeSurfaceControl.class, Object.class, () -> {
                throw new AssertionError("loader not expected");
            });
        }

        @Override
        public void sleepMs(long ms) {
            now += ms;
        }
    }

    @Test
    public void keepAwakeFlagsDegradeOnPanelOffKeyguardOrPassiveWake() {
        assertEquals(1, SideEffects.userActivityFlags(false));
        assertEquals(0, SideEffects.userActivityFlags(true));
        assertEquals(1, SideEffects.userActivityFlags(false, false, false));
        assertEquals(0, SideEffects.userActivityFlags(false, true, false));
        assertEquals(0, SideEffects.userActivityFlags(false, false, true));
    }

    @Test
    public void setKeepAwakeFailsSynchronouslyWhenProbeFails() throws Exception {
        FakePlatform platform = new FakePlatform();
        platform.failUserActivity = true;
        SideEffects effects = new SideEffects(null, platform, (t, f) -> {}, 60_000, 10, new AutoWakePolicy());
        CommandException error = assertThrows(CommandException.class, () -> effects.setKeepAwake(true));
        assertEquals(Protocol.E_UNSUPPORTED, error.code);
        JSONObject status = effects.keepAwakeStatus();
        assertFalse(status.getBoolean("enabled"));
        assertFalse(status.getBoolean("ok"));
        assertTrue(status.getString("error").contains("userActivity denied"));
        effects.restoreAll();
    }

    @Test
    public void setKeepAwakeUsesNormalFlagsWhenKeyguardLocked() throws Exception {
        FakePlatform platform = new FakePlatform();
        platform.keyguardLocked = true;
        SideEffects effects = new SideEffects(null, platform, (t, f) -> {}, 60_000, 10, new AutoWakePolicy());
        effects.setKeepAwake(true);
        assertEquals(0, platform.lastFlags);
        JSONObject status = effects.keepAwakeStatus();
        assertTrue(status.getBoolean("enabled"));
        assertTrue(status.getBoolean("ok"));
        assertEquals(0, status.getInt("flags"));
        effects.restoreAll();
    }

    @Test
    public void wakeUsesPowerManagerFirstAndFallsBackToKeycodeWakeup() throws Exception {
        FakePlatform platform = new FakePlatform();
        List<JSONObject> events = new ArrayList<>();
        SideEffects effects = new SideEffects(null, platform, (t, f) -> {
            if ("device_wake".equals(t)) {
                events.add(f);
            }
        }, 60_000, 10, new AutoWakePolicy());

        platform.interactive = false;
        JSONObject first = effects.wake("send_input", 1000);
        assertTrue(first.getBoolean("interactive"));
        assertTrue(first.getBoolean("woke"));
        assertEquals("power_manager", first.getString("method"));
        assertEquals(1, platform.wakeUpCalls);
        assertEquals(0, platform.wakeupKeyCalls);
        assertEquals(1, events.size());
        assertEquals("power_manager", events.get(0).getString("method"));

        // 冷却后模拟 wakeUp 失败回退 KEYCODE_WAKEUP
        platform.now += 3000;
        platform.interactive = false;
        platform.failWakeUp = true;
        JSONObject second = effects.wake("capture_frame", 1000);
        assertTrue(second.getBoolean("interactive"));
        assertTrue(second.getBoolean("woke"));
        assertEquals("keycode_wakeup", second.getString("method"));
        assertEquals(2, platform.wakeUpCalls);
        assertEquals(1, platform.wakeupKeyCalls);
        assertEquals(2, events.size());
        assertEquals("keycode_wakeup", events.get(1).getString("method"));

        // 已经亮屏时直接返回不增加计数、不发 device_wake 事件
        JSONObject alreadyAwake = effects.wake("check", 1000);
        assertTrue(alreadyAwake.getBoolean("interactive"));
        assertFalse(alreadyAwake.getBoolean("woke"));
        assertEquals("already_awake", alreadyAwake.getString("method"));
        assertEquals(2, events.size());
        effects.restoreAll();
    }

    @Test
    public void wakeCooldownAndConsecutiveFailureCircuitBreaker() throws Exception {
        FakePlatform platform = new FakePlatform();
        platform.wakeUpTurnsInteractive = false;
        List<JSONObject> events = new ArrayList<>();
        SideEffects effects = new SideEffects(null, platform, (t, f) -> events.add(f),
                60_000, 50, new AutoWakePolicy(2000, 3, 60_000, 10));

        platform.interactive = false;
        JSONObject attempt1 = effects.wake("test", 150);
        assertFalse(attempt1.getBoolean("interactive"));
        assertFalse(attempt1.getBoolean("tripped"));

        // 冷却期内不再尝试唤醒
        JSONObject throttled = effects.wake("test", 150);
        assertTrue(throttled.optBoolean("throttled"));
        assertEquals(1, platform.wakeUpCalls);

        platform.now += 2500;
        JSONObject attempt2 = effects.wake("test", 150);
        assertFalse(attempt2.getBoolean("tripped"));

        platform.now += 2500;
        JSONObject attempt3 = effects.wake("test", 150);
        assertTrue(attempt3.getBoolean("tripped"));
        assertEquals(AutoWakePolicy.REASON_CONSECUTIVE_FAILURES, attempt3.getString("trip_reason"));

        // 熔断后不再调用 wakeUp
        platform.now += 5000;
        JSONObject afterTrip = effects.wake("test", 150);
        assertTrue(afterTrip.getBoolean("tripped"));
        assertEquals(3, platform.wakeUpCalls);
        assertTrue(effects.keepAwakeStatus().getBoolean("wake_tripped"));
        effects.restoreAll();
    }

    @Test
    public void wakeSlidingWindowCircuitBreakerStopsInfiniteRelockLoop() throws Exception {
        FakePlatform platform = new FakePlatform();
        List<JSONObject> events = new ArrayList<>();
        SideEffects effects = new SideEffects(null, platform, (t, f) -> events.add(f),
                60_000, 10, new AutoWakePolicy(2000, 3, 60_000, 5));

        for (int i = 0; i < 5; i++) {
            platform.interactive = false;
            JSONObject res = effects.wake("loop", 200);
            assertTrue(res.getBoolean("interactive"));
            assertFalse(res.getBoolean("tripped"));
            platform.now += 3000;
        }
        platform.interactive = false;
        JSONObject tripped = effects.wake("loop", 200);
        assertFalse(tripped.getBoolean("interactive"));
        assertTrue(tripped.getBoolean("tripped"));
        assertEquals(AutoWakePolicy.REASON_WINDOW_LIMIT, tripped.getString("trip_reason"));
        assertEquals(5, platform.wakeUpCalls);
        assertEquals(6, events.size());
        assertTrue(events.get(5).getBoolean("tripped"));
        effects.restoreAll();
    }

    @Test
    public void wakeReappliesPanelOffAndHonestyDegradesOnFailure() throws Exception {
        FakeSurfaceControl.failOff = false;
        FakeSurfaceControl.modes.clear();
        FakePlatform platform = new FakePlatform();
        List<JSONObject> events = new ArrayList<>();
        SideEffects effects = new SideEffects(null, platform, (t, f) -> events.add(f),
                60_000, 10, new AutoWakePolicy());
        effects.setPanelStateForTest(platform.panelPower(), true);

        platform.interactive = false;
        JSONObject ok = effects.wake("panel", 500);
        assertTrue(ok.getBoolean("interactive"));
        assertTrue(ok.getBoolean("panel_reapplied"));
        assertTrue(ok.getBoolean("panel_off"));
        assertTrue(effects.panelOff());
        assertEquals(List.of(0), FakeSurfaceControl.modes);

        // 重关面板失败时诚实降级为 panel_off=false 并回滚到亮屏状态
        FakeSurfaceControl.failOff = true;
        platform.now += 3000;
        platform.interactive = false;
        JSONObject degraded = effects.wake("panel", 500);
        assertTrue(degraded.getBoolean("interactive"));
        assertFalse(degraded.getBoolean("panel_reapplied"));
        assertFalse(degraded.getBoolean("panel_off"));
        assertFalse(effects.panelOff());
        assertEquals(List.of(0, 2), FakeSurfaceControl.modes);
        assertFalse(events.get(1).getBoolean("panel_reapplied"));
        assertFalse(events.get(1).getBoolean("panel_off"));
        effects.restoreAll();
    }

    @Test
    public void stopAutoWakeAndRestoreAllBlockFurtherWakes() throws Exception {
        FakePlatform platform = new FakePlatform();
        SideEffects effects = new SideEffects(null, platform, (t, f) -> {},
                60_000, 10, new AutoWakePolicy());
        effects.setKeepAwake(true);
        effects.stopAutoWake();
        platform.interactive = false;
        assertEquals(Protocol.E_INTERNAL, assertThrows(CommandException.class, () -> effects.wake("late", 500)).code);
        assertEquals(0, platform.wakeUpCalls);
        effects.restoreAll();
    }

    @Test
    public void cleanupChannelDistinguishesReadyTimeoutReplyTimeoutAndEof() throws Exception {
        InetAddress loopback = InetAddress.getByAddress(new byte[]{127, 0, 0, 1});

        // 1. 首次 READY 后正常完成两次交换（第二次不再等待 READY）
        try (ServerSocket listener = new ServerSocket(0, 1, loopback);
             Socket parent = new Socket(loopback, listener.getLocalPort());
             Socket child = listener.accept();
             SideEffects.CleanupChannel channel = new SideEffects.CleanupChannel(
                     parent.getOutputStream(), parent.getInputStream(), 500)) {
            Thread responder = new Thread(() -> {
                try (BufferedReader reader = new BufferedReader(
                        new InputStreamReader(child.getInputStream(), StandardCharsets.UTF_8));
                     PrintWriter writer = new PrintWriter(child.getOutputStream(), true)) {
                    writer.println(Cleanup.READY);
                    String first = reader.readLine();
                    writer.println(Cleanup.OK + first + " allow");
                    String second = reader.readLine();
                    writer.println(Cleanup.FAILED + second + " op denied");
                } catch (IOException ignored) {
                    // 套接字关闭
                }
            });
            responder.setDaemon(true);
            responder.start();
            assertEquals("allow", channel.exchange("mute com.miHoYo.hkrpg", 500));
            CommandException rejected = assertThrows(CommandException.class,
                    () -> channel.exchange("restore_audio com.miHoYo.hkrpg", 500));
            assertEquals(Protocol.E_UNSUPPORTED, rejected.code);
            assertEquals("op denied", rejected.getMessage());
            responder.join(500);
        }

        // 2. 等待子进程 READY 超时不发送命令并明确指出 ready 阶段
        try (ServerSocket listener = new ServerSocket(0, 1, loopback);
             Socket parent = new Socket(loopback, listener.getLocalPort());
             Socket child = listener.accept();
             SideEffects.CleanupChannel channel = new SideEffects.CleanupChannel(
                     parent.getOutputStream(), parent.getInputStream(), 60)) {
            IOException error = assertThrows(IOException.class,
                    () -> channel.exchange("mute com.miHoYo.hkrpg", 500));
            assertTrue(error.getMessage(), error.getMessage().contains("ready timed out after 60 ms"));
            assertEquals(0, child.getInputStream().available());
        }

        // 3. 子进程就绪后命令应答超时，明确指出 reply(mute) 阶段
        try (ServerSocket listener = new ServerSocket(0, 1, loopback);
             Socket parent = new Socket(loopback, listener.getLocalPort());
             Socket child = listener.accept();
             SideEffects.CleanupChannel channel = new SideEffects.CleanupChannel(
                     parent.getOutputStream(), parent.getInputStream(), 500)) {
            PrintWriter writer = new PrintWriter(child.getOutputStream(), true);
            writer.println(Cleanup.READY);
            IOException error = assertThrows(IOException.class,
                    () -> channel.exchange("mute com.miHoYo.hkrpg", 60));
            assertTrue(error.getMessage(), error.getMessage().contains("reply(mute) timed out after 60 ms"));
            BufferedReader childReader = new BufferedReader(
                    new InputStreamReader(child.getInputStream(), StandardCharsets.UTF_8));
            assertEquals("mute com.miHoYo.hkrpg", childReader.readLine());
        }

        // 4. 子进程提前 EOF，错误保留 EOF 诊断
        try (ServerSocket listener = new ServerSocket(0, 1, loopback);
             Socket parent = new Socket(loopback, listener.getLocalPort());
             Socket child = listener.accept();
             SideEffects.CleanupChannel channel = new SideEffects.CleanupChannel(
                     parent.getOutputStream(), parent.getInputStream(), 500)) {
            child.shutdownOutput();
            IOException error = assertThrows(IOException.class,
                    () -> channel.exchange("mute com.miHoYo.hkrpg", 500));
            assertTrue(error.getMessage(), error.getMessage().contains("EOF"));
            assertEquals(0, child.getInputStream().available());
        }
    }
}
