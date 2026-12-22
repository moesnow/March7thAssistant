package org.march7th.deviceservice.core;

import android.os.SystemClock;
import android.view.KeyEvent;

import org.json.JSONException;
import org.json.JSONObject;
import org.march7th.deviceservice.Cleanup;
import org.march7th.deviceservice.protocol.Protocol;

import java.io.BufferedReader;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/**
 * 管理实体面板的电源状态、系统保活/自动唤醒和游戏静音。
 *
 * 服务正常退出时在这里恢复。进程被强杀时没有机会执行任何代码，所以第一次产生改动时会另起一个
 * {@link Cleanup} 子进程，父进程一消失它就把记下来的改动恢复掉。
 */
final class SideEffects {
    private static final long KEEP_AWAKE_INTERVAL_MS = 2500;
    private static final int DEFAULT_WAKE_TIMEOUT_MS = 3000;
    private static final long WAKE_POLL_INTERVAL_MS = 100;
    // PowerManager.USER_ACTIVITY_FLAG_NO_CHANGE_LIGHTS 是隐藏常量。
    private static final int USER_ACTIVITY_FLAG_NO_CHANGE_LIGHTS = 1;
    private static final long CLEANUP_READY_TIMEOUT_MS = 3000;
    private static final long CLEANUP_ACK_TIMEOUT_MS = 2000;
    private static final long CLEANUP_MUTE_TIMEOUT_MS = 5000;

    interface EventListener {
        void emit(String type, JSONObject fields);
    }

    interface Platform {
        long elapsedMs();
        boolean interactive() throws ReflectiveOperationException;
        boolean keyguardLocked() throws ReflectiveOperationException;
        void prepareUserActivity() throws ReflectiveOperationException;
        void userActivity(int flags) throws ReflectiveOperationException;
        void wakeUp() throws ReflectiveOperationException;
        boolean injectWakeupKey() throws CommandException;
        PanelPower panelPower() throws ReflectiveOperationException;
        void sleepMs(long ms) throws InterruptedException;
    }

    private static final class AndroidPlatform implements Platform {
        private final InputInjector injector;

        AndroidPlatform(InputInjector injector) {
            this.injector = injector;
        }

        @Override
        public long elapsedMs() {
            return SystemClock.elapsedRealtime();
        }

        @Override
        public boolean interactive() throws ReflectiveOperationException {
            return SystemApis.interactive();
        }

        @Override
        public boolean keyguardLocked() throws ReflectiveOperationException {
            return SystemApis.keyguardLocked();
        }

        @Override
        public void prepareUserActivity() throws ReflectiveOperationException {
            SystemApis.prepareUserActivity();
        }

        @Override
        public void userActivity(int flags) throws ReflectiveOperationException {
            SystemApis.userActivity(flags);
        }

        @Override
        public void wakeUp() throws ReflectiveOperationException {
            SystemApis.wakeUp();
        }

        @Override
        public boolean injectWakeupKey() throws CommandException {
            return injector.key(PowerControl.DEFAULT_DISPLAY, KeyEvent.KEYCODE_WAKEUP, null);
        }

        @Override
        public PanelPower panelPower() throws ReflectiveOperationException {
            return SystemApis.panelPower();
        }

        @Override
        public void sleepMs(long ms) throws InterruptedException {
            Thread.sleep(ms);
        }
    }

    private final String cleanupJarPath;
    private final Platform platform;
    private final EventListener eventListener;
    private final long keepAwakeIntervalMs;
    private final long wakePollIntervalMs;
    private final AutoWakePolicy wakePolicy;
    // 锁顺序：wakeLock -> this -> wakeSignal；不得在持有 this 时调用 wakeLock、InputInjector 或阻塞 I/O。
    private final Object wakeLock = new Object();
    private final Object wakeSignal = new Object();

