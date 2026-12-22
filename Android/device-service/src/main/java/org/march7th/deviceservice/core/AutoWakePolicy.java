package org.march7th.deviceservice.core;

import java.util.ArrayDeque;
import java.util.Deque;

/**
 * 自动唤醒的冷却、滑窗限流与连续失败熔断状态机（纯 Java，便于 JVM 单元测试）。
 *
 * 调用方在持锁状态读取/更新本对象，不在此类内执行任何阻塞 I/O。
 */
final class AutoWakePolicy {
    static final long DEFAULT_COOLDOWN_MS = 2000L;
    static final int DEFAULT_MAX_CONSECUTIVE_FAILURES = 3;
    static final long DEFAULT_WINDOW_MS = 60_000L;
    static final int DEFAULT_MAX_WAKES_IN_WINDOW = 5;

    static final String REASON_CONSECUTIVE_FAILURES = "consecutive_wake_failures";
    static final String REASON_WINDOW_LIMIT = "too_many_wakes_in_window";

    enum Decision {
        ALLOW,
        COOLDOWN,
        TRIPPED,
        JUST_TRIPPED
    }

    private final long cooldownMs;
    private final int maxConsecutiveFailures;
    private final long windowMs;
    private final int maxWakesInWindow;

    private final Deque<Long> wakeTimestamps = new ArrayDeque<>();
    private long lastAttemptMs = -1L;
    private int consecutiveFailures;
    private int totalAttempts;
    private boolean passiveWakeOccurred;
    private boolean tripped;
    private String tripReason;

    AutoWakePolicy() {
        this(DEFAULT_COOLDOWN_MS, DEFAULT_MAX_CONSECUTIVE_FAILURES, DEFAULT_WINDOW_MS, DEFAULT_MAX_WAKES_IN_WINDOW);
    }

    AutoWakePolicy(long cooldownMs, int maxConsecutiveFailures, long windowMs, int maxWakesInWindow) {
        this.cooldownMs = cooldownMs;
        this.maxConsecutiveFailures = maxConsecutiveFailures;
        this.windowMs = windowMs;
        this.maxWakesInWindow = maxWakesInWindow;
    }

    /**
     * 检查是否允许在 nowMs 发起一次唤醒。若允许则立即登记本次尝试（推进冷却与滑窗计数）。
     */
    Decision tryAcquire(long nowMs) {
        if (tripped) {
            return Decision.TRIPPED;
        }
        if (lastAttemptMs >= 0 && nowMs - lastAttemptMs < cooldownMs) {
            return Decision.COOLDOWN;
        }
        pruneWindow(nowMs);
        if (wakeTimestamps.size() >= maxWakesInWindow) {
            tripped = true;
            tripReason = REASON_WINDOW_LIMIT;
            return Decision.JUST_TRIPPED;
        }
        lastAttemptMs = nowMs;
        wakeTimestamps.addLast(nowMs);
        totalAttempts++;
        passiveWakeOccurred = true;
        return Decision.ALLOW;
    }

    /** 仅查询当前是否处于冷却中（不修改状态），用于后台异步唤醒去抖。 */
    boolean isInCooldown(long nowMs) {
        return lastAttemptMs >= 0 && nowMs - lastAttemptMs < cooldownMs;
    }

    /** 记录本次唤醒尝试的结果，返回本次是否新触发了熔断。 */
    boolean recordOutcome(boolean interactiveAfter) {
        if (interactiveAfter) {
            consecutiveFailures = 0;
            return false;
        }
        consecutiveFailures++;
        if (!tripped && consecutiveFailures >= maxConsecutiveFailures) {
            tripped = true;
            tripReason = REASON_CONSECUTIVE_FAILURES;
            return true;
        }
        return false;
    }

    boolean isTripped() {
        return tripped;
    }

    String tripReason() {
        return tripReason;
    }

    int totalAttempts() {
        return totalAttempts;
    }

    int consecutiveFailures() {
        return consecutiveFailures;
    }

    boolean passiveWakeOccurred() {
        return passiveWakeOccurred;
    }

    void reset() {
        wakeTimestamps.clear();
        lastAttemptMs = -1L;
        consecutiveFailures = 0;
        totalAttempts = 0;
        passiveWakeOccurred = false;
        tripped = false;
        tripReason = null;
    }

    private void pruneWindow(long nowMs) {
        long cutoff = nowMs - windowMs;
        while (!wakeTimestamps.isEmpty() && wakeTimestamps.peekFirst() <= cutoff) {
            wakeTimestamps.removeFirst();
        }
    }
}
