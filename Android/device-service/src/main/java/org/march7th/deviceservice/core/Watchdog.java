package org.march7th.deviceservice.core;

import android.os.SystemClock;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import org.march7th.deviceservice.protocol.FrameSequencer;
import org.march7th.deviceservice.protocol.JsonIntegers;
import org.march7th.deviceservice.protocol.Protocol;
import org.march7th.deviceservice.protocol.StackEntry;

import java.util.List;

/**
 * 回迁看门狗。
 *
 * 周期性地看四样东西：游戏进程、游戏任务在哪块屏、任务顶上是不是游戏主界面、目标屏有没有新帧。
 * 登录 SDK 会把整个游戏任务带到实体屏：等 SDK 窗口结束、主界面回到任务顶上并连续确认几次之后，
 * 才把任务移回目标屏，并等到移回之后的新帧。SDK 窗口一直不走（需要人工登录）时只上报，不和用户抢。
 */
final class Watchdog {
    static final class Config {
        String packageName;
        /** 游戏主 Activity 的完整类名，可由后续成功的同包 launch 补齐。 */
        volatile String mainActivity;
        /** 同一个 App 的其他正常页面，例如云游戏大厅和串流页。登录 SDK 不在其中。 */
        final java.util.Set<String> mainActivities = new java.util.HashSet<>();
        /** 目标屏；-1 表示跟随当前的虚拟屏。 */
        int displayId = -1;
        int intervalMs = 500;
        boolean autoMoveBack = true;
        /** 连续多少次检查都满足条件才回迁。 */
        int settlePolls = 2;
        int manualTimeoutMs = 15000;
        /** 虚拟屏上支持客户端分级探测 SDK 窗口时的设备端兜底上限；<=0 表示沿用 manualTimeoutMs。 */
        int virtualManualTimeoutMs = -1;
        int moveTimeoutMs = 5000;
        int maxMoveAttempts = 3;
        /** 目标屏多久没有新帧算停止出帧；0 表示不检查。 */
        int stallMs = 10000;
        String inspector = TaskInspector.AUTO;
        /** 任务移回后、以及目标屏停止出帧时，是否自动把焦点切到目标屏。 */
        boolean autoFocus;
        /** 新客户端在任务线程内共用焦点恢复，保留旧客户端的 auto_focus 协议。 */
        boolean focusRecovery;
        /** 游戏进程退出后是否自动在目标屏重新启动。 */
        boolean relaunch;
        int maxRelaunches = 2;
        /** 重新启动用的组件名，形如 包名/类名。 */
        String component;

        static Config fromJson(JSONObject request) throws CommandException {
            Config config = new Config();
            config.packageName = request.optString("package", null);
            if (config.packageName == null || !config.packageName.matches("[A-Za-z0-9_.]+")) {
                throw new CommandException(Protocol.E_BAD_REQUEST, "package is required");
            }
            if (!request.isNull("main_activity")) {
                String activity = request.optString("main_activity", "").trim();
                if (!activity.isEmpty()) {
                    config.mainActivity = expandActivity(config.packageName, activity);
                }
            }
            if (request.has("main_activities")) {
                JSONArray activities = request.optJSONArray("main_activities");
                if (activities == null || activities.length() > 16 || config.mainActivity == null) {
                    throw new CommandException(Protocol.E_BAD_REQUEST, "main_activities needs main_activity and an array of at most 16 activities");
                }
                for (int i = 0; i < activities.length(); i++) {
                    Object value = activities.opt(i);
                    if (!(value instanceof String) || !((String) value).matches("[A-Za-z0-9_.$]+")) {
                        throw new CommandException(Protocol.E_BAD_REQUEST, "invalid main activity");
                    }
                    config.mainActivities.add(expandActivity(config.packageName, (String) value));
                }
            }
            if (request.has("display_id")) {
                config.displayId = JsonIntegers.id(request.opt("display_id"), "display_id", Integer.MAX_VALUE);
            }
            config.intervalMs = clamp(request.optInt("interval_ms", 500), 100, 60000);
            config.autoMoveBack = request.optBoolean("auto_move_back", true);
            config.settlePolls = clamp(request.optInt("settle_polls", 2), 1, 20);
            config.manualTimeoutMs = clamp(request.optInt("manual_timeout_ms", 15000), 1000, 600000);
            config.virtualManualTimeoutMs = request.has("virtual_manual_timeout_ms")
                    ? clamp(request.optInt("virtual_manual_timeout_ms", config.manualTimeoutMs), 1000, 600000)
                    : -1;
            config.moveTimeoutMs = clamp(request.optInt("move_timeout_ms", 5000), 500, 60000);
            config.maxMoveAttempts = clamp(request.optInt("max_move_attempts", 3), 1, 20);
            config.stallMs = clamp(request.optInt("stall_ms", 10000), 0, 600000);
            config.inspector = request.optString("inspector", TaskInspector.AUTO);
            config.autoFocus = request.optBoolean("auto_focus", false);
            config.focusRecovery = request.optBoolean("focus_recovery", false);
            config.relaunch = request.optBoolean("relaunch", false);
            config.maxRelaunches = clamp(request.optInt("max_relaunches", 2), 0, 10);
            if (config.relaunch) {
                if (config.mainActivity == null) {
                    throw new CommandException(Protocol.E_BAD_REQUEST, "relaunch needs main_activity");
                }
                config.component = config.packageName + "/" + config.mainActivity;
            }
            return config;
        }

        private static int clamp(int value, int min, int max) {
            return Math.max(min, Math.min(max, value));
        }
    }

    /** 看门狗需要服务提供的能力。 */
    interface Host {
        void emit(String type, JSONObject fields);

        /** 当前虚拟屏的 ID，没有时为 -1。 */
        int currentDisplayId();

        long latestSeq();

        /** 只返回指定屏的最新帧；还没有帧或不是当前虚拟屏时为 null。 */
        FrameSequencer.Frame latestFrame(int displayId);

        void launch(String component, int displayId) throws Exception;

        /** 让一块屏成为焦点屏，返回触摸是否送达。 */
        boolean focusDisplay(int displayId) throws Exception;

