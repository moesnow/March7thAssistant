package org.march7th.deviceservice;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.AccessDeniedException;
import java.nio.file.Files;
import java.nio.file.NoSuchFileException;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

public class ServiceLocksTest {
    @Rule
    public final TemporaryFolder folder = new TemporaryFolder();

    @Test
    public void usesFileLocksNormallyWhenLockDirectoryExists() throws Exception {
        Path root = folder.getRoot().toPath();
        Path instanceLock = root.resolve("m7a-device-service.lock");
        Path cleanupLock = root.resolve("m7a-device-service.cleanup.lock");
        FakePlatform platform = new FakePlatform();
        List<String> warnings = new ArrayList<>();

        Main.LockAcquisition first = Main.acquireInstanceLockHandle(
                instanceLock, cleanupLock, false, 4321, pid -> { }, platform, warnings::add);
        assertNotNull(first.lock);
        assertNull(first.fallbackDiagnostic);
        assertTrue(warnings.isEmpty());
        assertTrue(platform.boundSockets.isEmpty());

        try {
            Main.LockAcquisition second = Main.acquireInstanceLockHandle(
                    instanceLock, cleanupLock, false, 5678, pid -> { }, platform, warnings::add);
            assertNull(second.lock);
        } finally {
            first.lock.close();
        }

        assertEquals("4321\n" + Cleanup.HANDOFF_VERSION + "\n", Files.readString(instanceLock, StandardCharsets.UTF_8));

        Main.LockAcquisition third = Main.acquireInstanceLockHandle(
                instanceLock, cleanupLock, false, 5678, pid -> { }, platform, warnings::add);
        assertNotNull(third.lock);
        third.lock.close();
    }

    @Test
    public void fallsBackToAbstractSocketsWhenLockDirectoryIsMissing() throws Exception {
        Path missingDir = folder.getRoot().toPath().resolve("missing-tmp");
        Path instanceLock = missingDir.resolve("m7a-device-service.lock");
        Path cleanupLock = missingDir.resolve("m7a-device-service.cleanup.lock");
        FakePlatform platform = new FakePlatform();
        platform.paths.put(folder.getRoot().toPath(),
                ServiceLocks.PathInfo.existing(ServiceLocks.PathInfo.Kind.DIR, 0751, 0, 0));
        platform.paths.put(missingDir, ServiceLocks.PathInfo.missing());
        platform.paths.put(instanceLock, ServiceLocks.PathInfo.missing());
        List<String> warnings = new ArrayList<>();

        Main.LockAcquisition first = Main.acquireInstanceLockHandle(
                instanceLock, cleanupLock, false, 1001, pid -> { }, platform, warnings::add);
        assertNotNull(first.lock);
        assertNotNull(first.fallbackDiagnostic);
        assertTrue(first.fallbackDiagnostic, first.fallbackDiagnostic.contains("missing(ENOENT)"));
        assertTrue(first.fallbackDiagnostic, first.fallbackDiagnostic.contains(missingDir.toString()));
        assertEquals(1, warnings.size());
        assertTrue(platform.isBound(ServiceLocks.INSTANCE_SOCKET_NAME));
        assertFalse(platform.isBound(ServiceLocks.CLEANUP_SOCKET_NAME));

        try {
            Main.LockAcquisition concurrent = Main.acquireInstanceLockHandle(
                    instanceLock, cleanupLock, false, 1002, pid -> { }, platform, warnings::add);
            assertNull(concurrent.lock);
            assertNull(concurrent.fallbackDiagnostic);
        } finally {
            first.lock.close();
        }

        assertFalse(platform.isBound(ServiceLocks.INSTANCE_SOCKET_NAME));
        Main.LockAcquisition afterRelease = Main.acquireInstanceLockHandle(
                instanceLock, cleanupLock, false, 1003, pid -> { }, platform, warnings::add);
        assertNotNull(afterRelease.lock);
        afterRelease.lock.close();
    }