    private boolean panelOff;
    private boolean panelRestorePending;
    private PanelPower panelPower;
    private boolean keepAwakeRequested;
    private Thread keepAwake;
    private boolean keepAwakeOk;
    private long keepAwakeLastOkMs = -1L;
    private String keepAwakeError;
    private int lastUserActivityFlags = USER_ACTIVITY_FLAG_NO_CHANGE_LIGHTS;
    private String pendingWakeTrigger;
    private boolean wakeInProgress;
    private final Set<String> muted = new LinkedHashSet<>();
    private CleanupChannel cleanup;
    private boolean cleanupUnavailable;
    private volatile boolean shuttingDown;
    private volatile boolean closed;

    SideEffects(String cleanupJarPath, InputInjector injector, EventListener eventListener) {
        this(cleanupJarPath, new AndroidPlatform(injector), eventListener,
                KEEP_AWAKE_INTERVAL_MS, WAKE_POLL_INTERVAL_MS, new AutoWakePolicy());
    }

    SideEffects(String cleanupJarPath, Platform platform, EventListener eventListener,
                long keepAwakeIntervalMs, long wakePollIntervalMs, AutoWakePolicy wakePolicy) {
        this.cleanupJarPath = cleanupJarPath;
        this.platform = platform;
        this.eventListener = eventListener;
        this.keepAwakeIntervalMs = keepAwakeIntervalMs;
        this.wakePollIntervalMs = wakePollIntervalMs;
        this.wakePolicy = wakePolicy;
    }

    synchronized boolean panelOff() {
        return panelOff;
    }

    synchronized List<String> mutedPackages() {
        return new ArrayList<>(muted);
    }

    synchronized JSONObject keepAwakeStatus() throws JSONException {
        JSONObject status = new JSONObject();
        status.put("enabled", panelOff || keepAwakeRequested);
        status.put("ok", keepAwakeOk);
        status.put("last_ok_ms", keepAwakeLastOkMs);
        status.put("error", keepAwakeError == null ? JSONObject.NULL : keepAwakeError);
        status.put("flags", lastUserActivityFlags);
        status.put("wake_attempts", wakePolicy.totalAttempts());
        status.put("wake_tripped", wakePolicy.isTripped());
        status.put("wake_trip_reason", wakePolicy.tripReason() == null ? JSONObject.NULL : wakePolicy.tripReason());
        return status;
    }

    /** 仅用于单元测试设置模拟面板状态。 */
    synchronized void setPanelStateForTest(PanelPower power, boolean off) {
        this.panelPower = power;
        this.panelOff = off;
        this.panelRestorePending = off;
        updateKeepAwake();
    }

    /**
     * 开关实体面板。关闭期间系统保持唤醒：每隔几秒重置一次息屏计时，
     * 因为系统一旦休眠，虚拟屏里的游戏就收不到触摸了。
     */
    synchronized void setPanel(boolean on) throws CommandException {
        requireOpen();
        if (on ? !panelRestorePending : panelOff) {
            return;
        }
        if (panelPower == null) {
            try {
                // 探测不支持时还没动过任何面板，可以直接保持亮屏继续。
                panelPower = platform.panelPower();
            } catch (ReflectiveOperationException | RuntimeException | LinkageError e) {
                throw new CommandException(Protocol.E_UNSUPPORTED, "cannot prepare panel power: " + Logger.describe(e));
            }
        }
        if (!on) {
            // 先让子进程记下来，再动面板，这样任何时候被杀都能恢复
            registerCleanup("panel 1");
            panelRestorePending = true;
        }
        try {
            panelPower.set(on);
        } catch (ReflectiveOperationException | RuntimeException | LinkageError e) {
            if (!on) {
                // 有多个物理面板时，系统调用可能在部分面板已经关掉之后失败。
                try {
                    setPanel(true);
                } catch (CommandException restoreError) {
                    Logger.w("cannot roll back panel power: " + restoreError.getMessage());
                }
            }
            // 不能把恢复未确认伪装成“不支持并保持亮屏”。
            String code = panelRestorePending ? Protocol.E_INTERNAL : Protocol.E_UNSUPPORTED;
            throw new CommandException(code, "cannot switch the panel: " + Logger.describe(e));
        }
        panelOff = !on;
        if (on) {
            panelRestorePending = false;
            forgetCleanup("panel 0");
        }
        updateKeepAwake();
        Logger.i("panel power " + (on ? "restored" : "off, keeping the system awake"));
    }