        /** 检测到设备休眠（不可交互）时触发异步唤醒；实现不得阻塞看门狗线程。 */
        default void onDeviceAsleep() {
        }
    }

    private static final long MOVE_BACK_CRASH_WINDOW_MS = 10_000L;
    private static final long MOVE_BACK_HEALTHY_RESET_MS = 30_000L;

    interface Platform {
        long elapsedMs();
        long nanoTime();
        boolean interactive() throws Exception;
        boolean keyguardLocked() throws Exception;
        String processName(int pid);
        int findProcess(String packageName);
        default long wallTimeMs() { return System.currentTimeMillis(); }
        default JSONObject processIdentity(int pid) throws Exception { return new JSONObject(); }
        default int currentUserId() { return 0; }
        default int packageUid(String packageName, int userId) { return -1; }
        default List<SystemApis.ProcessCandidate> runningProcesses(String packageName) { return List.of(); }
        default SystemApis.ProcessCandidate windowOwner(String packageName, int displayId, int taskId) { return null; }
        default String processStatState(int pid) { return null; }
        default long clockTicksPerSecond() { return 100L; }
        String inspectorMode();
        List<StackEntry> stacks() throws Exception;
        void move(int stackId, int displayId) throws Exception;
    }

    private static final class AndroidPlatform implements Platform {
        private final TaskInspector inspector;

        AndroidPlatform(String mode) {
            inspector = new TaskInspector(mode);
        }

        @Override
        public long elapsedMs() {
            return SystemClock.elapsedRealtime();
        }

        @Override
        public long nanoTime() {
            return System.nanoTime();
        }

        @Override
        public boolean interactive() throws Exception {
            return SystemApis.interactive();
        }

        @Override
        public boolean keyguardLocked() throws Exception {
            return SystemApis.keyguardLocked();
        }

        @Override
        public String processName(int pid) {
            return SystemApis.processName(pid);
        }

        @Override
        public int findProcess(String packageName) {
            return SystemApis.findProcess(packageName);
        }

        @Override
        public JSONObject processIdentity(int pid) throws JSONException {
            return GameExitDiagnostics.readProcess(pid);
        }

        @Override
        public int currentUserId() {
            try {
                return SystemApis.currentUserId();
            } catch (ReflectiveOperationException | RuntimeException e) {
                return 0;
            }
        }

        @Override
        public int packageUid(String packageName, int userId) {
            try {
                return SystemApis.packageUid(packageName, Math.max(0, userId));
            } catch (ReflectiveOperationException | RuntimeException e) {
                return -1;
            }
        }

        @Override
        public List<SystemApis.ProcessCandidate> runningProcesses(String packageName) {
            return SystemApis.runningProcesses(packageName);
        }

        @Override
        public SystemApis.ProcessCandidate windowOwner(String packageName, int displayId, int taskId) {
            return SystemApis.findWindowOwner(packageName, displayId, taskId);
        }

        @Override
        public String processStatState(int pid) {
            return SystemApis.processStatState(pid);
        }

        @Override
        public long clockTicksPerSecond() {
            return GameExitDiagnostics.clockTicksPerSecond();
        }

        @Override
        public String inspectorMode() {
            return inspector.activeMode();
        }

        @Override
        public List<StackEntry> stacks() throws Exception {
            return inspector.stacks();
        }

        @Override
        public void move(int stackId, int displayId) throws Exception {
            inspector.move(stackId, displayId);
        }
    }

    private static final class PendingFrame {
        final StackEntry task;
        final int attempt;
        final long startedAt;
        final long deadline;
        long afterSeq;
        long afterNs;
        boolean waitingForUsableMain;
        boolean timedOut;

        PendingFrame(StackEntry task, int attempt, long startedAt, long deadline, long afterSeq, long afterNs) {
            this.task = task;
            this.attempt = attempt;
            this.startedAt = startedAt;
            this.deadline = deadline;
            this.afterSeq = afterSeq;
            this.afterNs = afterNs;
        }
    }

    private final Config config;
    private final Host host;
    private final Platform platform;
    private final Thread thread;
    private volatile boolean running = true;

    // 以下状态只在看门狗线程里改，读取时加锁
    private final Object stateLock = new Object();
    private boolean primed;
    private int pid = -1;
    private int targetUserId = -1;
    private int targetUid = -1;
    private String bindingSource = "unknown";
    private int lastWindowPid = -1;
    private List<SystemApis.ProcessCandidate> lastCandidates = List.of();
    private boolean windowBindingVerified;
    private String pendingRebindReason;
    private long lastProcessScan;
    private long firstProcessSeenAt;
    private long lastProcessSeenAt;
    private JSONObject processIdentity;
    private StackEntry game;
    private long taskCheckedMs;
    private boolean interactive = true;
    private boolean keyguardLocked;
    private String foreignActivity;
    private long foreignSince;
    private boolean manualNotified;
    private int settled;
    private int moveAttempts;
    private boolean moveGaveUp;
    private boolean sawMainOnTarget;
    private long stableOnTargetSince = -1;
    private boolean leftTargetWithSdk;
    private boolean pulledToPrimaryWithoutSdk;
    private long lastMoveBackAtMs = -1;
    private int moveBackCrashCount;
    private boolean moveBackTripped;
    private volatile PendingFrame pendingFrame;
    private volatile long focusMoveGeneration;
    private long mainOnTargetSince = -1;
    private boolean stalled;
    private boolean everRunning;
    private int relaunches;
    private boolean recoveryFailed;
    private long lastErrorAt;

    Watchdog(Config config, Host host) {
        this(config, host, new AndroidPlatform(config.inspector));
    }

    Watchdog(Config config, Host host, Platform platform) {
        this.config = config;
        this.host = host;
        this.platform = platform;
        thread = new Thread(this::loop, "m7a-watchdog");
        thread.setDaemon(true);
    }

    void start() {
        thread.start();
    }

