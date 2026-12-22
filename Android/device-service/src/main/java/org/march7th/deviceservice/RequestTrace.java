package org.march7th.deviceservice;

import org.json.JSONObject;

import java.util.concurrent.TimeUnit;

/**
 * 一条请求在设备端的处理和写回耗时。断连时据此分清卡在处理、卡在写回，还是一直没收到新请求；
 * 超过请求自带的等待预算还慢的，单独记一行。
 */
final class RequestTrace {
    /** 超过请求自带的等待预算（timeout_ms）再多这么久，才算慢。没有预算的命令按这个阈值算。 */
    static final long SLOW_MS = 2000;

    private final String cmd;
    private final Object id;
    private final long budgetMs;
    private final long receivedNs;
    private volatile boolean handled;
    private volatile boolean written;
    private volatile long handledNs;
    private volatile long writtenNs;
    private volatile int payloadBytes;

    RequestTrace(JSONObject header, long receivedNs) {
        this.cmd = header.optString("cmd", "?");
        this.id = header.opt("id");
        this.budgetMs = Math.max(0, header.optLong("timeout_ms", 0));
        this.receivedNs = receivedNs;
    }

    void handled(long nowNs, int payloadBytes) {
        this.payloadBytes = payloadBytes;
        this.handledNs = nowNs;
        this.handled = true;
    }

    void written(long nowNs) {
        this.writtenNs = nowNs;
        this.written = true;
    }

    boolean slow() {
        return written && millis(writtenNs - receivedNs) >= budgetMs + SLOW_MS;
    }

    String describe(long nowNs) {
        StringBuilder text = new StringBuilder("cmd=").append(cmd).append(" id=").append(id);
        if (!handled) {
            return text.append(" handling for ").append(millis(nowNs - receivedNs)).append(" ms").toString();
        }
        text.append(" handled in ").append(millis(handledNs - receivedNs)).append(" ms");
        if (!written) {
            return text.append(", writing ").append(payloadBytes).append(" B for ")
                    .append(millis(nowNs - handledNs)).append(" ms").toString();
        }
        text.append(", wrote ").append(payloadBytes).append(" B in ").append(millis(writtenNs - handledNs)).append(" ms");
        long ago = millis(nowNs - writtenNs);
        if (ago > 0) {
            text.append(", ").append(ago).append(" ms ago");
        }
        return text.toString();
    }

    private static long millis(long nanos) {
        return TimeUnit.NANOSECONDS.toMillis(Math.max(0, nanos));
    }
}