    void setKeepAwake(boolean on) throws CommandException {
        if (!on) {
            synchronized (this) {
                requireOpen();
                keepAwakeRequested = false;
                updateKeepAwake();
                if (!panelOff) {
                    pendingWakeTrigger = null;
                    wakePolicy.reset();
                    keepAwakeOk = false;
                    keepAwakeError = null;
                }
            }
            return;
        }

        boolean currentPanelOff;
        boolean hadPassiveWake;
        synchronized (this) {
            requireOpen();
            if (shuttingDown) {
                throw new CommandException(Protocol.E_INTERNAL, "service is closing");
            }
            currentPanelOff = panelOff;
            hadPassiveWake = wakePolicy.passiveWakeOccurred();
        }

        try {
            platform.prepareUserActivity();
            if (platform.interactive()) {
                boolean locked = safeKeyguardLocked();
                int flags = userActivityFlags(currentPanelOff, locked, hadPassiveWake);
                platform.userActivity(flags);
                long now = platform.elapsedMs();
                synchronized (this) {
                    requireOpen();
                    if (shuttingDown) {
                        throw new CommandException(Protocol.E_INTERNAL, "service is closing");
                    }
                    keepAwakeOk = true;
                    keepAwakeLastOkMs = now;
                    keepAwakeError = null;
                    lastUserActivityFlags = flags;
                    keepAwakeRequested = true;
                    updateKeepAwake();
                }
            } else {
                synchronized (this) {
                    requireOpen();
                    if (shuttingDown) {
                        throw new CommandException(Protocol.E_INTERNAL, "service is closing");
                    }
                    keepAwakeError = null;
                    keepAwakeRequested = true;
                    updateKeepAwake();
                }
            }
        } catch (ReflectiveOperationException | RuntimeException e) {
            String message = Logger.describe(e);
            synchronized (this) {
                keepAwakeOk = false;
                keepAwakeError = message;
            }
            throw new CommandException(Protocol.E_UNSUPPORTED, "cannot reset the screen-off timer: " + message);
        }
    }

    /** 收到 shutdown 或进入 close 时立即停用保活和自动唤醒，防止收尾期间再点亮屏幕。 */
    void stopAutoWake() {
        synchronized (this) {
            shuttingDown = true;
            keepAwakeRequested = false;
            pendingWakeTrigger = null;
            stopKeepAwake();
        }
    }

    /**
     * 看门狗检测到设备休眠时触发非阻塞异步唤醒。
     * 绝不在此方法内执行唤醒 I/O 或等待，避免阻塞看门狗线程。
     */
    void requestAutoWake(String trigger) {
        long now = platform.elapsedMs();
        boolean notify = false;
        synchronized (this) {
            if (closed || shuttingDown || !(keepAwakeRequested || panelOff)
                    || wakePolicy.isTripped() || wakeInProgress || wakePolicy.isInCooldown(now)) {
                return;
            }
            pendingWakeTrigger = trigger;
            notify = true;
        }
        if (notify) {
            synchronized (wakeSignal) {
                wakeSignal.notifyAll();
            }
        }
    }

    /** 客户端显式调用 wake 命令的入口：复用同一套冷却、锁、面板重关和熔断状态。 */
    JSONObject wake(String reason, int timeoutMs) throws CommandException, JSONException {
        String trigger = (reason == null || reason.isEmpty()) ? "client" : "client:" + reason;
        return wakeInternal(trigger, timeoutMs, false);
    }

