package org.march7th.deviceservice;

import android.os.Handler;
import android.os.Looper;
import android.os.Process;

import org.json.JSONException;
import org.json.JSONObject;
import org.march7th.deviceservice.core.DeviceService;
import org.march7th.deviceservice.core.GameAudio;
import org.march7th.deviceservice.core.Logger;
import org.march7th.deviceservice.protocol.Handshake;
import org.march7th.deviceservice.protocol.Message;
import org.march7th.deviceservice.protocol.MessageCodec;
import org.march7th.deviceservice.protocol.Protocol;

import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/** APK 专用的单会话传输。首个连接通过 S1 握手后关闭监听，断线即善后并退出。 */
public final class AppServer {
    public static final String BUSY = "service_busy";
    public static final String ROOT_STDIN_READY = "M7A_APP_STDIN_READY";
    public static final String TRACE_PREFIX = "M7A_APP_TRACE ";
    private static final long START_TIMEOUT_NS = TimeUnit.SECONDS.toNanos(12);
    /** 慢请求最多记这么多条，设备持续卡顿时不刷屏。 */
    private static final int MAX_SLOW_TRACES = 30;

    private final ServerSocket listener;
    private final DeviceService service;
    private final Handshake handshake;
    private final AtomicBoolean stopping = new AtomicBoolean();
    private volatile Socket peer;
    private volatile boolean authenticated;
    private volatile RequestTrace inFlight;
    private volatile RequestTrace lastRequest;
    private int slowTraces;

    private AppServer(ServerSocket listener, DeviceService service, Handshake handshake) {
        this.listener = listener;
        this.service = service;
        this.handshake = handshake;
    }

    /** 在特权进程的 Looper 线程调用。一个进程只服务一轮任务。 */
    public static AppServer start(String apkPath, String token)
            throws IOException, InterruptedException, ReflectiveOperationException {
        Handshake handshake = new Handshake(token);
        if (!Main.acquireInstanceLock(false)) {
            throw new IOException(BUSY);
        }
        ServerSocket listener = new ServerSocket();
        try {
            listener.bind(new InetSocketAddress(InetAddress.getByAddress(new byte[]{127, 0, 0, 1}), 0), 4);
            listener.setSoTimeout(1000);
            // 安装后的 base.apk 同时提供 Cleanup 所需的 DEX。
            DeviceService service = new DeviceService(apkPath);
            AppServer server = new AppServer(listener, service, handshake);
            new Thread(server::serve, "m7a-app-loopback").start();
            new Handler(Looper.myLooper()).postDelayed(() -> {
                if (!server.authenticated) {
                    server.stop("no authenticated connection before startup deadline");
                }
            }, TimeUnit.NANOSECONDS.toMillis(START_TIMEOUT_NS));
            return server;
        } catch (IOException | RuntimeException | ReflectiveOperationException error) {
            listener.close();
            throw error;
        }
    }

    public int port() {
        return listener.getLocalPort();
    }

