package org.march7th.deviceservice.core;

import org.junit.Test;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

public class AutoWakePolicyTest {
    @Test
    public void enforcesCooldownBetweenAttempts() {
        AutoWakePolicy policy = new AutoWakePolicy(2000, 3, 60_000, 5);
        assertEquals(AutoWakePolicy.Decision.ALLOW, policy.tryAcquire(10_000));
        assertTrue(policy.isInCooldown(11_500));
        assertEquals(AutoWakePolicy.Decision.COOLDOWN, policy.tryAcquire(11_500));
        assertFalse(policy.isInCooldown(12_000));
        assertEquals(AutoWakePolicy.Decision.ALLOW, policy.tryAcquire(12_000));
        assertEquals(2, policy.totalAttempts());
    }

    @Test
    public void tripsAfterConsecutiveFailuresAndResetsOnSuccess() {
        AutoWakePolicy policy = new AutoWakePolicy(1000, 3, 60_000, 10);
        assertEquals(AutoWakePolicy.Decision.ALLOW, policy.tryAcquire(1000));
        assertFalse(policy.recordOutcome(false));
        assertEquals(AutoWakePolicy.Decision.ALLOW, policy.tryAcquire(3000));
        assertFalse(policy.recordOutcome(true));
        assertEquals(0, policy.consecutiveFailures());

        for (int i = 0; i < 2; i++) {
            assertEquals(AutoWakePolicy.Decision.ALLOW, policy.tryAcquire(5000 + i * 2000L));
            assertFalse(policy.recordOutcome(false));
        }
        assertEquals(AutoWakePolicy.Decision.ALLOW, policy.tryAcquire(9000));
        assertTrue(policy.recordOutcome(false));
        assertTrue(policy.isTripped());
        assertEquals(AutoWakePolicy.REASON_CONSECUTIVE_FAILURES, policy.tripReason());
        assertEquals(AutoWakePolicy.Decision.TRIPPED, policy.tryAcquire(20_000));
    }

    @Test
    public void tripsWhenSlidingWindowLimitExceeded() {
        AutoWakePolicy policy = new AutoWakePolicy(2000, 3, 60_000, 5);
        long t = 10_000;
        for (int i = 0; i < 5; i++) {
            assertEquals(AutoWakePolicy.Decision.ALLOW, policy.tryAcquire(t));
            assertFalse(policy.recordOutcome(true));
            t += 5000;
        }
        assertFalse(policy.isTripped());
        assertEquals(AutoWakePolicy.Decision.JUST_TRIPPED, policy.tryAcquire(t));
        assertTrue(policy.isTripped());
        assertEquals(AutoWakePolicy.REASON_WINDOW_LIMIT, policy.tripReason());
        assertEquals(AutoWakePolicy.Decision.TRIPPED, policy.tryAcquire(t + 5000));
    }

    @Test
    public void prunesExpiredWindowEntriesAndResetClearsState() {
        AutoWakePolicy policy = new AutoWakePolicy(2000, 3, 60_000, 2);
        assertEquals(AutoWakePolicy.Decision.ALLOW, policy.tryAcquire(10_000));
        policy.recordOutcome(true);
        assertEquals(AutoWakePolicy.Decision.ALLOW, policy.tryAcquire(20_000));
        policy.recordOutcome(true);
        // 超过 60s 窗口后旧记录滑出，允许继续唤醒
        assertEquals(AutoWakePolicy.Decision.ALLOW, policy.tryAcquire(70_000));
        policy.recordOutcome(true);

        policy.reset();
        assertFalse(policy.isTripped());
        assertNull(policy.tripReason());
        assertEquals(0, policy.totalAttempts());
        assertFalse(policy.passiveWakeOccurred());
    }
}