    @Test(timeout = 5000)
    public void abstractFallbackReleasesInstanceLockWhenCleanupIsBusyAndWaitsWhenReplacing() throws Exception {
        Path missingDir = folder.getRoot().toPath().resolve("missing-tmp");
        Path instanceLock = missingDir.resolve("m7a-device-service.lock");
        Path cleanupLock = missingDir.resolve("m7a-device-service.cleanup.lock");
        FakePlatform platform = new FakePlatform();
        platform.paths.put(missingDir, ServiceLocks.PathInfo.missing());
        platform.paths.put(instanceLock, ServiceLocks.PathInfo.missing());
        platform.paths.put(cleanupLock, ServiceLocks.PathInfo.missing());

        CountDownLatch workerHolding = new CountDownLatch(1);
        CountDownLatch releaseWorker = new CountDownLatch(1);
        List<String> cleanupWarnings = new ArrayList<>();
        FutureTask<Void> cleanupWorker = new FutureTask<>(() -> {
            CleanupHandoff.runWorker(cleanupLock, () -> {
                workerHolding.countDown();
                try {
                    assertTrue(releaseWorker.await(3, TimeUnit.SECONDS));
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new AssertionError(e);
                }
            }, platform, TimeUnit.SECONDS.toNanos(1), cleanupWarnings::add);
            return null;
        });
        Thread workerThread = new Thread(cleanupWorker, "fallback-cleanup-worker");
        workerThread.setDaemon(true);
        workerThread.start();
        try {
            assertTrue(workerHolding.await(2, TimeUnit.SECONDS));
            assertTrue(platform.isBound(ServiceLocks.CLEANUP_SOCKET_NAME));
            assertEquals(1, cleanupWarnings.size());

            // replace=false 不等待，且必须释放已拿到的主锁，避免下次重试自锁。
            Main.LockAcquisition busy = Main.acquireInstanceLockHandle(
                    instanceLock, cleanupLock, false, 2001, pid -> { }, platform, message -> { });
            assertNull(busy.lock);
            assertFalse(platform.isBound(ServiceLocks.INSTANCE_SOCKET_NAME));

            // replace=true 等待善后释放后接管。
            FutureTask<Main.LockAcquisition> waiting = new FutureTask<>(() -> Main.acquireInstanceLockHandle(
                    instanceLock, cleanupLock, true, 2002, pid -> { }, platform, message -> { }));
            Thread nextThread = new Thread(waiting, "fallback-next-instance");
            nextThread.setDaemon(true);
            nextThread.start();

            Thread.sleep(120);
            assertFalse(waiting.isDone());
            releaseWorker.countDown();
            cleanupWorker.get(2, TimeUnit.SECONDS);

            Main.LockAcquisition acquired = waiting.get(3, TimeUnit.SECONDS);
            assertNotNull(acquired.lock);
            acquired.lock.close();
        } finally {
            releaseWorker.countDown();
        }
    }

    @Test(timeout = 5000)
    public void cleanupWorkerRetriesAbstractLockUntilReleasedOrTimesOut() throws Exception {
        Path missingDir = folder.getRoot().toPath().resolve("missing-tmp");
        Path cleanupLock = missingDir.resolve("m7a-device-service.cleanup.lock");
        FakePlatform platform = new FakePlatform();
        platform.paths.put(missingDir, ServiceLocks.PathInfo.missing());
        platform.paths.put(cleanupLock, ServiceLocks.PathInfo.missing());

        Closeable existing = platform.bindAbstractSocket(ServiceLocks.CLEANUP_SOCKET_NAME);
        try {
            IOException timeout = assertThrows(IOException.class, () -> CleanupHandoff.runWorker(
                    cleanupLock, () -> { }, platform, TimeUnit.MILLISECONDS.toNanos(80), message -> { }));
            assertTrue(timeout.getMessage().contains("timed out"));
        } finally {
            existing.close();
        }

        Closeable brief = platform.bindAbstractSocket(ServiceLocks.CLEANUP_SOCKET_NAME);
        AtomicBoolean ran = new AtomicBoolean();
        Thread releaser = new Thread(() -> {
            try {
                Thread.sleep(100);
                brief.close();
            } catch (Exception ignored) {
                // 测试收尾
            }
        });
        releaser.setDaemon(true);
        releaser.start();

        CleanupHandoff.runWorker(cleanupLock, () -> ran.set(true), platform, TimeUnit.SECONDS.toNanos(2), message -> { });
        assertTrue(ran.get());
        assertFalse(platform.isBound(ServiceLocks.CLEANUP_SOCKET_NAME));
    }

    @Test
    public void refusesFallbackForDanglingSymlinkAndPermissionDenied() {
        Path tmp = folder.getRoot().toPath();
        Path lock = tmp.resolve("m7a-device-service.lock");
        FakePlatform platform = new FakePlatform();
        platform.paths.put(tmp, ServiceLocks.PathInfo.existing(ServiceLocks.PathInfo.Kind.DIR, 0771, 2000, 2000));
        platform.paths.put(lock, ServiceLocks.PathInfo.existing(ServiceLocks.PathInfo.Kind.SYMLINK, 0777, 2000, 2000));

        IOException enoent = new NoSuchFileException(lock.toString());
        assertFalse(ServiceLocks.canFallbackToAbstractSocket(lock, enoent, platform));

        platform.paths.put(lock, ServiceLocks.PathInfo.existing(ServiceLocks.PathInfo.Kind.FILE, 0600, 0, 0));
        assertFalse(ServiceLocks.canFallbackToAbstractSocket(lock, new AccessDeniedException(lock.toString()), platform));
        assertFalse(ServiceLocks.canFallbackToAbstractSocket(
                lock, new FileNotFoundException(lock + ": open failed: EACCES (Permission denied)"), platform));
        assertTrue(ServiceLocks.isEnoent(
                new FileNotFoundException(lock + ": open failed: ENOENT (No such file or directory)"), platform));
    }

