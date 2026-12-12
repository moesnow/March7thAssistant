package top.m7a

import kotlinx.coroutines.flow.MutableStateFlow
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.IOException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

class FailedStartTest {
    @get:Rule val folder = TemporaryFolder()

    private val old = RunRecord("old", TaskId.ROUTINE, Privilege.ROOT, GameClient.CN, 10, "v1", "旧设备", result = "success")
    private val records = MutableStateFlow<RunRecord?>(old)
    private val state = MutableStateFlow(TaskState(
        task = TaskId.POWER, resultTask = old.task, phase = TaskPhase.SUCCEEDED, summary = "旧任务完成",
        steps = listOf(StepResult(StepId.DAILY, StepId.DAILY.pythonName, StepStatus.DONE)),
    ))
    private val logs = MutableStateFlow(listOf(logEntry(10, LogLevel.INFO, LogCategory.APP, "旧任务完成")))
    private val failed = FailedStart(TaskState(task = TaskId.POWER), "keyguard_locked", "设备已锁定", "v1")
    private val save: (RunRecord) -> Unit = { File(folder.root, "last-run.json").writeText(it.encodeLocal()) }

    @Test fun slowWritePublishesTheNewErrorButDoesNotExposeOldFiles() {
        val log = folder.newFile("last-run.log").apply { writeText(logs.value.single().toLogText()) }
        val diagnostics = RunDiagnostics(folder.root)
        diagnostics.append(logEntry(10, LogLevel.DEBUG, LogCategory.APP, "旧诊断"))
        val frames = folder.newFolder("frames")
        File(frames, "error-1.png").writeBytes(byteArrayOf(1))
        File(frames, "frames.json").writeText("""[{"file":"error-1.png","message":"旧画面"}]""")
        assertEquals(1, readFeedbackFrames(frames).size)

        failed.publish(state, records, logs)
        val worker = Executors.newSingleThreadExecutor()
        val release = CountDownLatch(1)
        try {
            val writing = worker.submit<RunRecord> {
                check(release.await(5, TimeUnit.SECONDS))
                failed.writeFiles("本轮设备", log, diagnostics, frames, save)
            }
            val pending = checkNotNull(records.value)
            assertNotEquals(old.id, pending.id)
            assertEquals(TaskId.POWER, pending.task)
            assertEquals("keyguard_locked", pending.result)
            assertEquals(TaskPhase.FAILED, state.value.phase)
            assertEquals(pending.task, state.value.resultTask)
            assertEquals(pending.result, state.value.errorCode)
            assertTrue(state.value.summary == null && state.value.steps.isEmpty())
            assertEquals("设备已锁定", logs.value.single().message)
            assertThrows(IllegalStateException::class.java) { pending.forFeedback(pending.id) }

            release.countDown()
            failed.finish(records, logs, writing.get(5, TimeUnit.SECONDS))
            val saved = checkNotNull(records.value.forFeedback(pending.id))
            assertEquals(saved, RunRecord.decode(saved.encode()))
            assertEquals(saved, RunRecord.decode(File(folder.root, "last-run.json").readText()))
            assertEquals(listOf("本轮设备", "设备已锁定"), logs.value.map { it.message })
            assertEquals(logs.value, log.readRunLog(10))
            assertTrue(diagnostics.files().isEmpty())
            assertTrue(readFeedbackFrames(frames).isEmpty())
            assertThrows(IllegalStateException::class.java) { saved.forFeedback(old.id) }
        } finally {
            release.countDown()
            worker.shutdownNow()
        }
    }

    @Test fun delayedCallbackCannotReplaceASecondFailureOrANewRun() {
        val diagnostics = RunDiagnostics(folder.root)
        val log = folder.newFile()
        val frames = folder.newFolder()
        failed.publish(state, records, logs)
        val first = failed.writeFiles("设备", log, diagnostics, frames, save)
        val next = FailedStart(TaskState(task = TaskId.REDEEM), "game_not_installed", "未安装客户端", "v1")
        next.publish(state, records, logs)
        failed.finish(records, logs, first)
        assertNotEquals(first.id, records.value?.id)
        assertEquals(next.record, records.value)
        assertEquals("未安装客户端", logs.value.single().message)

        val second = next.writeFiles("设备", log, diagnostics, frames, save)
        next.finish(records, logs, second)
        failed.finish(records, logs, null)
        assertEquals(second, records.value)
        assertEquals(log.readRunLog(10), logs.value)
        val running = old.copy(id = "new", result = null)
        records.value = running
        logs.value = emptyList()
        next.finish(records, logs, second)
        assertEquals(running, records.value)
        assertTrue(logs.value.isEmpty())
    }

    @Test fun fileFailureLeavesTheErrorVisibleWithoutAllowingStaleUploads() {
        failed.publish(state, records, logs)
        assertThrows(IOException::class.java) {
            failed.writeFiles("设备", folder.newFolder(), RunDiagnostics(folder.root), folder.newFolder(), save)
        }
        failed.finish(records, logs, null)
        assertEquals(FeedbackFiles.UNAVAILABLE, records.value?.feedbackFiles)
        assertEquals("设备已锁定", logs.value.single().message)
        assertThrows(IllegalStateException::class.java) { records.value.forFeedback(failed.record.id) }
    }

    @Test fun recordWriteFailureCannotMixTwoRunsAfterRestart() {
        val log = folder.newFile().apply { writeText("旧日志") }
        val file = File(folder.root, "last-run.json")
        val diagnostics = RunDiagnostics(folder.root)
        val frames = folder.newFolder()
        save(old)
        assertThrows(IOException::class.java) {
            failed.writeFiles("设备", log, diagnostics, frames) { throw IOException("no space") }
        }
        assertEquals(old, RunRecord.decode(file.readText()))
        assertEquals("旧日志", log.readText())

        assertThrows(IOException::class.java) {
            failed.writeFiles("设备", log, diagnostics, frames) {
                if (it.feedbackFiles == FeedbackFiles.READY) throw IOException("no space")
                save(it)
            }
        }
        val restored = checkNotNull(RunRecord.decode(file.readText()))
        assertEquals(failed.record.id, restored.id)
        assertEquals(FeedbackFiles.UNAVAILABLE, restored.feedbackFiles)
        assertEquals("设备已锁定", restored.restoredLogs { error("must not read shared log") }.single().message)
        assertThrows(IllegalStateException::class.java) { restored.forFeedback(restored.id) }
        assertTrue("feedback_incomplete" !in restored.encode())
    }
}