    private JSONObject wakeInternal(String trigger, int timeoutMs, boolean requireAutoWakeActive)
            throws CommandException, JSONException {
        synchronized (wakeLock) {
            synchronized (this) {
                if (closed || shuttingDown) {
                    if (!requireAutoWakeActive) {
                        throw new CommandException(Protocol.E_INTERNAL, "service is closing");
                    }
                    return wakeResult(false, false, false, "none", panelOff, null,
                            wakePolicy.isTripped(), wakePolicy.tripReason(), false, "service is closing");
                }
                if (requireAutoWakeActive && !(keepAwakeRequested || panelOff)) {
                    return wakeResult(false, false, false, "none", panelOff, null,
                            wakePolicy.isTripped(), wakePolicy.tripReason(), false, null);
                }
            }

            boolean currentlyInteractive;
            try {
                currentlyInteractive = platform.interactive();
            } catch (ReflectiveOperationException | RuntimeException e) {
                String error = Logger.describe(e);
                boolean locked = safeKeyguardLocked();
                synchronized (this) {
                    return wakeResult(false, locked, false, "none", panelOff, null,
                            wakePolicy.isTripped(), wakePolicy.tripReason(), false, error);
                }
            }
            if (currentlyInteractive) {
                boolean locked = safeKeyguardLocked();
                synchronized (this) {
                    return wakeResult(true, locked, false, "already_awake", panelOff, null,
                            wakePolicy.isTripped(), wakePolicy.tripReason(), false, null);
                }
            }

            AutoWakePolicy.Decision decision;
            int attempt;
            String tripReason;
            boolean currentPanelOff;
            synchronized (this) {
                if (closed || shuttingDown || (requireAutoWakeActive && !(keepAwakeRequested || panelOff))) {
                    if (!requireAutoWakeActive && (closed || shuttingDown)) {
                        throw new CommandException(Protocol.E_INTERNAL, "service is closing");
                    }
                    return wakeResult(false, false, false, "none", panelOff, null,
                            wakePolicy.isTripped(), wakePolicy.tripReason(), false, "service is closing");
                }
                decision = wakePolicy.tryAcquire(platform.elapsedMs());
                attempt = wakePolicy.totalAttempts();
                tripReason = wakePolicy.tripReason();
                currentPanelOff = panelOff;
                if (decision == AutoWakePolicy.Decision.ALLOW) {
                    wakeInProgress = true;
                }
            }

            if (decision == AutoWakePolicy.Decision.COOLDOWN) {
                return wakeResult(false, safeKeyguardLocked(), false, "none", currentPanelOff, null,
                        false, null, true, null);
            }
            if (decision == AutoWakePolicy.Decision.TRIPPED) {
                return wakeResult(false, safeKeyguardLocked(), false, "none", currentPanelOff, null,
                        true, tripReason, false, "auto_wake tripped: " + tripReason);
            }
            if (decision == AutoWakePolicy.Decision.JUST_TRIPPED) {
                boolean locked = safeKeyguardLocked();
                String err = "auto_wake tripped: " + tripReason;
                emitWakeEvent(trigger, "none", attempt, false, locked, null, currentPanelOff, true, tripReason, err);
                return wakeResult(false, locked, false, "none", currentPanelOff, null,
                        true, tripReason, false, err);
            }

            String method = "power_manager";
            String error = null;
            boolean interactiveAfter = false;
            boolean keyguardAfter = false;
            Boolean panelReapplied = null;
            boolean panelOffAfter;
            boolean trippedAfter;
            String tripReasonAfter;
            try {
                boolean dispatched = false;
                try {
                    platform.wakeUp();
                    dispatched = true;
                } catch (ReflectiveOperationException | RuntimeException wakeErr) {
                    Logger.w("IPowerManager.wakeUp failed, falling back to KEYCODE_WAKEUP", wakeErr);
                    method = "keycode_wakeup";
                    try {
                        platform.injectWakeupKey();
                        dispatched = true;
                    } catch (CommandException | RuntimeException keyErr) {
                        error = "wakeUp failed (" + Logger.describe(wakeErr)
                                + "); KEYCODE_WAKEUP failed (" + Logger.describe(keyErr) + ")";
                        Logger.w(error);
                    }
                }

                if (dispatched) {
                    long deadline = platform.elapsedMs() + Math.max(100, timeoutMs);
                    while (true) {
                        if (closed || shuttingDown) {
                            break;
                        }
                        try {
                            if (platform.interactive()) {
                                interactiveAfter = true;
                                break;
                            }
                        } catch (ReflectiveOperationException | RuntimeException pollErr) {
                            error = Logger.describe(pollErr);
                            break;
                        }
                        long remaining = deadline - platform.elapsedMs();
                        if (remaining <= 0) {
                            break;
                        }
                        try {
                            platform.sleepMs(Math.min(wakePollIntervalMs, remaining));
                        } catch (InterruptedException ie) {
                            Thread.currentThread().interrupt();
                            error = "interrupted";
                            break;
                        }
                    }
                    if (!interactiveAfter && error == null) {
                        error = "device remained asleep after " + timeoutMs + "ms";
                    }
                }

                keyguardAfter = safeKeyguardLocked();

                if (interactiveAfter) {
                    // 唤醒后立刻以普通活跃标记刷新息屏计时，避免锁屏页几秒后复灭。
                    try {
                        platform.userActivity(0);
                        long now = platform.elapsedMs();
                        synchronized (this) {
                            keepAwakeOk = true;
                            keepAwakeLastOkMs = now;
                            keepAwakeError = null;
                            lastUserActivityFlags = 0;
                        }
                    } catch (ReflectiveOperationException | RuntimeException pokeErr) {
                        Logger.w("post-wake userActivity failed", pokeErr);
                    }

                    // 在同步锁内协调实体面板重关，防止与 restoreAll / setPanel(true) 竞态。
                    synchronized (this) {
                        if (!closed && !shuttingDown && panelOff && panelPower != null) {
                            try {
                                panelPower.set(false);
                                panelReapplied = Boolean.TRUE;
                            } catch (ReflectiveOperationException | RuntimeException | LinkageError panelErr) {
                                Logger.w("cannot reapply panel power off after wake", panelErr);
                                panelReapplied = Boolean.FALSE;
                                panelOff = false;
                                try {
                                    panelPower.set(true);
                                    panelRestorePending = false;
                                    forgetCleanup("panel 0");
                                } catch (ReflectiveOperationException | RuntimeException | LinkageError rollbackErr) {
                                    Logger.w("cannot confirm panel rollback after wake", rollbackErr);
                                }
                                updateKeepAwake();
                            }
                        }
                    }
                }

                synchronized (this) {
                    wakePolicy.recordOutcome(interactiveAfter);
                    trippedAfter = wakePolicy.isTripped();
                    tripReasonAfter = wakePolicy.tripReason();
                    panelOffAfter = panelOff;
                }
            } finally {
                synchronized (this) {
                    wakeInProgress = false;
                }
            }

            emitWakeEvent(trigger, method, attempt, interactiveAfter, keyguardAfter,
                    panelReapplied, panelOffAfter, trippedAfter, tripReasonAfter, error);
            return wakeResult(interactiveAfter, keyguardAfter, interactiveAfter, method,
                    panelOffAfter, panelReapplied, trippedAfter, tripReasonAfter, false, error);
        }
    }

