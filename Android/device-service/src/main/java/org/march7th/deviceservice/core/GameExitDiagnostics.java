package org.march7th.deviceservice.core;

import android.app.ActivityManager;
import android.app.ApplicationExitInfo;
import android.os.Build;
import android.os.SystemClock;
import android.system.Os;
import android.system.OsConstants;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.FileInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** 退出后的只读取证。独立于看门狗和输入线程，超时或系统拒绝查询都不改变原任务结果。 */
final class GameExitDiagnostics implements AutoCloseable {
    /** 2GB+ 进程收到 SIGKILL 后内核回收 mm 耗时可达数百毫秒，仅在具备进程启动时间锚点时允许有限近邻匹配。 */
    static final long NEAR_LAST_SEEN_TOLERANCE_MS = 2000L;
    private static final Pattern PACKAGE_SAFE = Pattern.compile("[A-Za-z0-9_.]+");
    private static final Pattern CALLER_PID_PATTERN = Pattern.compile(
            "(?i)(?:callingPid[:=\\s]+|\\bpid[:=\\s]+|(?<=\\d)pid\\s+)(\\d+)");
    private static final Pattern STATUS_UID_PATTERN = Pattern.compile("(?m)^Uid:\\s+(\\d+)");
    private static final Pattern STATUS_PPID_PATTERN = Pattern.compile("(?m)^PPid:\\s+(\\d+)");
    private static final Pattern MEMINFO_LINE = Pattern.compile("(?m)^(MemTotal|MemAvailable|SwapTotal|SwapFree):\\s+(\\d+)\\s+kB");

    interface Source {
        long now();
        JSONObject process(int pid) throws Exception;
        JSONArray runningProcesses(String packageName) throws Exception;
        JSONObject exitHistory(String packageName, int pid) throws Exception;
        default JSONObject exitHistory(String packageName, int pid, int userId) throws Exception {
            return exitHistory(packageName, pid);
        }
        default JSONObject callerProcess(int pid) throws Exception {
            return process(pid);
        }
        default JSONObject environmentSnapshot(String packageName, int userId, int remainingMs) throws Exception {
            return null;
        }
        void pause() throws InterruptedException;
    }

    private static final class MatchSlot {
        JSONObject record;
        JSONObject conflict;
    }

    private final Source source;
    // 留一个等待位接住上一轮结果返回、工作线程尚未取下一项的间隙。
    // Binder 调用未必响应中断；线程和等待位各限一个，等待也计入本次超时。
    private final ThreadPoolExecutor worker = new ThreadPoolExecutor(0, 1, 10, TimeUnit.SECONDS,
            new ArrayBlockingQueue<>(1), task -> {
                Thread thread = new Thread(task, "m7a-game-exit-diagnostics");
                thread.setDaemon(true);
                return thread;
            });

    GameExitDiagnostics() {
        this(new AndroidSource());
    }

    GameExitDiagnostics(Source source) {
        this.source = source;
    }

    JSONObject collect(JSONObject observation, int timeoutMs) throws JSONException, InterruptedException {
        JSONObject progress = new JSONObject().put("observation", observation)
                .put("process_checks", new JSONArray()).put("exit_history_checks", new JSONArray());
        String status = "ok";
        String failure = null;
        Future<?> pending = null;
        long deadlineMs = source.now() + Math.max(0, timeoutMs);
        try {
            pending = worker.submit(() -> {
                try {
                    gather(progress, observation, deadlineMs);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                } catch (Exception e) {
                    synchronized (progress) {
                        try {
                            progress.put("error", error(e));
                        } catch (JSONException ignored) {
                            // 诊断本身不能覆盖原始退出原因。
                        }
                    }
                }
            });
            pending.get(timeoutMs, TimeUnit.MILLISECONDS);
        } catch (TimeoutException e) {
            status = "timeout";
        } catch (RejectedExecutionException e) {
            status = "busy";
        } catch (java.util.concurrent.ExecutionException e) {
            status = "error";
            failure = error(e);
        } finally {
            if (pending != null && pending.cancel(true)) worker.purge();
        }
        synchronized (progress) {
            JSONObject result = new JSONObject(progress.toString());
            result.put("status", result.has("error") ? "error" : status);
            if (failure != null) result.put("error", failure);
            result.put("assessment", assess(result));
            return result;
        }
    }