    /** App 重开时恢复音频，使用与正常运行相同的实例锁。 */
    public static void recoverAudio() throws IOException, InterruptedException {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5);
        while (!Main.acquireInstanceLock(false)) {
            if (!CleanupHandoff.pauseUntil(deadline)) {
                throw new IOException(BUSY);
            }
        }
        new GameAudio().restorePending();
    }

    /** 持有者断开时中断收发，等待正在处理的命令结束。 */
    private void stop(String reason) {
        if (!stopping.compareAndSet(false, true)) {
            return;
        }
        Logger.i("APK service stopping: " + reason);
        Thread guard = new Thread(() -> {
            try {
                Thread.sleep(8000);
                Logger.w("APK service cleanup exceeded 8000 ms; forcing exit");
                Runtime.getRuntime().halt(0);
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
        }, "m7a-app-exit-guard");
        guard.setDaemon(true);
        guard.start();
        try {
            listener.close();
        } catch (IOException ignored) {
            // 监听可能已在鉴权后关闭。
        }
        Socket socket = peer;
        if (socket != null) {
            try {
                socket.close();
            } catch (IOException ignored) {
                // 连接可能已断开。
            }
        }
    }

    private void serve() {
        long deadline = System.nanoTime() + START_TIMEOUT_NS;
        int exitCode = 0;
        try {
            while (!stopping.get() && System.nanoTime() < deadline) {
                try (Socket socket = listener.accept()) {
                    peer = socket;
                    if (stopping.get() || serveConnection(socket)) {
                        break;
                    }
                } catch (SocketTimeoutException ignored) {
                    // 没连上或未完成握手，仍受启动期限限制。
                } catch (IOException error) {
                    if (!stopping.get() && listener.isClosed()) {
                        Logger.i("APK session disconnected: " + Logger.describe(error) + requestSuffix());
                        break;
                    }
                } finally {
                    peer = null;
                }
            }
        } catch (Throwable error) {
            exitCode = 1;
            Logger.e("APK service loop failed" + requestSuffix(), error);
            error.printStackTrace(System.err);
        } finally {
            stop(service.shutdownRequested() ? "shutdown requested" : "control connection ended");
            service.close();
            System.exit(exitCode);
        }
    }

    private boolean serveConnection(Socket socket) throws IOException {
        socket.setTcpNoDelay(true);
        socket.setSoTimeout(1000);
        InputStream in = new BufferedInputStream(socket.getInputStream(), 8192);
        OutputStream out = new BufferedOutputStream(socket.getOutputStream(), 65536);
        Message hello = MessageCodec.read(in, Protocol.MAX_HANDSHAKE_HEADER_BYTES, 0);
        if (hello == null) {
            return false;
        }
        Handshake.Result result = handshake.check(hello.header);
        if (result == Handshake.Result.PROTOCOL_MISMATCH) {
            JSONObject error = Message.error(hello.header, Protocol.E_PROTOCOL_MISMATCH,
                    "this service speaks protocol " + Protocol.VERSION);
            try {
                error.put("protocol", Protocol.VERSION);
            } catch (JSONException ignored) {
                // 错误响应仍可发送。
            }
            MessageCodec.write(out, new Message(error));
        }
        if (result != Handshake.Result.OK) {
            return false;
        }
        authenticated = true;
        listener.close();
        socket.setSoTimeout(0);
        DeviceService.Session session = service.openSession(event -> { }, false);
        try (AppPreviewServer preview = AppPreviewServer.open(service, handshake)) {
            Message response = service.handle(session, hello);
            if (preview != null) {
                try {
                    response.header.put("preview_port", preview.port());
                } catch (JSONException ignored) {
                    // 预览不可用时仍继续运行任务。
                }
            }
            MessageCodec.write(out, response);
            while (!stopping.get() && !service.shutdownRequested()) {
                Message request = MessageCodec.read(in, Protocol.MAX_HEADER_BYTES, Protocol.MAX_REQUEST_PAYLOAD_BYTES);
                if (request == null) {
                    Logger.i("APK control connection EOF" + requestSuffix());
                    break;
                }
                RequestTrace trace = new RequestTrace(request.header, System.nanoTime());
                inFlight = trace;
                Message reply = service.handle(session, request);
                trace.handled(System.nanoTime(), reply.payloadLength);
                MessageCodec.write(out, reply);
                trace.written(System.nanoTime());
                inFlight = null;
                lastRequest = trace;
                if (trace.slow() && slowTraces < MAX_SLOW_TRACES) {
                    // 走 TRACE 行，App 运行中就记进诊断日志，没断开的慢请求也留得下。
                    slowTraces++;
                    System.out.println(TRACE_PREFIX + "slow request " + trace.describe(System.nanoTime()));
                    System.out.flush();
                }
            }
            return true;
        } finally {
            service.closeSession(session);
        }
    }

    /** 断开时正在处理或最近处理完的请求：卡在处理、卡在写回，还是一直没收到新请求。 */
    private String requestSuffix() {
        long now = System.nanoTime();
        RequestTrace current = inFlight;
        if (current != null) {
            return "; in flight " + current.describe(now);
        }
        RequestTrace last = lastRequest;
        return last == null ? "" : "; last " + last.describe(now);
    }

    /** Root 和 Shizuku 共用的 shell UID 入口。令牌走 stdin，关闭管道时结束租约。 */
    @SuppressWarnings("deprecation")
    public static void main(String[] args) {
        int uid = Process.myUid();
        boolean recoverAudioOnly = args.length == 2 && "--recover-audio".equals(args[1]);
        if (uid != Process.SHELL_UID || (args.length != 1 && !recoverAudioOnly)) {
            Logger.w("invalid app service entry: uid=" + uid + ", argc=" + args.length);
            System.exit(2);
        }
        Thread.setDefaultUncaughtExceptionHandler((thread, error) -> {
            Logger.e("uncaught exception in APK service thread " + thread.getName(), error);
            error.printStackTrace(System.err);
            Runtime.getRuntime().halt(1);
        });
        Looper.prepareMainLooper();
        if (recoverAudioOnly) {
            try {
                recoverAudio();
                System.exit(0);
            } catch (Exception error) {
                Logger.e("cannot recover game audio", error);
                System.exit(3);
            }
            return;
        }
        BufferedReader owner = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        try {
            System.out.println(ROOT_STDIN_READY);
            System.out.flush();
            // 连续轮转时 Shizuku 管道偶发残留空行，跳过空行再读真正的令牌，仍由 Handshake 严格校验。
            String token = null;
            for (int attempt = 0; attempt < 4; attempt++) {
                token = owner.readLine();
                if (token == null || !token.isEmpty()) break;
            }
            AppServer server = start(args[0], token);
            String lockFallback = Main.lockFallbackDiagnostic();
            if (lockFallback != null && !lockFallback.isEmpty()) {
                // DeviceProcess 会丢弃超过 512 字符的单行输出，这里预先收敛长度。
                String line = lockFallback.length() <= 420 ? lockFallback : lockFallback.substring(0, 417) + "...";
                System.out.println(TRACE_PREFIX + line);
            }
            System.out.println("M7A_APP_PORT " + server.port());
            System.out.flush();
            new Thread(() -> {
                String reason = "owner stdin EOF";
                try {
                    while (owner.read() != -1) {
                        // 管道保持打开即表示应用进程仍持有租约。
                    }
                } catch (IOException error) {
                    reason = "owner stdin failed: " + Logger.describe(error);
                } finally {
                    server.stop(reason);
                }
            }, "m7a-app-owner").start();
            Looper.loop();
        } catch (Exception error) {
            if (BUSY.equals(error.getMessage())) {
                System.out.println("M7A_APP_BUSY");
            }
            Logger.e("cannot start app service", error);
            System.exit(3);
        }
    }
}