    @Test
    public void refusesFallbackInMainWhenTargetIsSymlink() {
        Path missingDir = folder.getRoot().toPath().resolve("missing-tmp");
        Path instanceLock = missingDir.resolve("m7a-device-service.lock");
        Path cleanupLock = missingDir.resolve("m7a-device-service.cleanup.lock");
        FakePlatform platform = new FakePlatform();
        platform.paths.put(missingDir, ServiceLocks.PathInfo.existing(ServiceLocks.PathInfo.Kind.DIR, 0771, 2000, 2000));
        platform.paths.put(instanceLock, ServiceLocks.PathInfo.existing(ServiceLocks.PathInfo.Kind.SYMLINK, 0777, 2000, 2000));
        List<String> warnings = new ArrayList<>();

        assertThrows(NoSuchFileException.class, () -> Main.acquireInstanceLockHandle(
                instanceLock, cleanupLock, false, 3001, pid -> { }, platform, warnings::add));
        assertEquals(1, warnings.size());
        assertTrue(warnings.get(0), warnings.get(0).contains("symlink("));
        assertTrue(platform.boundSockets.isEmpty());
    }

    @Test
    public void propagatesUnexpectedBindFailureWithOriginalOpenErrorSuppressed() {
        Path missingDir = folder.getRoot().toPath().resolve("missing-tmp");
        Path instanceLock = missingDir.resolve("m7a-device-service.lock");
        Path cleanupLock = missingDir.resolve("m7a-device-service.cleanup.lock");
        FakePlatform platform = new FakePlatform();
        platform.paths.put(missingDir, ServiceLocks.PathInfo.missing());
        platform.paths.put(instanceLock, ServiceLocks.PathInfo.missing());
        platform.bindFailure = new IOException("socket denied");

        IOException failure = assertThrows(IOException.class, () -> Main.acquireInstanceLockHandle(
                instanceLock, cleanupLock, false, 3002, pid -> { }, platform, message -> { }));
        assertEquals("socket denied", failure.getMessage());
        assertEquals(1, failure.getSuppressed().length);
        assertTrue(failure.getSuppressed()[0] instanceof NoSuchFileException);
    }

    @Test
    public void cleanupFallbackDoesNotPolluteStdoutProtocol() throws Exception {
        Path missingDir = folder.getRoot().toPath().resolve("missing-tmp");
        Path cleanupLock = missingDir.resolve("m7a-device-service.cleanup.lock");
        FakePlatform platform = new FakePlatform();
        platform.paths.put(missingDir, ServiceLocks.PathInfo.missing());
        platform.paths.put(cleanupLock, ServiceLocks.PathInfo.missing());
        List<String> warnings = new ArrayList<>();

        PrintStream originalOut = System.out;
        ByteArrayOutputStream captured = new ByteArrayOutputStream();
        try {
            System.setOut(new PrintStream(captured, true, StandardCharsets.UTF_8));
            CleanupHandoff.runWorker(cleanupLock, () -> System.out.println(Cleanup.READY),
                    platform, TimeUnit.SECONDS.toNanos(1), warnings::add);
        } finally {
            System.setOut(originalOut);
        }

        assertEquals(Cleanup.READY, captured.toString(StandardCharsets.UTF_8).trim());
        assertEquals(1, warnings.size());
    }

    private static final class FakePlatform implements ServiceLocks.Platform {
        final Map<Path, ServiceLocks.PathInfo> paths = new HashMap<>();
        final Set<String> boundSockets = new HashSet<>();
        IOException bindFailure;

        synchronized boolean isBound(String name) {
            return boundSockets.contains(name);
        }

        @Override
        public ServiceLocks.PathInfo lstat(Path path) {
            ServiceLocks.PathInfo info = paths.get(path);
            return info != null ? info : ServiceLocks.PathInfo.missing();
        }

        @Override
        public synchronized Closeable bindAbstractSocket(String name) throws IOException {
            if (bindFailure != null) {
                throw bindFailure;
            }
            if (!boundSockets.add(name)) {
                throw new IOException("Address already in use");
            }
            return () -> {
                synchronized (FakePlatform.this) {
                    boundSockets.remove(name);
                }
            };
        }

        @Override
        public boolean isEnoent(Throwable error) {
            return false;
        }

        @Override
        public boolean isAddressInUse(Throwable error) {
            return false;
        }
    }
}