    private void gather(JSONObject progress, JSONObject observation, long deadlineMs) throws Exception {
        int pid = observation.getInt("pid");
        String packageName = observation.getString("package");
        int userId = observation.optInt("target_user_id", 0);
        if (userId < 0) userId = 0;
        int callerPid = -1;
        for (int attempt = 0; attempt < 2; attempt++) {
            if (Thread.currentThread().isInterrupted()) return;
            JSONObject sample = new JSONObject().put("time_ms", source.now());
            try {
                sample.put("proc", source.process(pid));
            } catch (InterruptedException e) {
                throw e;
            } catch (Exception e) {
                sample.put("proc", new JSONObject().put("status", "unavailable").put("error", error(e)));
            }
            try {
                sample.put("activity_processes", new JSONObject().put("status", "ok")
                        .put("processes", source.runningProcesses(packageName)));
            } catch (InterruptedException e) {
                throw e;
            } catch (Exception e) {
                sample.put("activity_processes", new JSONObject().put("status", "unavailable").put("error", error(e)));
            }
            synchronized (progress) {
                progress.getJSONArray("process_checks").put(sample);
            }
            JSONObject history;
            try {
                history = source.exitHistory(packageName, pid, userId);
            } catch (InterruptedException e) {
                throw e;
            } catch (Exception e) {
                history = new JSONObject().put("status", "unavailable").put("error", error(e));
            }
            history.put("queried_time_ms", source.now());
            if (callerPid <= 0) {
                callerPid = findCallerPidInHistory(history, packageName, pid);
            }
            synchronized (progress) {
                progress.getJSONArray("exit_history_checks").put(history);
            }
            // 系统退出记录可能稍后落库；复核一次，同时保留第一次取得的现场。
            if (attempt == 0) source.pause();
        }
        if (callerPid > 0 && !Thread.currentThread().isInterrupted()) {
            JSONObject caller;
            try {
                caller = source.callerProcess(callerPid);
            } catch (InterruptedException e) {
                throw e;
            } catch (Exception e) {
                caller = new JSONObject().put("pid", callerPid).put("status", "unavailable").put("error", error(e));
            }
            if (caller != null) {
                synchronized (progress) {
                    progress.put("caller_process", caller);
                }
            }
        }
        if (!Thread.currentThread().isInterrupted()) {
            int remaining = (int) Math.max(0, Math.min(Integer.MAX_VALUE, deadlineMs - source.now()));
            try {
                JSONObject env = source.environmentSnapshot(packageName, userId, remaining);
                if (env != null && env.length() > 0) {
                    synchronized (progress) {
                        progress.put("environment", env);
                    }
                }
            } catch (InterruptedException e) {
                throw e;
            } catch (Exception e) {
                synchronized (progress) {
                    progress.put("environment", new JSONObject().put("status", "unavailable").put("error", error(e)));
                }
            }
        }
    }

    private static int findCallerPidInHistory(JSONObject history, String packageName, int exitedPid) {
        JSONArray records = history == null ? null : history.optJSONArray("records");
        if (records == null) return -1;
        for (int i = 0; i < records.length(); i++) {
            JSONObject record = records.optJSONObject(i);
            if (record == null || record.optInt("pid", -1) != exitedPid
                    || !packageName.equals(record.optString("name"))) {
                continue;
            }
            int found = extractCallerPid(record.optString("description", ""), exitedPid);
            if (found > 0) return found;
        }
        return -1;
    }

    static int extractCallerPid(String description, int exitedPid) {
        if (description == null || description.isEmpty()) return -1;
        Matcher matcher = CALLER_PID_PATTERN.matcher(description);
        while (matcher.find()) {
            try {
                int candidate = Integer.parseInt(matcher.group(1));
                if (candidate > 0 && candidate != exitedPid) return candidate;
            } catch (NumberFormatException ignored) {
            }
        }
        return -1;
    }

