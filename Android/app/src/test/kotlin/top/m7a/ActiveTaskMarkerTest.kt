package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Test
import top.m7a.ui.runTask

class ActiveTaskMarkerTest {
    private val state = TaskState(task = TaskId.POWER)
    private val started = RunRecord("run-1", TaskId.ROUTINE, Privilege.ROOT, GameClient.CN, 1_000, "test", "test")
    private val marker = ActiveTaskMarker(started.privilege, started.id)

    @Test fun markerRoundTripsAndStillReadsLegacyPrivileges() {
        for (privilege in Privilege.entries) {
            val current = ActiveTaskMarker(privilege, started.id)
            assertEquals(current, ActiveTaskMarker.decode(current.encode()))
            assertEquals(ActiveTaskMarker(privilege, null), ActiveTaskMarker.decode(privilege.name))
        }
    }

    @Test fun sameRunWithARecordedResultCanStillNeedAudioRecovery() {
        for (result in listOf("success", "stopped", "task_failed", "cleanup_pending", "runtime_error")) {
            val finished = started.copy(result = result, finishedAt = 2_000)
            val saved = RunRecord.decode(finished.encode())
            assertSame(result, state, state.withActiveMarker(ActiveTaskMarker.decode(marker.encode()), saved))
        }
    }

    @Test fun matchingUnfinishedRunIdentifiesOnlyTheInterruptedTask() {
        val interrupted = state.withActiveMarker(marker, started)
        assertEquals(TaskPhase.FAILED, interrupted.phase)
        assertEquals("interrupted", interrupted.errorCode)
        assertEquals(TaskId.ROUTINE, interrupted.runTask)
        assertEquals(TaskId.POWER, interrupted.task)
    }

    @Test fun missingLegacyOrMismatchedRecordsCannotIdentifyTheRunOrProveSuccess() {
        val previous = started.copy(id = "run-0", result = "success", finishedAt = 2_000)
        for (text in listOf(marker.encode(), "ROOT", "ROOT\n", "UNKNOWN\nrun-0", "ROOT\nrun-0\nextra")) {
            val interrupted = state.withActiveMarker(ActiveTaskMarker.decode(text), previous)
            assertEquals(text, "interrupted", interrupted.errorCode)
            assertNull(text, interrupted.runTask)
        }
        assertEquals("interrupted", state.withActiveMarker(marker, null).errorCode)
    }
}
