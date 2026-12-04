package org.march7th.deviceservice.core;

import org.json.JSONException;
import org.json.JSONObject;
import java.util.function.BooleanSupplier;

/** 退出弹窗的取消操作：同一轮至多三次，同一次取消请求不能重放。 */
final class SdkExitRecovery {
    interface Host {
        long now();
        String problem() throws Exception;
        /** 在输入锁内、真正发送 DOWN 前调用 allowed。 */
        boolean tap(BooleanSupplier allowed) throws Exception;
    }

    private String episode;
    private long deadline;
    private long lastAttempt = -1;
    private long lastSent = -2000;
    private int attempts;

    synchronized JSONObject cancel(String key, long attempt, long requestedDeadline, Host host) throws JSONException {
        if (!key.equals(episode)) {
            episode = key;
            deadline = Math.min(requestedDeadline, host.now() + 15000);
            attempts = 0;
            lastAttempt = -1;
            lastSent = -2000;
        }
        deadline = Math.min(deadline, requestedDeadline);
        JSONObject out = new JSONObject().put("attempted", false).put("delivered", false);
        if (attempts >= 3) return out.put("status", "exhausted");
        if (attempt <= lastAttempt) return out.put("status", "attempt_already_used");
        if (host.now() - lastSent < 1000) return out.put("status", "waiting");
        String[] blocked = {null};
        BooleanSupplier allowed = () -> {
            try {
                if (Thread.currentThread().isInterrupted()) blocked[0] = "stopped";
                else if (host.now() >= deadline) blocked[0] = "deadline";
                else blocked[0] = host.problem();
                if (blocked[0] == null && host.now() >= deadline) blocked[0] = "deadline";
                if (blocked[0] != null) return false;
                attempts++;
                lastAttempt = attempt;
                lastSent = host.now();
                out.put("attempted", true);
                return true;
            } catch (Exception error) {
                if (error instanceof InterruptedException) Thread.currentThread().interrupt();
                blocked[0] = "unavailable";
                return false;
            }
        };
        try {
            boolean delivered = host.tap(allowed);
            return out.put("delivered", delivered).put("status", out.optBoolean("attempted") ? "requested"
                    : blocked[0] == null ? "active_gesture" : blocked[0]);
        } catch (Exception error) {
            if (error instanceof InterruptedException) Thread.currentThread().interrupt();
            return out.put("status", out.optBoolean("attempted") ? "requested" : "unavailable")
                    .put("error", Logger.describe(error));
        }
    }
}