    private void emitWakeEvent(String trigger, String method, int attempt, boolean interactiveAfter,
                               boolean keyguardLocked, Boolean panelReapplied, boolean panelOffAfter,
                               boolean tripped, String tripReason, String error) {
        if (eventListener == null) {
            return;
        }
        try {
            JSONObject fields = new JSONObject();
            fields.put("trigger", trigger);
            fields.put("method", method);
            fields.put("attempt", attempt);
            fields.put("interactive_after", interactiveAfter);
            fields.put("keyguard_locked", keyguardLocked);
            fields.put("panel_off", panelOffAfter);
            if (panelReapplied != null) {
                fields.put("panel_reapplied", panelReapplied);
            }
            fields.put("tripped", tripped);
            if (tripReason != null) {
                fields.put("trip_reason", tripReason);
            }
            if (error != null) {
                fields.put("error", error);
            }
            eventListener.emit("device_wake", fields);
        } catch (JSONException e) {
            Logger.w("cannot build device_wake event", e);
        }
    }

    private static JSONObject wakeResult(boolean interactive, boolean keyguardLocked, boolean woke,
                                         String method, boolean panelOff, Boolean panelReapplied,
                                         boolean tripped, String tripReason, boolean throttled,
                                         String error) throws JSONException {
        JSONObject out = new JSONObject();
        out.put("interactive", interactive);
        out.put("keyguard_locked", keyguardLocked);
        out.put("woke", woke);
        out.put("method", method);
        out.put("panel_off", panelOff);
        if (panelReapplied != null) {
            out.put("panel_reapplied", panelReapplied);
        }
        out.put("tripped", tripped);
        if (tripReason != null) {
            out.put("trip_reason", tripReason);
        }
        if (throttled) {
            out.put("throttled", true);
        }
        if (error != null) {
            out.put("error", error);
        }
        return out;
    }

