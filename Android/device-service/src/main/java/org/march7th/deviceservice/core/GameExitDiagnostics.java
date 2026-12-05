package org.march7th.deviceservice.core;

import android.app.ActivityManager;
import android.app.ApplicationExitInfo;
import android.os.Build;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.FileInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/** 退出后的只读取证。独立于看门狗和输入线程，超时或系统拒绝查询都不改变原任务结果。 */
final class GameExitDiagnostics implements AutoCloseable {
    interface Source {
        long now();
        JSONObject process(int pid) throws Exception;
        JSONArray runningProcesses(String packageName) throws Exception;
        JSONObject exitHistory(String packageName, int pid) throws Exception;
        void pause() throws InterruptedException;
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
        try {
            pending = worker.submit(() -> {
                try {
                    gather(progress, observation);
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

    private void gather(JSONObject progress, JSONObject observation) throws Exception {
        int pid = observation.getInt("pid");
        String packageName = observation.getString("package");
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
                history = source.exitHistory(packageName, pid);
            } catch (InterruptedException e) {
                throw e;
            } catch (Exception e) {
                history = new JSONObject().put("status", "unavailable").put("error", error(e));
            }
            history.put("queried_time_ms", source.now());
            synchronized (progress) {
                progress.getJSONArray("exit_history_checks").put(history);
            }
            // 系统退出记录可能稍后落库；复核一次，同时保留第一次取得的现场。
            if (attempt == 0) source.pause();
        }
    }

    static JSONObject assess(JSONObject evidence) throws JSONException {
        JSONObject observed = evidence.getJSONObject("observation");
        String packageName = observed.getString("package");
        int pid = observed.getInt("pid");
        long lastSeen = observed.optLong("last_seen_time_ms", 0);
        JSONObject before = observed.optJSONObject("process_before");
        String start = before == null ? "" : before.optString("start_ticks", "");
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
        JSONObject matched = null;
        JSONArray histories = evidence.getJSONArray("exit_history_checks");
        for (int attempt = 0; attempt < histories.length(); attempt++) {
            JSONObject history = histories.getJSONObject(attempt);
            JSONArray records = history.optJSONArray("records");
            if (records != null && lastSeen > 0) {
                for (int i = 0; i < records.length(); i++) {
                    JSONObject record = records.getJSONObject(i);
                    // PID 会复用，旧记录与其他子进程的退出都不能算作本次游戏退出。
                    if (record.optInt("pid", -1) == pid && packageName.equals(record.optString("name"))
                            && record.optLong("timestamp_ms") >= lastSeen
                            && record.optLong("timestamp_ms") <= history.optLong("queried_time_ms")
                            && (matched == null || record.optLong("timestamp_ms") > matched.optLong("timestamp_ms"))) {
                        matched = record;
                    }
                }
            }
        }
        String category = "unknown";
        String basis = "no_matching_system_exit_record";
        if (matched != null) {
            category = reasonCategory(matched.optInt("reason", 0));
            basis = "matching_pid_process_and_timestamp";
            if (sameProcess > 0) {
                category = "unknown";
                basis = "conflicting_process_and_exit_evidence";
            }
        } else if (sameProcess == 2) {
            category = "detection_false_positive";
            basis = "same_pid_name_and_start_ticks_in_both_rechecks";
        } else if (restarted) {
            category = "process_restarted";
            basis = "activity_manager_reports_a_different_pid";
        }
        JSONObject result = new JSONObject().put("category", category).put("basis", basis);
        if (matched != null) result.put("exit_info", matched);
        return result;
    }

    private static String reasonCategory(int reason) {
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
            case ApplicationExitInfo.REASON_USER_STOPPED: return "user_requested";
            case ApplicationExitInfo.REASON_EXIT_SELF: return "self_exit";
            // SIGKILL 本身不能确定是系统内存回收、厂商策略还是手动 kill。
            case ApplicationExitInfo.REASON_SIGNALED: return "signaled";
            default: return "unknown";
        }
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
            result.put("start_ticks", fields[19]); // stat 第 22 列，防止同 PID 的新进程被当作原进程。
            result.put("status", "ok");
        } catch (IOException | RuntimeException e) {
            result.put("status", "unavailable").put("error", error(e));
        }
        return result;
    }

    private static String readProc(int pid, String file) throws IOException {
        byte[] buffer = new byte[4096];
        try (FileInputStream input = new FileInputStream("/proc/" + pid + "/" + file)) {
            int count = input.read(buffer);
            if (count <= 0) throw new IOException("empty /proc/" + pid + "/" + file);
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
                            .put("importance", process.importance));
                }
            }
            return result;
        }

        @Override
        public JSONObject exitHistory(String packageName, int pid) throws Exception {
            if (Build.VERSION.SDK_INT < 30) return new JSONObject().put("status", "unsupported").put("sdk", Build.VERSION.SDK_INT);
            Object manager = SystemApis.asInterface("android.app.IActivityManager", "activity");
            Object slice = manager.getClass().getMethod("getHistoricalProcessExitReasons", String.class,
                    int.class, int.class, int.class).invoke(manager, packageName, pid, 5, 0);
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
            return new JSONObject().put("status", "ok").put("records", records)
                    .put("low_memory_kill_report_supported", ActivityManager.isLowMemoryKillReportSupported());
        }
    }
}