    static JSONObject assess(JSONObject evidence) throws JSONException {
        JSONObject observed = evidence.getJSONObject("observation");
        String packageName = observed.getString("package");
        int pid = observed.getInt("pid");
        long lastSeen = observed.optLong("last_seen_time_ms", 0);
        JSONObject before = observed.optJSONObject("process_before");
        String start = before == null ? "" : before.optString("start_ticks", "");
        long processStartMs = before == null ? 0L : before.optLong("start_time_ms", 0L);
        if (processStartMs <= 0L) {
            processStartMs = observed.optLong("process_start_time_ms", 0L);
        }
        JSONArray checks = evidence.getJSONArray("process_checks");
        int sameProcess = 0;
        boolean restarted = false;
        for (int i = 0; i < checks.length(); i++) {
            JSONObject sample = checks.getJSONObject(i);
            JSONObject proc = sample.optJSONObject("proc");
            if (proc != null && !start.isEmpty() && start.equals(proc.optString("start_ticks"))
                    && packageName.equals(proc.optString("name")) && pid == proc.optInt("pid", -1)
                    && "ok".equals(proc.optString("status"))
                    && !"Z".equals(proc.optString("state")) && !"X".equals(proc.optString("state"))) {
                sameProcess++;
            }
            JSONObject activity = sample.optJSONObject("activity_processes");
            JSONArray processes = activity == null ? null : activity.optJSONArray("processes");
            if (processes != null) {
                for (int j = 0; j < processes.length(); j++) {
                    JSONObject process = processes.getJSONObject(j);
                    if (packageName.equals(process.optString("name")) && process.optInt("pid", pid) != pid) restarted = true;
                }
            }
        }
        MatchSlot strictSlot = new MatchSlot();
        MatchSlot nearSlot = new MatchSlot();
        JSONArray histories = evidence.getJSONArray("exit_history_checks");
        for (int attempt = 0; attempt < histories.length(); attempt++) {
            JSONObject history = histories.getJSONObject(attempt);
            JSONArray records = history.optJSONArray("records");
            long queriedAt = history.optLong("queried_time_ms");
            if (records != null && lastSeen > 0) {
                for (int i = 0; i < records.length(); i++) {
                    JSONObject record = records.getJSONObject(i);
                    // PID 会复用，旧记录与其他子进程的退出都不能算作本次游戏退出。
                    if (record.optInt("pid", -1) != pid || !packageName.equals(record.optString("name"))) {
                        continue;
                    }
                    long ts = record.optLong("timestamp_ms");
                    if (ts > queriedAt) {
                        continue;
                    }
                    if (ts >= lastSeen) {
                        mergeExitRecord(strictSlot, record);
                    } else if (processStartMs > 0L && ts >= processStartMs
                            && lastSeen - ts <= NEAR_LAST_SEEN_TOLERANCE_MS) {
                        mergeExitRecord(nearSlot, record);
                    }
                }
            }
        }
        JSONObject callerProcess = evidence.optJSONObject("caller_process");
        JSONObject matched = null;
        JSONObject conflict = null;
        Long deltaFromLastSeen = null;
        String category = "unknown";
        String basis = "no_matching_system_exit_record";
        String callerHint = null;
        if (strictSlot.record != null) {
            matched = strictSlot.record;
            conflict = strictSlot.conflict;
            if (sameProcess > 0) {
                category = "unknown";
                basis = "conflicting_process_and_exit_evidence";
            } else if (conflict != null) {
                category = "unknown";
                basis = "conflicting_exit_history_records";
            } else {
                callerHint = callerHint(matched, callerProcess);
                category = reasonCategory(matched.optInt("reason", 0), callerHint, callerProcess);
                basis = "matching_pid_process_and_timestamp";
            }
        } else if (sameProcess == 2) {
            category = "detection_false_positive";
            basis = "same_pid_name_and_start_ticks_in_both_rechecks";
        } else if (nearSlot.record != null && sameProcess == 0) {
            matched = nearSlot.record;
            conflict = nearSlot.conflict;
            deltaFromLastSeen = matched.optLong("timestamp_ms") - lastSeen;
            if (conflict != null) {
                category = "unknown";
                basis = "conflicting_exit_history_records";
            } else {
                callerHint = callerHint(matched, callerProcess);
                category = reasonCategory(matched.optInt("reason", 0), callerHint, callerProcess);
                basis = "near_last_seen_exit_record";
            }
        } else if (restarted) {
            category = "process_restarted";
            basis = "activity_manager_reports_a_different_pid";
        }
        JSONObject result = new JSONObject().put("category", category).put("basis", basis);
        if (matched != null) {
            result.put("exit_info", matched);
            result.put("reason", matched.optInt("reason", 0));
            result.put("status", matched.optInt("status", 0));
            if (callerHint != null) result.put("caller_hint", callerHint);
            if (deltaFromLastSeen != null) result.put("delta_from_last_seen_ms", deltaFromLastSeen.longValue());
            if (conflict != null) {
                result.put("reason_conflict", true);
                result.put("conflicting_exit_info", conflict);
            }
        }
        if (callerProcess != null) {
            result.put("caller_process", callerProcess);
        }
        return result;
    }