    private boolean safeKeyguardLocked() {
        try {
            return platform.keyguardLocked();
        } catch (ReflectiveOperationException | RuntimeException e) {
            return false;
        }
    }

    private void updateKeepAwake() {
        if (!closed && !shuttingDown && (panelOff || keepAwakeRequested)) {
            if (keepAwake == null) {
                keepAwake = new Thread(this::keepAwakeLoop, "m7a-keep-awake");
                keepAwake.setDaemon(true);
                keepAwake.start();
            }
        } else {
            stopKeepAwake();
        }
    }

    private void stopKeepAwake() {
        if (keepAwake != null) {
            keepAwake.interrupt();
            keepAwake = null;
        }
        synchronized (wakeSignal) {
            wakeSignal.notifyAll();
        }
    }

    static int userActivityFlags(boolean panelOff) {
        return userActivityFlags(panelOff, false, false);
    }

    static int userActivityFlags(boolean panelOff, boolean keyguardLocked, boolean passiveWakeOccurred) {
        return (panelOff || keyguardLocked || passiveWakeOccurred) ? 0 : USER_ACTIVITY_FLAG_NO_CHANGE_LIGHTS;
    }

    private void keepAwakeLoop() {
        Thread worker = Thread.currentThread();
        boolean warned = false;
        while (true) {
            boolean currentPanelOff;
            boolean hadPassiveWake;
            String trigger;
            synchronized (this) {
                if (worker != keepAwake || closed || shuttingDown) {
                    return;
                }
                currentPanelOff = panelOff;
                hadPassiveWake = wakePolicy.passiveWakeOccurred();
                trigger = pendingWakeTrigger;
                pendingWakeTrigger = null;
            }

            if (trigger != null) {
                try {
                    wakeInternal(trigger, DEFAULT_WAKE_TIMEOUT_MS, true);
                } catch (CommandException | JSONException | RuntimeException e) {
                    Logger.w("auto wake failed", e);
                }
            } else {
                try {
                    boolean awake = platform.interactive();
                    if (!awake) {
                        wakeInternal("keep_awake_loop", DEFAULT_WAKE_TIMEOUT_MS, true);
                    } else {
                        boolean locked = safeKeyguardLocked();
                        int flags = userActivityFlags(currentPanelOff, locked, hadPassiveWake);
                        platform.userActivity(flags);
                        long now = platform.elapsedMs();
                        synchronized (this) {
                            keepAwakeOk = true;
                            keepAwakeLastOkMs = now;
                            keepAwakeError = null;
                            lastUserActivityFlags = flags;
                        }
                        warned = false;
                    }
                } catch (ReflectiveOperationException | CommandException | JSONException | RuntimeException e) {
                    String message = Logger.describe(e);
                    synchronized (this) {
                        keepAwakeOk = false;
                        keepAwakeError = message;
                    }
                    if (!warned) {
                        warned = true;
                        Logger.w("cannot reset the screen-off timer", e);
                    }
                }
            }

            synchronized (this) {
                if (worker != keepAwake || closed || shuttingDown) {
                    return;
                }
                if (pendingWakeTrigger != null) {
                    continue;
                }
            }
            synchronized (wakeSignal) {
                try {
                    wakeSignal.wait(keepAwakeIntervalMs);
                } catch (InterruptedException e) {
                    return;
                }
            }
        }
    }

