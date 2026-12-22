package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class GameExitDiagnosisTest {
    @Test
    fun detectsVivoAndIqooBrandsCaseInsensitively() {
        assertTrue(isVivoDevice("vivo", "vivo"))
        assertTrue(isVivoDevice(" iQOO ", "vivo"))
        assertTrue(isVivoDevice("unknown", "VIVO"))
        assertFalse(isVivoDevice("HONOR", "HONOR"))
        assertFalse(isVivoDevice("OnePlus", "OnePlus"))
        assertFalse(isVivoDevice(null, null))
    }

    @Test
    fun parsesCompactGameExitDetailsJsonSafely() {
        val parsed = parseGameExitDetails(
            """{"category":"system_force_stop","basis":"near_last_seen_exit_record","reason":10,"status":0,"caller_hint":"vivo_abe","exit_context":"after_move_back","pulled_to_primary":true}""",
        )
        assertEquals(
            GameExitDetails(
                category = "system_force_stop",
                basis = "near_last_seen_exit_record",
                reason = 10,
                status = 0,
                callerHint = "vivo_abe",
                exitContext = "after_move_back",
                pulledToPrimary = true,
            ),
            parsed,
        )
        assertNull(parseGameExitDetails(null))
        assertNull(parseGameExitDetails(""))
        assertNull(parseGameExitDetails("not-json"))
    }

    @Test
    fun classifiesPrimaryPullLowMemoryVivoAndSystemForceStopWithClearPriority() {
        assertEquals(
            GameExitGuidance.PRIMARY_DISPLAY_PULL,
            classifyGameExitGuidance(GameExitDetails(exitContext = "after_move_back"), vivoDevice = true),
        )
        assertEquals(
            GameExitGuidance.PRIMARY_DISPLAY_PULL,
            classifyGameExitGuidance(GameExitDetails(exitContext = "pulled_to_primary_display"), vivoDevice = false),
        )
        assertEquals(
            GameExitGuidance.LOW_MEMORY,
            classifyGameExitGuidance(GameExitDetails(category = "system_kill", reason = 3), vivoDevice = true),
        )
        assertEquals(
            GameExitGuidance.VIVO_FORCE_STOP,
            classifyGameExitGuidance(GameExitDetails(category = "system_force_stop", callerHint = "vivo_abe"), vivoDevice = false),
        )
        assertEquals(
            GameExitGuidance.VIVO_FORCE_STOP,
            classifyGameExitGuidance(GameExitDetails(category = "system_force_stop", callerHint = "system_uid_1000"), vivoDevice = true),
        )
        assertEquals(
            GameExitGuidance.VIVO_FORCE_STOP,
            classifyGameExitGuidance(null, vivoDevice = true),
        )
        assertEquals(
            GameExitGuidance.SYSTEM_FORCE_STOP,
            classifyGameExitGuidance(GameExitDetails(category = "system_force_stop", callerHint = "miui_memory_service"), vivoDevice = false),
        )
        assertEquals(
            GameExitGuidance.NONE,
            classifyGameExitGuidance(GameExitDetails(category = "unknown"), vivoDevice = false),
        )
    }
}
