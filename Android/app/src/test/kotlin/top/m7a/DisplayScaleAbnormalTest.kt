package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DisplayScaleAbnormalTest {
    @Test
    fun parsesStructuredDetailsAndIgnoresMalformedJson() {
        assertNull(parseDisplayScaleDetails(null))
        assertNull(parseDisplayScaleDetails(""))
        assertNull(parseDisplayScaleDetails("not json"))

        val parsed = checkNotNull(
            parseDisplayScaleDetails(
                """{"template":"click_enter","score":0.676,"best_scale":0.95,"best_score":0.901,"crop_sharpness":919.4,"full_sharpness":115.1,"buffer_size":"960x540","downscale_factor":0.75,"power_save_mode":true,"eye_protect":true,"low_resolution_switch":true}"""
            )
        )
        assertEquals("click_enter", parsed.template)
        assertEquals(0.676, parsed.score!!, 0.0001)
        assertEquals(0.95, parsed.bestScale!!, 0.0001)
        assertEquals(0.901, parsed.bestScore!!, 0.0001)
        assertEquals("960x540", parsed.bufferSize)
        assertEquals(0.75, parsed.downscaleFactor!!, 0.0001)
        assertEquals(true, parsed.powerSaveMode)
        assertEquals(true, parsed.eyeProtect)
        assertEquals(true, parsed.lowResolutionSwitch)
    }

    @Test
    fun buildsDetectedDisplayCluesFromLiveAndReportedSignalsOnly() {
        assertEquals(emptyList<DisplayClue>(), detectedDisplayClues(null, powerSaveMode = false, colorCorrectionActive = false))
        assertEquals(
            emptyList<DisplayClue>(),
            detectedDisplayClues(DisplayScaleDetails(downscaleFactor = 1.0, powerSaveMode = false)),
        )

        val clues = detectedDisplayClues(
            DisplayScaleDetails(
                bufferSize = "896x504",
                downscaleFactor = 0.7,
                eyeProtect = true,
                lowResolutionSwitch = true,
            ),
            powerSaveMode = true,
            colorCorrectionActive = true,
        )
        assertEquals(
            listOf(
                DisplayClue.PowerSaveMode,
                DisplayClue.DownscaleFactor(0.7),
                DisplayClue.BufferSize("896x504"),
                DisplayClue.EyeProtect,
                DisplayClue.LowResolutionSwitch,
                DisplayClue.ColorCorrection,
            ),
            clues,
        )
    }

    @Test
    fun promptsOnConfirmedDegradedRenderingAndRespectsHonorPriorityAndExclusions() {
        assertTrue(shouldPromptDisplayScaleAbnormal(result = "display_scale_abnormal"))
        assertFalse(shouldPromptDisplayScaleAbnormal(result = "display_scale_abnormal", honorPromptShown = true))
        assertFalse(shouldPromptDisplayScaleAbnormal(result = "success", startupDisplayDegraded = true))
        assertFalse(shouldPromptDisplayScaleAbnormal(result = "game_start_timeout", startupDisplayDegraded = false))
        assertTrue(shouldPromptDisplayScaleAbnormal(result = "game_start_timeout", startupDisplayDegraded = true))
        assertFalse(shouldPromptDisplayScaleAbnormal(result = "touch_unresponsive", startupDisplayDegraded = true))

        // 启动期已检测到画面退化，用户提前手动停止也应提醒。
        assertTrue(shouldPromptDisplayScaleAbnormal(result = "stopped", startupDisplayDegraded = true))
        assertFalse(shouldPromptDisplayScaleAbnormal(result = "stopped", startupDisplayDegraded = false))
        assertFalse(
            shouldPromptDisplayScaleAbnormal(
                result = "stopped",
                startupDisplayDegraded = true,
                gameReadyReached = true,
            )
        )
        assertFalse(
            shouldPromptDisplayScaleAbnormal(
                result = "stopped",
                startupDisplayDegraded = true,
                manualLoginSeen = true,
            )
        )
        assertFalse(
            shouldPromptDisplayScaleAbnormal(
                result = "stopped",
                startupDisplayDegraded = true,
                inCloudQueue = true,
            )
        )
    }
}