    /** 按包名静音或恢复，返回操作前的 AppOps 模式。 */
    synchronized String mute(String packageName, boolean on) throws CommandException {
        requireOpen();
        try {
            String original = exchangeCleanup((on ? "mute " : "restore_audio ") + packageName, CLEANUP_MUTE_TIMEOUT_MS);
            if (on && !"ignore".equals(original)) {
                muted.add(packageName);
            } else {
                muted.remove(packageName);
            }
            return original;
        } catch (IOException | RuntimeException error) {
            markCleanupUnavailable(error);
            // 在途音频操作由同一个子进程做完，再按 EOF 恢复。
            closeCleanupInput();
            throw new CommandException(Protocol.E_CLEANUP_UNAVAILABLE, error.getMessage());
        }
    }

    synchronized void restoreAll() {
        if (closed) {
            return;
        }
        shuttingDown = true;
        keepAwakeRequested = false;
        pendingWakeTrigger = null;
        stopKeepAwake();
        try {
            setPanel(true);
        } catch (CommandException error) {
            Logger.w("cannot restore the panel: " + error.getMessage());
        } finally {
            closed = true;
            stopKeepAwake();
            wakePolicy.reset();
            closeCleanupInput();
            if (cleanup != null) {
                cleanup.waitForExit(CLEANUP_MUTE_TIMEOUT_MS);
            }
            cleanup = null;
        }
    }

    private void closeCleanupInput() {
        if (cleanup != null) {
            cleanup.close();
        }
    }

    private void requireOpen() throws CommandException {
        if (closed) {
            throw new CommandException(Protocol.E_INTERNAL, "service is closing");
        }
    }

    private void registerCleanup(String line) throws CommandException {
        try {
            exchangeCleanup(line, CLEANUP_ACK_TIMEOUT_MS);
        } catch (IOException | RuntimeException e) {
            markCleanupUnavailable(e);
            throw new CommandException(Protocol.E_CLEANUP_UNAVAILABLE, "cannot register cleanup: " + e.getMessage());
        }
    }

    /** 设备已经恢复，撤销子进程里的记录失败不影响恢复结果。 */
    private void forgetCleanup(String line) {
        if (cleanup == null || cleanupUnavailable) {
            return;
        }
        try {
            exchangeCleanup(line, CLEANUP_ACK_TIMEOUT_MS);
        } catch (CommandException | IOException | RuntimeException e) {
            markCleanupUnavailable(e);
        }
    }

    private void markCleanupUnavailable(Exception error) {
        if (!cleanupUnavailable) {
            Logger.w("cleanup process unavailable", error);
            cleanupUnavailable = true;
        }
    }

    private String exchangeCleanup(String line, long timeoutMs) throws IOException, CommandException {
        if (cleanupUnavailable) {
            throw new IOException("cleanup channel is unavailable");
        }
        if (cleanup == null) {
            cleanup = startCleanup();
        }
        return cleanup.exchange(line, timeoutMs);
    }

    private CleanupChannel startCleanup() throws IOException {
        String classpath = cleanupJarPath == null ? System.getenv("CLASSPATH") : cleanupJarPath;
        if (classpath == null || classpath.trim().isEmpty()) {
            throw new IOException("no cleanup jar path");
        }
        List<String> command = new ArrayList<>();
        // 新开一个会话，adb 会话结束时的 SIGHUP 不会把它一起带走
        if (new File("/system/bin/setsid").exists()) {
            command.add("/system/bin/setsid");
        }
        command.add("app_process");
        command.add("/");
        command.add(Cleanup.class.getName());
        command.add(Cleanup.HANDOFF_VERSION);
        ProcessBuilder builder = new ProcessBuilder(command);
        builder.environment().put("CLASSPATH", classpath);
        builder.redirectError(new File("/dev/null"));
        return new CleanupChannel(builder.start());
    }