    private static void mergeExitRecord(MatchSlot slot, JSONObject record) {
        if (slot.record == null) {
            slot.record = record;
            slot.conflict = null;
            return;
        }
        long recTs = record.optLong("timestamp_ms");
        long curTs = slot.record.optLong("timestamp_ms");
        if (recTs > curTs) {
            slot.record = record;
            slot.conflict = null;
            return;
        }
        if (recTs < curTs) {
            return;
        }
        int curReason = slot.record.optInt("reason", 0);
        int recReason = record.optInt("reason", 0);
        if (curReason == 0 && recReason != 0) {
            // 第二次查询补全了原本为 REASON_UNKNOWN(0) 的退出原因。
            slot.record = record;
            slot.conflict = null;
        } else if (curReason != 0 && recReason != 0 && curReason != recReason) {
            slot.conflict = record;
        } else if (curReason == recReason && recordRichness(record) >= recordRichness(slot.record)) {
            slot.record = record;
        }
    }

    private static int recordRichness(JSONObject record) {
        int score = 0;
        if (record.optInt("reason", 0) != 0) score += 8;
        if (record.optInt("status", 0) != 0) score += 4;
        String desc = record.optString("description", "");
        if (!desc.isEmpty() && !"null".equals(desc)) score += 2;
        if (record.optLong("pss_kb", 0) > 0 || record.optLong("rss_kb", 0) > 0) score += 1;
        return score;
    }

    static String callerHint(JSONObject record, JSONObject callerProcess) {
        String description = record == null ? "" : record.optString("description", "");
        String callerName = callerProcess == null ? "" : callerProcess.optString("name", "");
        String combined = (description + " " + callerName).toLowerCase(Locale.ROOT);
        if (combined.contains("com.vivo.abe")) return "vivo_abe";
        if (combined.contains("com.vivo.pem")) return "vivo_pem";
        if (combined.contains("com.vivo.rms") || combined.contains("com.vivo.sps")) return "vivo_system";
        if (combined.contains("withoutcancelnoti")) return "vivo_without_cancel_noti";
        if (combined.contains("miuimemoryservice")) return "miui_memory_service";
        if (combined.contains("iawaref") || combined.contains("systemmanager")) return "honor_system_manager";
        if (combined.contains("forcestoppackagebyuid 1000")
                || (callerProcess != null && "ok".equals(callerProcess.optString("status"))
                && callerProcess.optInt("uid", -1) == 1000)) {
            return "system_uid_1000";
        }
        if (combined.contains("single-cleaner") || combined.contains("swipeup")) return "recent_or_cleaner";
        return null;
    }

