package org.march7th.deviceservice;

import java.io.Closeable;
import java.io.IOException;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.channels.OverlappingFileLockException;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;

/** 主进程的单实例锁之外，串行交接仍可能修改设备状态的子进程。 */
final class CleanupHandoff {
    static final Path LOCK_PATH = ServiceLocks.CLEANUP_LOCK_PATH;
    static final long WORKER_FALLBACK_TIMEOUT_NS = TimeUnit.SECONDS.toNanos(2);

    private CleanupHandoff() {
    }

    private static FileChannel open(Path path) throws IOException {
        return FileChannel.open(path, StandardOpenOption.CREATE, StandardOpenOption.READ, StandardOpenOption.WRITE);
    }

    /** 善后和备用恢复进程可以并存，新实例需要等两者都结束。 */
    static void runWorker(Path path, Runnable action) throws IOException {
        runWorker(path, action, null, WORKER_FALLBACK_TIMEOUT_NS, message -> { });
    }

    static void runWorker(Path path, Runnable action, Consumer<String> warn) throws IOException {
        runWorker(path, action, null, WORKER_FALLBACK_TIMEOUT_NS, warn);
    }

    static void runWorker(Path path, Runnable action, ServiceLocks.Platform platform, long fallbackTimeoutNs,
                          Consumer<String> warn) throws IOException {
        FileChannel channel;
        try {
            channel = open(path);
        } catch (IOException openError) {
            ServiceLocks.Platform active = platform != null ? platform : ServiceLocks.androidPlatform();
            String paths = ServiceLocks.describePaths(path, openError, active);
            if (!ServiceLocks.canFallbackToAbstractSocket(path, openError, active)) {
                warn.accept("cannot open cleanup lock (" + paths + ")");
                throw openError;
            }
            warn.accept("cleanup lock fell back to abstract socket (" + paths + ")");
            runWorkerAbstract(ServiceLocks.CLEANUP_SOCKET_NAME, action, active, openError, fallbackTimeoutNs);
            return;
        }
        try (FileChannel opened = channel) {
            FileLock lock = opened.lock(0, Long.MAX_VALUE, true);
            try {
                action.run();
            } finally {
                lock.release();
            }
        }
    }

    private static void runWorkerAbstract(String socketName, Runnable action, ServiceLocks.Platform platform,
                                          IOException openError, long timeoutNs) throws IOException {
        long deadlineNs = System.nanoTime() + Math.max(0L, timeoutNs);
        Closeable socket = null;
        while (socket == null) {
            try {
                socket = platform.bindAbstractSocket(socketName);
            } catch (IOException bindError) {
                if (!ServiceLocks.isAddressInUse(bindError, platform)) {
                    bindError.addSuppressed(openError);
                    throw bindError;
                }
                try {
                    if (!pauseUntil(deadlineNs)) {
                        bindError.addSuppressed(openError);
                        throw new IOException("timed out waiting for abstract cleanup lock " + socketName, bindError);
                    }
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    throw new IOException("interrupted waiting for abstract cleanup lock " + socketName, interrupted);
                }
            }
        }
        try {
            action.run();
        } finally {
            socket.close();
        }
    }

    /** 调用者持有主进程的单实例锁，取到排他锁后就可接管。 */
    static boolean awaitIdle(Path path, long deadlineNs) throws IOException, InterruptedException {
        return awaitIdle(path, deadlineNs, null, message -> { });
    }

    static boolean awaitIdle(Path path, long deadlineNs, ServiceLocks.Platform platform, Consumer<String> warn)
            throws IOException, InterruptedException {
        FileChannel channel;
        try {
            channel = open(path);
        } catch (IOException openError) {
            ServiceLocks.Platform active = platform != null ? platform : ServiceLocks.androidPlatform();
            String paths = ServiceLocks.describePaths(path, openError, active);
            if (!ServiceLocks.canFallbackToAbstractSocket(path, openError, active)) {
                warn.accept("cannot open cleanup handoff lock (" + paths + ")");
                throw openError;
            }
            warn.accept("cleanup handoff lock fell back to abstract socket (" + paths + ")");
            return awaitIdleAbstract(ServiceLocks.CLEANUP_SOCKET_NAME, deadlineNs, active, openError);
        }
        try (FileChannel opened = channel) {
            while (true) {
                FileLock lock;
                try {
                    lock = opened.tryLock();
                } catch (OverlappingFileLockException e) {
                    lock = null;
                }
                if (lock != null) {
                    lock.release();
                    return true;
                }
                if (!pauseUntil(deadlineNs)) {
                    return false;
                }
            }
        }
    }

    static boolean awaitIdleAbstract(String socketName, long deadlineNs, ServiceLocks.Platform platform,
                                     IOException openError) throws IOException, InterruptedException {
        while (true) {
            try {
                Closeable probe = platform.bindAbstractSocket(socketName);
                probe.close();
                return true;
            } catch (IOException bindError) {
                if (!ServiceLocks.isAddressInUse(bindError, platform)) {
                    if (openError != null) {
                        bindError.addSuppressed(openError);
                    }
                    throw bindError;
                }
                if (!pauseUntil(deadlineNs)) {
                    return false;
                }
            }
        }
    }

    static boolean pauseUntil(long deadlineNs) throws InterruptedException {
        long remaining = deadlineNs - System.nanoTime();
        if (remaining <= 0) {
            return false;
        }
        TimeUnit.NANOSECONDS.sleep(Math.min(remaining, 100_000_000L));
        return true;
    }
}