    static final class CleanupChannel implements AutoCloseable {
        private final Process process;
        private final OutputStream input;
        private final BufferedReader output;
        private final long readyTimeoutMs;
        private boolean ready;

        CleanupChannel(Process process) {
            this(process, process.getOutputStream(), process.getInputStream(), CLEANUP_READY_TIMEOUT_MS);
        }

        CleanupChannel(OutputStream input, InputStream output, long readyTimeoutMs) {
            this(null, input, output, readyTimeoutMs);
        }

        private CleanupChannel(Process process, OutputStream input, InputStream output, long readyTimeoutMs) {
            this.process = process;
            this.input = input;
            this.output = new BufferedReader(new InputStreamReader(output, StandardCharsets.UTF_8));
            this.readyTimeoutMs = readyTimeoutMs;
        }

        String exchange(String line, long timeoutMs) throws IOException, CommandException {
            if (line.length() > 1024) {
                throw new IOException("cleanup record is too long");
            }
            String action = line.split(" ", 2)[0];
            if (!ready) {
                // 持锁前不发送任何恢复记录。迟启动的孤儿子进程只会读到 EOF。
                String banner = awaitStep("ready", readyTimeoutMs, output::readLine);
                if (!Cleanup.READY.equals(banner)) {
                    throw new IOException("cleanup did not acquire the handoff lock ("
                            + (banner == null ? "EOF" : banner) + ")");
                }
                ready = true;
            }
            String reply = awaitStep("reply(" + action + ")", timeoutMs, () -> {
                input.write((line + "\n").getBytes(StandardCharsets.UTF_8));
                input.flush();
                return output.readLine();
            });
            String success = Cleanup.OK + line;
            String failure = Cleanup.FAILED + line + " ";
            if (success.equals(reply)) {
                return "";
            }
            if (reply != null && reply.startsWith(success + " ")) {
                return reply.substring(success.length() + 1);
            }
            if (reply != null && reply.startsWith(failure)) {
                throw new CommandException(Protocol.E_UNSUPPORTED, reply.substring(failure.length()));
            }
            throw new IOException("cleanup did not acknowledge " + action + " ("
                    + (reply == null ? "EOF" : reply) + ")");
        }

        private interface Step {
            String run() throws IOException;
        }

        private String awaitStep(String stage, long timeoutMs, Step step) throws IOException {
            FutureTask<String> task = new FutureTask<>(step::run);
            Thread worker = new Thread(task, "m7a-cleanup-ack");
            worker.setDaemon(true);
            worker.start();
            try {
                return task.get(timeoutMs, TimeUnit.MILLISECONDS);
            } catch (InterruptedException e) {
                task.cancel(true);
                Thread.currentThread().interrupt();
                throw new IOException("cleanup " + stage + " interrupted", e);
            } catch (TimeoutException e) {
                task.cancel(true);
                throw new IOException("cleanup " + stage + " timed out after " + timeoutMs + " ms", e);
            } catch (ExecutionException e) {
                Throwable cause = e.getCause();
                throw new IOException("cleanup " + stage + " failed: " + Logger.describe(cause), cause);
            }
        }

        void waitForExit(long timeoutMs) {
            if (process == null) {
                return;
            }
            try {
                process.waitFor(timeoutMs, TimeUnit.MILLISECONDS);
            } catch (InterruptedException error) {
                Thread.currentThread().interrupt();
            }
        }

        @Override
        public void close() {
            try {
                input.close();
            } catch (IOException ignored) {
                // 子进程已经退出
            }
        }
    }
}