    private static boolean isSystemOrVendorForceStop(String callerHint, JSONObject callerProcess) {
        if ("vivo_abe".equals(callerHint) || "vivo_pem".equals(callerHint) || "vivo_system".equals(callerHint)
                || "vivo_without_cancel_noti".equals(callerHint) || "miui_memory_service".equals(callerHint)
                || "honor_system_manager".equals(callerHint) || "system_uid_1000".equals(callerHint)) {
            return true;
        }
        return callerProcess != null && "ok".equals(callerProcess.optString("status"))
                && callerProcess.optInt("uid", -1) == 1000;
    }

    private static String reasonCategory(int reason, String callerHint, JSONObject callerProcess) {
        switch (reason) {
            case ApplicationExitInfo.REASON_CRASH:
            case ApplicationExitInfo.REASON_CRASH_NATIVE: return "crash";
            case ApplicationExitInfo.REASON_ANR: return "anr";
            case ApplicationExitInfo.REASON_LOW_MEMORY:
            case ApplicationExitInfo.REASON_EXCESSIVE_RESOURCE_USAGE:
            case ApplicationExitInfo.REASON_OTHER:
            case ApplicationExitInfo.REASON_FREEZER: return "system_kill";
            case ApplicationExitInfo.REASON_PERMISSION_CHANGE:
            case ApplicationExitInfo.REASON_PACKAGE_STATE_CHANGE:
            case ApplicationExitInfo.REASON_PACKAGE_UPDATED: return "system_change";
            case ApplicationExitInfo.REASON_USER_REQUESTED:
                // AOSP forceStopPackage() 默认写入 reason=10，不能单独归结为人工关闭。
                return isSystemOrVendorForceStop(callerHint, callerProcess)
                        ? "system_force_stop" : "force_stop_or_user_requested";
            case ApplicationExitInfo.REASON_USER_STOPPED: return "user_stopped";
            case ApplicationExitInfo.REASON_EXIT_SELF: return "self_exit";
            // SIGKILL 本身不能确定是系统内存回收、厂商策略还是手动 kill。
            case ApplicationExitInfo.REASON_SIGNALED: return "signaled";
            default: return "unknown";
        }
    }

    static long estimateProcessStartWallMs(String startTicks, long ticksPerSecond, long wallNowMs, long elapsedNowMs) {
        if (startTicks == null || startTicks.isEmpty() || ticksPerSecond <= 0 || elapsedNowMs < 0) return -1L;
        try {
            long ticks = Long.parseLong(startTicks);
            if (ticks < 0) return -1L;
            long startElapsedMs = (ticks * 1000L) / ticksPerSecond;
            return (wallNowMs - elapsedNowMs) + startElapsedMs;
        } catch (NumberFormatException e) {
            return -1L;
        }
    }

    static JSONObject parseProcStatus(String statusText, JSONObject target) throws JSONException {
        if (statusText == null || statusText.isEmpty()) return target;
        Matcher uid = STATUS_UID_PATTERN.matcher(statusText);
        if (uid.find()) {
            try {
                int realUid = Integer.parseInt(uid.group(1));
                target.put("uid", realUid);
                target.put("user_id", realUid / 100000);
            } catch (NumberFormatException ignored) {
            }
        }
        Matcher ppid = STATUS_PPID_PATTERN.matcher(statusText);
        if (ppid.find()) {
            try {
                target.put("ppid", Integer.parseInt(ppid.group(1)));
            } catch (NumberFormatException ignored) {
            }
        }
        return target;
    }

    static JSONObject parseMemInfo(String meminfo) throws JSONException {
        JSONObject out = new JSONObject();
        if (meminfo == null || meminfo.isEmpty()) return out;
        Matcher matcher = MEMINFO_LINE.matcher(meminfo);
        while (matcher.find()) {
            try {
                String key = matcher.group(1);
                long kb = Long.parseLong(matcher.group(2));
                switch (key) {
                    case "MemTotal": out.put("mem_total_kb", kb); break;
                    case "MemAvailable": out.put("mem_available_kb", kb); break;
                    case "SwapTotal": out.put("swap_total_kb", kb); break;
                    case "SwapFree": out.put("swap_free_kb", kb); break;
                    default: break;
                }
            } catch (NumberFormatException ignored) {
            }
        }
        return out;
    }