    void stop() {
        running = false;
        thread.interrupt();
        try {
            thread.join(3000);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    private int targetDisplay() {
        return config.displayId >= 0 ? config.displayId : host.currentDisplayId();
    }

    String primaryInputPackage(int displayId) {
        return displayId == 0 && config.displayId == 0 ? config.packageName : null;
    }

    void learnMainActivity(String component) {
        String prefix = config.packageName + "/";
        synchronized (stateLock) {
            if (config.mainActivity == null && component.startsWith(prefix)) {
                config.mainActivity = expandActivity(config.packageName, component.substring(prefix.length()));
            }
        }
    }

    private static String expandActivity(String packageName, String activity) {
        return activity.startsWith(".") ? packageName + activity : activity;
    }

    /** 普通客户端输入和自动切焦点都以最近一次观测到的任务栈顶为准。 */
    void checkInput(int displayId, boolean ownDisplay) throws CommandException {
        checkInput(displayId, ownDisplay, false);
    }

    void checkInput(int displayId, boolean ownDisplay, boolean allowSdkWindow) throws CommandException {
        synchronized (stateLock) {
            boolean gameHere = game != null && game.displayId == displayId;
            if (config.mainActivity == null && (ownDisplay || gameHere || displayId == targetDisplay())) {
                throw new CommandException(Protocol.E_MAIN_ACTIVITY_UNKNOWN,
                        "set main_activity or launch a component of " + config.packageName + " first");
            }
            if (gameHere && isSdkWindow(game) && !allowSdkWindow) {
                throw new CommandException(Protocol.E_SDK_WINDOW_ACTIVE, "SDK activity is active: " + game.topActivity);
            }
            if (ownDisplay && !gameHere) {
                throw new CommandException(Protocol.E_GAME_NOT_ON_DISPLAY,
                        config.packageName + " is not on display " + displayId);
            }
        }
    }

    /** 恢复使用新任务栈和电源状态，不能仅依赖上一轮看门狗快照。 */
    String focusRecoveryProblem(int displayId, int taskId) throws Exception {
        if (!running) return "stopped";
        if (config.mainActivity == null) return "main_activity_unknown";
        if (displayId <= 0 || displayId != targetDisplay() || displayId != host.currentDisplayId()) return "display_changed";
        StackEntry current = findGame(platform.stacks());
        if (current == null || current.displayId != displayId || current.taskIdOf(config.packageName) != taskId) return "task_changed";
        if (!isMain(current)) return "sdk_window";
        if (!current.visible) return "task_not_visible";
        int currentPid;
        synchronized (stateLock) { currentPid = pid; }
        if (currentPid <= 0 || !config.packageName.equals(platform.processName(currentPid))) return "game_exited";
        if (!platform.interactive() || platform.keyguardLocked()) return "device_unavailable";
        return running ? null : "stopped";
    }

    boolean emulatorAutoFocus() { return config.autoFocus; }

    /** 仅允许取消仍在原虚拟屏、原任务里的同一轮 SDK 弹窗。 */
    String sdkExitRecoveryProblem(int displayId, int taskId, String activity, long since) throws Exception {
        if (!running) return "stopped";
        if (displayId <= 0 || displayId != targetDisplay() || displayId != host.currentDisplayId()) return "display_changed";
        StackEntry current = findGame(platform.stacks());
        if (current == null || current.displayId != displayId || current.taskIdOf(config.packageName) != taskId
                || !current.visible || !isSdkWindow(current) || !activity.equals(current.topActivity)) return "task_changed";
        int currentPid;
        synchronized (stateLock) {
            if (foreignSince != since || !activity.equals(foreignActivity)) return "sdk_changed";
            currentPid = pid;
        }
        if (currentPid <= 0 || !config.packageName.equals(platform.processName(currentPid))) return "game_exited";
        if (!platform.interactive()) return "device_unavailable";
        return running ? null : "stopped";
    }

    long focusMoveGeneration() { return focusMoveGeneration; }

    boolean needsMoveFocus(int displayId, int taskId) {
        PendingFrame pending = pendingFrame;
        if (pending == null || pending.task.displayId != displayId
                || pending.task.taskIdOf(config.packageName) != taskId) return false;
        FrameSequencer.Frame frame = host.latestFrame(displayId);
        return frame == null || !(frame.timestampComparable ? frame.isAfter(pending.afterNs) : frame.seq > pending.afterSeq);
    }

    JSONObject describe() throws JSONException {
        JSONObject json = new JSONObject();
        synchronized (stateLock) {
            json.put("enabled", true);
            json.put("package", config.packageName);
            json.put("main_activity", config.mainActivity == null ? JSONObject.NULL : config.mainActivity);
            json.put("target_display_id", targetDisplay());
            json.put("inspector", platform.inspectorMode());
            json.put("auto_focus", config.autoFocus);
            json.put("focus_recovery", config.focusRecovery);
            json.put("pid", pid);
            json.put("interactive", interactive);
            json.put("keyguard_locked", keyguardLocked);
            json.put("task_checked_ms", taskCheckedMs);
            if (game == null) {
                json.put("task", JSONObject.NULL);
            } else {
                JSONObject task = new JSONObject();
                task.put("stack_id", game.stackId);
                task.put("task_id", game.taskIdOf(config.packageName));
                task.put("display_id", game.displayId);
                task.put("visible", game.visible);
                task.put("top_activity", game.topActivity == null ? JSONObject.NULL : game.topActivity);
                json.put("task", task);
            }
            json.put("sdk_window", foreignActivity == null ? JSONObject.NULL : foreignActivity);
            json.put("sdk_window_since_ms", foreignActivity == null ? JSONObject.NULL : foreignSince);
            json.put("move_attempts", moveAttempts);
            json.put("move_gave_up", moveGaveUp);
            json.put("frames_stalled", stalled);
        }
        return json;
    }

    private void loop() {
        Logger.i("watchdog started for " + config.packageName + " target display " + targetDisplay());
        while (running) {
            try {
                poll();
            } catch (InterruptedException e) {
                break;
            } catch (Throwable error) {
                long now = platform.elapsedMs();
                if (now - lastErrorAt > 10000) {
                    lastErrorAt = now;
                    Logger.w("watchdog poll failed", error);
                    emit("watchdog_error", fields("message", Logger.describe(error)));
                }
            }
            try {
                int interval = TaskInspector.SHELL.equals(platform.inspectorMode())
                        ? Math.max(config.intervalMs, 1000) : config.intervalMs;
                Thread.sleep(interval);
            } catch (InterruptedException e) {
                break;
            }
        }
        Logger.i("watchdog stopped");
    }

    boolean hasGameTask(String component, int displayId) throws Exception {
        return hasGameTask(component, displayId, false);
    }

    boolean hasGameTask(String component, int displayId, boolean allowStaleHiddenTask) throws Exception {
        if (!component.startsWith(config.packageName + "/") || displayId != targetDisplay()) {
            throw new CommandException(Protocol.E_BAD_REQUEST, "launch_if_missing needs a matching watchdog");
        }
        StackEntry found = findGame(platform.stacks());
        if (found == null) {
            return false;
        }
        if (allowStaleHiddenTask && isStaleHiddenTask(found, displayId)) {
            return false;
        }
        return true;
    }

    /** 历史 Recents 空壳任务：滞留在非目标屏、不可见且无顶层 Activity。 */
    static boolean isStaleHiddenTask(StackEntry entry, int target) {
        return entry != null && target >= 0 && entry.displayId != target
                && !entry.visible && entry.topActivity == null;
    }

    /**
     * 云游戏启动前检查：若同包旧进程已存在，且既不在指定保留页面（如串流页）也不在目标虚拟屏上正常可见，
     * 说明可能是从不同密度实体屏遗留的旧进程，应先受控冷停再在虚拟屏冷启动，避免跨密度排版缩放错乱。
     */
    boolean shouldColdRestartBeforeLaunch(String packageName, int targetDisplayId, String keepActivity) throws Exception {
        if (!config.packageName.equals(packageName) || targetDisplayId <= 0) {
            return false;
        }
        List<StackEntry> allStacks = platform.stacks();
        boolean hasTaskOnTarget = false;
        for (StackEntry entry : allStacks) {
            if (!entry.belongsTo(packageName)) {
                continue;
            }
            if (keepActivity != null && keepActivity.equals(entry.topActivity)) {
                // 已处于受保护页面（如云串流中），绝不强停打断。
                return false;
            }
            if (entry.displayId == targetDisplayId && entry.visible && entry.topActivity != null) {
                hasTaskOnTarget = true;
            }
        }
        if (hasTaskOnTarget) {
            return false;
        }
        return !platform.runningProcesses(packageName).isEmpty() || platform.findProcess(packageName) > 0;
    }

    boolean hasRunningProcess(String packageName) {
        if (!config.packageName.equals(packageName)) {
            return false;
        }
        return !platform.runningProcesses(packageName).isEmpty() || platform.findProcess(packageName) > 0;
    }

    private StackEntry findGame(List<StackEntry> stacks) {
        StackEntry fallback = null;
        for (StackEntry entry : stacks) {
            if (!entry.belongsTo(config.packageName)) {
                continue;
            }
            if (entry.topActivity != null) {
                return entry;
            }
            if (fallback == null) {
                fallback = entry;
            }
        }
        return fallback;
    }

    private void resolveTargetIdentity(StackEntry current) {
        int desiredUser = (current != null && current.userId >= 0)
                ? current.userId
                : (targetUserId >= 0 ? targetUserId : platform.currentUserId());
        if (desiredUser < 0) desiredUser = 0;
        if (desiredUser != targetUserId || targetUid < 0) {
            targetUserId = desiredUser;
            int resolved = platform.packageUid(config.packageName, desiredUser);
            if (resolved >= 0) {
                targetUid = resolved;
            }
        }
    }

    private boolean isProcessAlive(int candidatePid) {
        if (candidatePid <= 0) return false;
        if (config.packageName.equals(platform.processName(candidatePid))) {
            return true;
        }
        // /proc/<pid>/cmdline 偶发为空时复核 /proc/<pid>/stat 与 ActivityManager，降低误判退出。
        String statState = platform.processStatState(candidatePid);
        if (statState == null || "Z".equals(statState) || "X".equals(statState)) {
            return false;
        }
        for (SystemApis.ProcessCandidate candidate : platform.runningProcesses(config.packageName)) {
            if (candidate.pid == candidatePid) {
                return true;
            }
        }
        return false;
    }

    private int pickCandidate(List<SystemApis.ProcessCandidate> all, StackEntry current, int target, boolean allowWindowProbe) {
        if (all.isEmpty()) {
            bindingSource = "none";
            lastWindowPid = -1;
            return -1;
        }
        List<SystemApis.ProcessCandidate> narrowed = new java.util.ArrayList<>();
        if (targetUid >= 0) {
            for (SystemApis.ProcessCandidate c : all) {
                if (c.uid == targetUid || c.uid < 0) {
                    narrowed.add(c);
                }
            }
        }
        if (narrowed.isEmpty()) {
            narrowed = all;
        }
        if (narrowed.size() == 1) {
            SystemApis.ProcessCandidate only = narrowed.get(0);
            bindingSource = (targetUid >= 0 && only.uid == targetUid) ? "am_unique_uid" : "am_unique";
            lastWindowPid = -1;
            return only.pid;
        }
        if (allowWindowProbe && current != null && target >= 0 && current.displayId == target) {
            SystemApis.ProcessCandidate owner = platform.windowOwner(config.packageName, target, current.taskIdOf(config.packageName));
            lastWindowPid = owner == null ? -1 : owner.pid;
            if (owner != null && owner.pid > 0 && (targetUid < 0 || owner.uid < 0 || owner.uid == targetUid)) {
                for (SystemApis.ProcessCandidate c : narrowed) {
                    if (c.pid == owner.pid) {
                        bindingSource = "window_session";
                        return owner.pid;
                    }
                }
            }
        }
        // 无窗口绑定时，优先选择同 UID 中重要性最高（数值最小，如 100 前台优于 400 缓存）的进程。
        SystemApis.ProcessCandidate best = narrowed.get(0);
        for (int i = 1; i < narrowed.size(); i++) {
            SystemApis.ProcessCandidate c = narrowed.get(i);
            int bestRank = best.importance > 0 ? best.importance : Integer.MAX_VALUE;
            int rank = c.importance > 0 ? c.importance : Integer.MAX_VALUE;
            if (rank < bestRank || (rank == bestRank && c.pid > best.pid)) {
                best = c;
            }
        }
        bindingSource = targetUid >= 0 ? "am_importance_uid" : "am_importance";
        return best.pid;
    }

    private int candidateImportance(int candidatePid) {
        for (SystemApis.ProcessCandidate c : lastCandidates) {
            if (c.pid == candidatePid) {
                return c.importance;
            }
        }
        return -1;
    }

    private int trackProcess(StackEntry current, int target) {
        resolveTargetIdentity(current);
        pendingRebindReason = null;
        // 用读取开始的时间；进程可能在读到名字后立即退出，不能把确认时间记到死亡之后。
        long checkedAt = platform.wallTimeMs();
        if (pid > 0 && isProcessAlive(pid)) {
            lastProcessSeenAt = checkedAt;
            // 任务到达目标屏并可见后，若尚未做过窗口归属复核，检查是否存在多同名进程跟错后台 PID 的漂移。
            if (current != null && target >= 0 && current.displayId == target && current.visible && !windowBindingVerified) {
                List<SystemApis.ProcessCandidate> candidates = platform.runningProcesses(config.packageName);
                lastCandidates = candidates;
                if (candidates.size() > 1) {
                    int preferred = pickCandidate(candidates, current, target, true);
                    if (preferred > 0 && preferred != pid) {
                        pendingRebindReason = "verified_target_window_owner";
                        windowBindingVerified = "window_session".equals(bindingSource);
                        return preferred;
                    }
                }
                windowBindingVerified = true;
            }
            return pid;
        }
        // 全量扫描比较贵：有任务或者刚丢失进程时每次都扫，否则两秒扫一次
        long now = platform.elapsedMs();
        if (pid <= 0 && current == null && now - lastProcessScan < 2000) {
            return -1;
        }
        lastProcessScan = now;
        List<SystemApis.ProcessCandidate> candidates = platform.runningProcesses(config.packageName);
        lastCandidates = candidates;
        if (!candidates.isEmpty()) {
            boolean onTarget = current != null && target >= 0 && current.displayId == target;
            int found = pickCandidate(candidates, current, target, onTarget);
            if (found > 0) {
                lastProcessSeenAt = checkedAt;
                windowBindingVerified = onTarget && "window_session".equals(bindingSource);
            }
            return found;
        }
        int found = platform.findProcess(config.packageName);
        bindingSource = found > 0 ? "proc_fallback" : "none";
        lastWindowPid = -1;
        if (found > 0) {
            lastProcessSeenAt = checkedAt;
            windowBindingVerified = false;
        }
        return found;
    }

    private JSONObject readProcessIdentity(int processPid) {
        if (processPid <= 0) return null;
        try {
            JSONObject identity = platform.processIdentity(processPid);
            if (identity == null) {
                identity = new JSONObject();
            } else {
                identity = new JSONObject(identity.toString());
            }
            if (!identity.has("pid")) {
                identity.put("pid", processPid);
            }
            if (!identity.has("start_time_ms") && identity.has("start_ticks")) {
                long startWallMs = GameExitDiagnostics.estimateProcessStartWallMs(
                        identity.optString("start_ticks", ""), platform.clockTicksPerSecond(),
                        platform.wallTimeMs(), platform.elapsedMs());
                if (startWallMs > 0) {
                    identity.put("start_time_ms", startWallMs);
                }
            }
            for (SystemApis.ProcessCandidate c : lastCandidates) {
                if (c.pid == processPid) {
                    if (!identity.has("importance") && c.importance > 0) identity.put("importance", c.importance);
                    if (!identity.has("uid") && c.uid >= 0) {
                        identity.put("uid", c.uid);
                        identity.put("user_id", c.userId);
                    }
                    break;
                }
            }
            return identity;
        } catch (Exception e) {
            return fields("pid", processPid, "status", "unavailable", "error", Logger.describe(e));
        }
    }

    private JSONArray candidateSnapshots() throws JSONException {
        JSONArray array = new JSONArray();
        for (SystemApis.ProcessCandidate c : lastCandidates) {
            array.put(c.toJson());
        }
        return array;
    }

    private boolean isPreexistingTargetOwner(int previousPid, long previousSeenAt, int nextPid,
                                             StackEntry current, int target, JSONObject nextIdentity) {
        if (nextPid <= 0 || current == null || target < 0 || current.displayId != target || !current.visible) {
            return false;
        }
        int prevImportance = processIdentity == null ? -1 : processIdentity.optInt("importance", -1);
        int nextImportance = candidateImportance(nextPid);
        if (nextImportance <= 0 && nextIdentity != null) {
            nextImportance = nextIdentity.optInt("importance", -1);
        }
        boolean strongOwner = "window_session".equals(bindingSource) && lastWindowPid == nextPid;
        boolean backgroundReplacedByForeground = prevImportance >= 300 && nextImportance > 0 && nextImportance <= 200;
        if (!strongOwner && !backgroundReplacedByForeground) {
            return false;
        }
        // 必须证明替代 PID 在原 PID 消失前早已存活，绝不把真实崩溃后的重启进程误当作原前台实例。
        if (nextIdentity != null && previousSeenAt > 0) {
            long nextStartMs = nextIdentity.optLong("start_time_ms", -1L);
            if (nextStartMs > 0 && nextStartMs < previousSeenAt) {
                return true;
            }
        }
        return strongOwner && prevImportance >= 300;
    }

    private JSONObject taskSnapshot(StackEntry entry) {
        if (entry == null) return null;
        JSONObject snapshot = fields("stack_id", entry.stackId, "task_id", entry.taskIdOf(config.packageName),
                "display_id", entry.displayId, "visible", entry.visible, "top_activity", entry.topActivity);
        if (entry.userId >= 0) {
            try {
                snapshot.put("user_id", entry.userId);
            } catch (JSONException ignored) {
            }
        }
        return snapshot;
    }

    private JSONObject exitObservation(int previousPid, long lastSeen, long firstSeen, StackEntry previous,
                                       StackEntry current, int found, String exitContext) {
        JSONObject observation = fields("package", config.packageName, "pid", previousPid, "observed_pid", found,
                "detected_time_ms", platform.wallTimeMs(), "last_seen_time_ms", lastSeen,
                "process_before", processIdentity == null ? JSONObject.NULL : processIdentity);
        try {
            if (firstSeen > 0) observation.put("first_seen_time_ms", firstSeen);
            if (targetUserId >= 0) observation.put("target_user_id", targetUserId);
            if (targetUid >= 0) observation.put("target_uid", targetUid);
            observation.put("binding_source", bindingSource);
            if (lastWindowPid > 0) observation.put("window_pid", lastWindowPid);
            if (!lastCandidates.isEmpty()) observation.put("candidates", candidateSnapshots());
            if (exitContext != null) observation.put("exit_context", exitContext);
            if (pulledToPrimaryWithoutSdk) observation.put("pulled_to_primary_without_sdk", true);
            observation.put("task_before", previous == null ? JSONObject.NULL : taskSnapshot(previous));
            observation.put("task_at_detection", current == null ? JSONObject.NULL : taskSnapshot(current));
            observation.put("interactive", interactive).put("keyguard_locked", keyguardLocked);
            observation.put("target_display_id", targetDisplay());
            FrameSequencer.Frame frame = host.latestFrame(targetDisplay());
            observation.put("frame", frame == null ? JSONObject.NULL
                    : fields("seq", frame.seq, "age_ms", Math.max(0, platform.elapsedMs() - frame.acquiredMs)));
        } catch (Exception e) {
            // 现场采集失败也必须发出原来的 game_exited，不能在改了 pid 后只剩 watchdog_error。
            try {
                observation.put("observation_error", Logger.describe(e));
            } catch (JSONException ignored) {
                // 最小的 PID 和时间证据已经保存。
            }
        }
        return observation;
    }

    private boolean isMain(StackEntry entry) {
        String mainActivity = config.mainActivity;
        return mainActivity != null && entry.topActivity != null
                && entry.topActivity.startsWith(config.packageName + "/")
                && (mainActivity.equals(entry.topActivityClass()) || config.mainActivities.contains(entry.topActivityClass()));
    }

    private boolean isSdkWindow(StackEntry entry) {
        return config.mainActivity != null && entry != null && entry.topActivity != null && !isMain(entry);
    }

    void poll() throws Exception {
        StackEntry current = findGame(platform.stacks());
        int target = targetDisplay();
        long previousSeenAt = lastProcessSeenAt;
        long previousFirstSeenAt = firstProcessSeenAt;
        int currentPid = trackProcess(current, target);
        boolean nowInteractive = platform.interactive();
        boolean nowKeyguard = platform.keyguardLocked();
        boolean usable = nowInteractive && !nowKeyguard;
        long now = platform.elapsedMs();

        if (!primed) {
            synchronized (stateLock) {
                game = current;
                taskCheckedMs = now;
                pid = currentPid;
                firstProcessSeenAt = currentPid > 0 ? lastProcessSeenAt : 0L;
                processIdentity = readProcessIdentity(currentPid);
                interactive = nowInteractive;
                keyguardLocked = nowKeyguard;
                everRunning = currentPid > 0;
                if (current != null && target >= 0 && current.displayId == target && isMain(current)) {
                    sawMainOnTarget = true;
                    if (currentPid > 0) stableOnTargetSince = now;
                }
                if (isSdkWindow(current)) {
                    foreignActivity = current.topActivity;
                    foreignSince = now;
                }
                primed = true;
            }
            emit("watchdog_started", describe());
            if (!nowInteractive) {
                host.onDeviceAsleep();
            }
            return;
        }

        StackEntry previousGame;
        synchronized (stateLock) {
            previousGame = game;
            game = current;
            taskCheckedMs = now;
        }
        if (nowInteractive != interactive || nowKeyguard != keyguardLocked) {
            synchronized (stateLock) {
                interactive = nowInteractive;
                keyguardLocked = nowKeyguard;
            }
            emit("device_state", fields("interactive", nowInteractive, "keyguard_locked", nowKeyguard));
        }
        if (!nowInteractive) {
            host.onDeviceAsleep();
        }

        if (currentPid != pid) {
            int previous = pid;
            JSONObject nextIdentity = readProcessIdentity(currentPid);
            boolean rebindWithoutExit = previous > 0 && currentPid > 0 && (
                    pendingRebindReason != null
                            || isPreexistingTargetOwner(previous, previousSeenAt, currentPid, current, target, nextIdentity)
            );
            synchronized (stateLock) {
                pid = currentPid;
            }
            if (rebindWithoutExit) {
                String reason = pendingRebindReason != null ? pendingRebindReason : "tracked_background_pid_exited";
                boolean oldExited = pendingRebindReason == null;
                JSONObject rebind = fields("from_pid", previous, "to_pid", currentPid,
                        "reason", reason, "old_pid_exited", oldExited,
                        "binding_source", bindingSource);
                if (lastWindowPid > 0) rebind.put("window_pid", lastWindowPid);
                if (!lastCandidates.isEmpty()) rebind.put("candidates", candidateSnapshots());
                if (oldExited) {
                    rebind.put("observation", exitObservation(
                            previous, previousSeenAt, previousFirstSeenAt, previousGame, current, currentPid, null));
                }
                processIdentity = nextIdentity;
                firstProcessSeenAt = lastProcessSeenAt;
                everRunning = true;
                emit("game_pid_rebound", rebind);
            } else {
                if (previous > 0) {
                    boolean afterMoveBack = lastMoveBackAtMs > 0 && now - lastMoveBackAtMs <= MOVE_BACK_CRASH_WINDOW_MS;
                    if (afterMoveBack && sawMainOnTarget) {
                        moveBackCrashCount++;
                        moveBackTripped = true;
                    }
                    String exitContext = null;
                    if (afterMoveBack) {
                        exitContext = "after_move_back";
                    } else if (sawMainOnTarget && !leftTargetWithSdk
                            && ((current != null && current.displayId == 0 && target > 0) || pulledToPrimaryWithoutSdk)) {
                        exitContext = "pulled_to_primary_display";
                    } else if (!sawMainOnTarget && previousGame != null && previousGame.displayId == 0 && target > 0) {
                        exitContext = "initial_cross_display_transition";
                    }
                    emit("game_exited", fields("pid", previous,
                            "observation", exitObservation(previous, previousSeenAt, previousFirstSeenAt,
                                    previousGame, current, currentPid, exitContext)));
                }
                processIdentity = nextIdentity;
                firstProcessSeenAt = currentPid > 0 ? lastProcessSeenAt : 0L;
                if (currentPid > 0) {
                    everRunning = true;
                    recoveryFailed = false;
                    emit("game_started", fields("pid", currentPid));
                }
            }
        }

        Integer previousDisplay = previousGame == null ? null : previousGame.displayId;
        Integer currentDisplay = current == null ? null : current.displayId;
        if (previousDisplay == null ? currentDisplay != null : !previousDisplay.equals(currentDisplay)) {
            StackEntry reference = current != null ? current : previousGame;
            boolean pulledToPrimary = target > 0 && previousDisplay != null && previousDisplay == target
                    && currentDisplay != null && currentDisplay == 0;
            if (pulledToPrimary) {
                boolean hadSdk = foreignActivity != null || isSdkWindow(previousGame) || isSdkWindow(current);
                leftTargetWithSdk = hadSdk;
                if (!hadSdk && sawMainOnTarget) {
                    pulledToPrimaryWithoutSdk = true;
                }
            }
            if (currentDisplay != null && target >= 0 && currentDisplay == target) {
                windowBindingVerified = "window_session".equals(bindingSource);
            }
            JSONObject change = fields(
                    "from", previousDisplay == null ? JSONObject.NULL : previousDisplay,
                    "to", currentDisplay == null ? JSONObject.NULL : currentDisplay,
                    "stack_id", reference.stackId,
                    "task_id", reference.taskIdOf(config.packageName),
                    "target_display_id", target);
            if (pulledToPrimary) {
                change.put("after_sdk", leftTargetWithSdk);
            }
            emit("task_display_changed", change);
            moveAttempts = 0;
            moveGaveUp = false;
            settled = 0;
        }

        if (current != null && target >= 0 && current.displayId == target && isMain(current)) {
            sawMainOnTarget = true;
            if (currentPid > 0) {
                if (stableOnTargetSince < 0) {
                    stableOnTargetSince = now;
                } else if (now - stableOnTargetSince >= MOVE_BACK_HEALTHY_RESET_MS) {
                    moveBackCrashCount = 0;
                    moveBackTripped = false;
                    pulledToPrimaryWithoutSdk = false;
                    leftTargetWithSdk = false;
                }
            } else {
                stableOnTargetSince = -1;
            }
        } else {
            stableOnTargetSince = -1;
        }

        String foreign = isSdkWindow(current) ? current.topActivity : null;
        if (foreign == null ? foreignActivity != null : !foreign.equals(foreignActivity)) {
            if (foreignActivity != null) {
                emit("sdk_window_gone", fields("activity", foreignActivity, "duration_ms", now - foreignSince));
            }
            synchronized (stateLock) {
                foreignActivity = foreign;
            }
            foreignSince = now;
            manualNotified = false;
            if (foreign != null) {
                emit("sdk_window_shown", fields("activity", foreign, "display_id", current.displayId));
            }
        }
        int effectiveManualTimeoutMs = (target > 0 && current != null && current.displayId == target
                && config.virtualManualTimeoutMs > 0)
                ? config.virtualManualTimeoutMs
                : config.manualTimeoutMs;
        if (foreign != null && !manualNotified && now - foreignSince >= effectiveManualTimeoutMs) {
            manualNotified = true;
            emit("manual_action_required", fields("activity", foreign, "display_id", current.displayId,
                    "waited_ms", now - foreignSince));
        }

        checkMoveFrame(current, target, usable);
        boolean misplaced = current != null && target >= 0 && current.displayId != target;
        if (misplaced && config.autoMoveBack && !moveGaveUp) {
            if (foreign == null && isMain(current)) {
                if (moveBackTripped && current.displayId == 0) {
                    // 回迁虚拟屏刚引发过游戏跨屏自杀重启，熔断回迁争抢，避免反复 SIGKILL 死循环。
                    moveGaveUp = true;
                    settled = 0;
                    emit("move_back_failed", fields("reason", "game_exited_after_move_back",
                            "attempt", Math.max(1, moveBackCrashCount), "final", true,
                            "pulled_to_primary", pulledToPrimaryWithoutSdk, "elapsed_ms", 0));
                } else {
                    settled++;
                    if (settled >= config.settlePolls) {
                        settled = 0;
                        moveBack(current, target);
                        current = game;
                    }
                }
            } else {
                settled = 0;
            }
        } else {
            settled = 0;
        }

        checkStall(current, target, usable, platform.elapsedMs());
        checkRelaunch(current, currentPid, target);
    }

    private void moveBack(StackEntry entry, int target) throws Exception {
        moveAttempts++;
        long startedAt = platform.elapsedMs();
        int attempt = moveAttempts;
        emit("move_back_started", fields("stack_id", entry.stackId, "from", entry.displayId, "to", target, "attempt", attempt));
        String failure = null;
        StackEntry moved = null;
        try {
            platform.move(entry.stackId, target);
            long deadline = startedAt + config.moveTimeoutMs;
            while (platform.elapsedMs() < deadline) {
                StackEntry now = findGame(platform.stacks());
                if (now != null && now.displayId == target) {
                    moved = now;
                    break;
                }
                Thread.sleep(100);
            }
            if (moved == null) {
                failure = "task did not reach display " + target;
            }
        } catch (InterruptedException e) {
            throw e;
        } catch (Exception e) {
            failure = "move failed: " + Logger.describe(e);
        }
        if (failure != null) {
            boolean last = attempt >= config.maxMoveAttempts;
            moveGaveUp = last;
            emit("move_back_failed", fields("reason", failure, "attempt", attempt, "final", last,
                    "elapsed_ms", platform.elapsedMs() - startedAt));
            return;
        }
        synchronized (stateLock) {
            game = moved;
        }
        lastMoveBackAtMs = platform.elapsedMs();
        windowBindingVerified = false;
        long arrivalNs = platform.nanoTime();
        long arrivalSeq = host.latestSeq();
        long deadline = platform.elapsedMs() + config.moveTimeoutMs;
        emit("task_display_changed", fields("from", entry.displayId, "to", target, "stack_id", moved.stackId,
                "task_id", moved.taskIdOf(config.packageName), "target_display_id", target));
        if (target == host.currentDisplayId()) {
            pendingFrame = new PendingFrame(moved, attempt, startedAt, deadline, arrivalSeq, arrivalNs);
            focusMoveGeneration++;
            requestFocus(moved, target, "move_back");
            checkMoveFrame(moved, target, platform.interactive() && !platform.keyguardLocked());
        } else {
            moveSucceeded(moved, attempt, startedAt, null, false);
        }
    }

    private void checkMoveFrame(StackEntry current, int target, boolean usable) {
        PendingFrame pending = pendingFrame;
        if (pending == null) {
            return;
        }
        if (target != pending.task.displayId || target != host.currentDisplayId()
                || current == null || current.displayId != target || current.stackId != pending.task.stackId
                || current.taskIdOf(config.packageName) != pending.task.taskIdOf(config.packageName)) {
            pendingFrame = null;
            return;
        }
        boolean usableMain = usable && isMain(current);
        if (usableMain && pending.waitingForUsableMain) {
            // 以主 Activity 恢复可操作的时刻重新划边界，避开 SDK 和锁屏画面。
            pending.afterNs = platform.nanoTime();
            pending.afterSeq = host.latestSeq();
            requestFocus(current, target, "move_back");
        }
        pending.waitingForUsableMain = !usableMain;
        FrameSequencer.Frame frame = host.latestFrame(target);
        if (usableMain && frame != null
                && (frame.timestampComparable ? frame.isAfter(pending.afterNs) : frame.seq > pending.afterSeq)) {
            pendingFrame = null;
            moveSucceeded(current, pending.attempt, pending.startedAt, frame, pending.timedOut);
        } else if (!pending.timedOut && platform.elapsedMs() >= pending.deadline) {
            pending.timedOut = true;
            emit("move_back_frame_timeout", fields("stack_id", current.stackId, "task_id", current.taskIdOf(config.packageName),
                    "display_id", target, "attempt", pending.attempt, "elapsed_ms", platform.elapsedMs() - pending.startedAt));
        }
    }

    private void moveSucceeded(StackEntry moved, int attempt, long startedAt, FrameSequencer.Frame frame, boolean late) {
        moveAttempts = 0;
        emit("move_back_succeeded", fields("stack_id", moved.stackId, "task_id", moved.taskIdOf(config.packageName),
                "display_id", moved.displayId, "attempt", attempt, "elapsed_ms", platform.elapsedMs() - startedAt,
                "first_frame_seq", frame == null ? -1 : frame.seq, "late_frame", late,
                "frame_boundary", frame == null ? "none" : frame.timestampComparable ? "timestamp" : "sequence"));
    }

    private void checkStall(StackEntry current, int target, boolean usable, long now) {
        if (config.stallMs <= 0 || target < 0 || target != host.currentDisplayId() || !usable
                || current == null || current.displayId != target || !isMain(current)) {
            mainOnTargetSince = -1;
            synchronized (stateLock) {
                stalled = false;
            }
            return;
        }
        if (mainOnTargetSince < 0) {
            mainOnTargetSince = now;
        }
        FrameSequencer.Frame latest = host.latestFrame(target);
        long age = latest == null ? -1 : Math.max(0, now - latest.acquiredMs);
        boolean nowStalled = now - mainOnTargetSince >= config.stallMs && (latest == null || age >= config.stallMs);
        if (nowStalled != stalled) {
            synchronized (stateLock) {
                stalled = nowStalled;
            }
            emit(nowStalled ? "frames_stalled" : "frames_resumed", fields("age_ms", age, "display_id", target));
            if (nowStalled) {
                requestFocus(current, target, "frames_stalled");
            }
        }
    }

    /** 有的系统上游戏在没有焦点的屏里不渲染（MuMu 的 Android 12 如此），按配置把焦点切过去。 */
    private void requestFocus(StackEntry current, int target, String reason) {
        if (!running || !config.autoFocus || current.displayId != target
                || !isMain(current) || target != host.currentDisplayId()) {
            return;
        }
        try {
            // 移动任务或发送事件期间可能锁屏，注入前重新读电源状态。
            if (!platform.interactive() || platform.keyguardLocked()) {
                return;
            }
            if (config.focusRecovery) {
                emit("focus_recovery_needed", fields("display_id", target, "task_id", current.taskIdOf(config.packageName),
                        "reason", reason, "move_generation", focusMoveGeneration));
                return;
            }
            boolean delivered = host.focusDisplay(target);
            emit("focus_requested", fields("display_id", target, "reason", reason, "delivered", delivered));
        } catch (Exception e) {
            emit("focus_requested", fields("display_id", target, "reason", reason, "delivered", false,
                    "error", Logger.describe(e)));
        }
    }

    private void checkRelaunch(StackEntry current, int currentPid, int target) {
        if (!config.relaunch || !everRunning || current != null || currentPid > 0 || target < 0 || recoveryFailed) {
            return;
        }
        if (relaunches >= config.maxRelaunches) {
            recoveryFailed = true;
            emit("recovery_failed", fields("reason", "game exited " + (relaunches + 1) + " times", "relaunches", relaunches));
            return;
        }
        relaunches++;
        try {
            host.launch(config.component, target);
            emit("relaunched", fields("attempt", relaunches, "display_id", target));
        } catch (Exception e) {
            emit("relaunch_failed", fields("attempt", relaunches, "reason", Logger.describe(e)));
        }
    }

    private void emit(String type, JSONObject fields) {
        host.emit(type, fields);
    }

    private static JSONObject fields(Object... pairs) {
        JSONObject json = new JSONObject();
        try {
            for (int i = 0; i < pairs.length; i += 2) {
                json.put((String) pairs[i], pairs[i + 1]);
            }
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        return json;
    }
}