    static JSONObject parsePolicyOutput(String raw) throws JSONException {
        JSONObject out = new JSONObject();
        if (raw == null || raw.isEmpty()) return out;
        for (String line : raw.split("\n")) {
            int eq = line.indexOf('=');
            if (eq <= 0) continue;
            String key = line.substring(0, eq).trim();
            String value = line.substring(eq + 1).trim();
            if (key.isEmpty() || value.isEmpty() || "null".equalsIgnoreCase(value)
                    || value.contains("Permission Denial") || value.contains("SecurityException")) {
                continue;
            }
            out.put(key, value.substring(0, Math.min(value.length(), 240)));
        }
        return out;
    }

    static long clockTicksPerSecond() {
        try {
            long tck = Os.sysconf(OsConstants._SC_CLK_TCK);
            if (tck > 0) return tck;
        } catch (Throwable ignored) {
            // 主机 JVM 单测没有 android.system.Os，回退 Linux 标准 100 Hz。
        }
        return 100L;
    }

    static JSONObject readProcess(int pid) throws JSONException {
        JSONObject result = new JSONObject().put("pid", pid);
        try {
            String name = readProc(pid, "cmdline");
            int end = name.indexOf('\0');
            result.put("name", end < 0 ? name : name.substring(0, end));
            String stat = readProc(pid, "stat");
            String[] fields = stat.substring(stat.lastIndexOf(')') + 2).trim().split("\\s+");
            result.put("state", fields[0]);
            if (fields.length > 1) {
                try {
                    result.put("ppid", Integer.parseInt(fields[1]));
                } catch (NumberFormatException ignored) {
                }
            }
            String startTicks = fields[19];
            result.put("start_ticks", startTicks); // stat 第 22 列，防止同 PID 的新进程被当作原进程。
            try {
                long startWallMs = estimateProcessStartWallMs(
                        startTicks, clockTicksPerSecond(), System.currentTimeMillis(), SystemClock.elapsedRealtime());
                if (startWallMs > 0) result.put("start_time_ms", startWallMs);
            } catch (Throwable ignored) {
                // 非 Android JVM 环境无 SystemClock。
            }
            try {
                parseProcStatus(readProc(pid, "status"), result);
            } catch (IOException | RuntimeException ignored) {
                // status 读取失败不影响已有 cmdline 和 stat 证据。
            }
            result.put("status", "ok");
        } catch (IOException | RuntimeException e) {
            result.put("status", "unavailable").put("error", error(e));
        }
        return result;
    }

    private static String readProc(int pid, String file) throws IOException {
        return readSmallFile("/proc/" + pid + "/" + file);
    }

    private static String readSmallFile(String path) throws IOException {
        byte[] buffer = new byte[4096];
        try (FileInputStream input = new FileInputStream(path)) {
            int count = input.read(buffer);
            if (count <= 0) throw new IOException("empty " + path);
            return new String(buffer, 0, count, StandardCharsets.UTF_8);
        }
    }

    private static String error(Throwable error) {
        while (error.getCause() != null && error.getCause() != error) error = error.getCause();
        String text = error.getClass().getSimpleName() + ": " + error.getMessage();
        return text.substring(0, Math.min(text.length(), 500));
    }

    @Override
    public void close() {
        worker.shutdownNow();
    }

    private static final class AndroidSource implements Source {
        @Override public long now() { return System.currentTimeMillis(); }
        @Override public JSONObject process(int pid) throws JSONException { return readProcess(pid); }
        @Override public void pause() throws InterruptedException { Thread.sleep(250); }

        @Override
        public JSONArray runningProcesses(String packageName) throws Exception {
            Object manager = SystemApis.asInterface("android.app.IActivityManager", "activity");
            Object value = manager.getClass().getMethod("getRunningAppProcesses").invoke(manager);
            if (!(value instanceof List<?>)) throw new IOException("activity process list unavailable");
            JSONArray result = new JSONArray();
            for (Object item : (List<?>) value) {
                ActivityManager.RunningAppProcessInfo process = (ActivityManager.RunningAppProcessInfo) item;
                if (packageName.equals(process.processName)) {
                    result.put(new JSONObject().put("pid", process.pid).put("name", process.processName)
                            .put("uid", process.uid).put("user_id", process.uid / 100000)
                            .put("importance", process.importance));
                }
            }
            return result;
        }

        @Override
        public JSONObject exitHistory(String packageName, int pid) throws Exception {
            return exitHistory(packageName, pid, 0);
        }

        @Override
        public JSONObject exitHistory(String packageName, int pid, int userId) throws Exception {
            if (Build.VERSION.SDK_INT < 30) return new JSONObject().put("status", "unsupported").put("sdk", Build.VERSION.SDK_INT);
            Object manager = SystemApis.asInterface("android.app.IActivityManager", "activity");
            Object slice = manager.getClass().getMethod("getHistoricalProcessExitReasons", String.class,
                    int.class, int.class, int.class).invoke(manager, packageName, pid, 5, Math.max(0, userId));
            Object value = slice == null ? List.of() : slice.getClass().getMethod("getList").invoke(slice);
            JSONArray records = new JSONArray();
            for (Object item : (List<?>) value) {
                ApplicationExitInfo info = (ApplicationExitInfo) item;
                String description = info.getDescription();
                if (description != null) description = description.substring(0, Math.min(description.length(), 500));
                records.put(new JSONObject().put("pid", info.getPid()).put("name", info.getProcessName())
                        .put("timestamp_ms", info.getTimestamp()).put("reason", info.getReason())
                        .put("status", info.getStatus()).put("description", description == null ? JSONObject.NULL : description)
                        .put("importance", info.getImportance()).put("pss_kb", info.getPss()).put("rss_kb", info.getRss()));
            }
            return new JSONObject().put("status", "ok").put("user_id", Math.max(0, userId)).put("records", records)
                    .put("low_memory_kill_report_supported", ActivityManager.isLowMemoryKillReportSupported());
        }

        @Override
        public JSONObject environmentSnapshot(String packageName, int userId, int remainingMs) throws Exception {
            JSONObject env = new JSONObject();
            try {
                JSONObject mem = parseMemInfo(readSmallFile("/proc/meminfo"));
                if (mem.length() > 0) env.put("meminfo", mem);
            } catch (IOException | RuntimeException e) {
                env.put("meminfo_error", error(e));
            }
            if (remainingMs >= 350 && packageName != null && PACKAGE_SAFE.matcher(packageName).matches()) {
                int uid = Math.max(0, userId);
                String cmd = "printf 'standby_bucket=%s\\n' \"$(am get-standby-bucket --user " + uid + " " + packageName + " 2>/dev/null)\"; "
                        + "printf 'run_any_in_background=%s\\n' \"$(cmd appops get --user " + uid + " " + packageName
                        + " RUN_ANY_IN_BACKGROUND 2>/dev/null | tr '\\n' ' ')\"; "
                        + "printf 'deviceidle_whitelist=%s\\n' \"$(dumpsys deviceidle whitelist 2>/dev/null | grep -F -e '"
                        + packageName + "' -e 'top.m7a' | head -n 6 | tr '\\n' ';')\"";
                long budget = Math.min(400L, Math.max(150L, remainingMs - 100L));
                Shell.Result res = Shell.run(budget, "sh", "-c", cmd);
                if (res.ok()) {
                    JSONObject policy = parsePolicyOutput(res.stdout);
                    if (policy.length() > 0) env.put("background_policy", policy);
                } else {
                    env.put("background_policy_error", "exit=" + res.exitCode);
                }
            }
            return env;
        }
    }
}
