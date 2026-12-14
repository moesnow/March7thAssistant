package top.m7a.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import top.m7a.FeedbackFrameStatus
import top.m7a.FeedbackSources
import top.m7a.readFeedbackAttachments
import top.m7a.writeFeedbackZip
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.util.zip.ZipInputStream

class FeedbackNoticeTest {
    @get:Rule val folder = TemporaryFolder()

    @Test fun anOmittedFrameDiffersFromAnUnavailableOneEvenWhenBothFilesHaveNoScreenshots() {
        val dir = folder.newFolder()
        val log = folder.newFile().apply { writeText("test") }
        val index = File(dir, "frames.json")
        fun checkFile(selected: Boolean, expectFrame: Boolean, level: NoticeLevel) {
            val attachments = readFeedbackAttachments(dir)
            val selection = FeedbackFrameSelection(selected, attachments.frames.isNotEmpty())
            val output = ByteArrayOutputStream()
            val sources = FeedbackSources(null, log, emptyList(), attachments.frames, emptyMap(), "{}")
            writeFeedbackZip(output, sources, selection.withFrames)
            val missing = selection.missingFromPackage(attachments.status)
            val files = ZipInputStream(output.toByteArray().inputStream()).use { zip ->
                generateSequence { zip.nextEntry }.map { it.name }.toList()
            }
            assertTrue("run.log" in files)
            assertEquals(expectFrame, "frames/error-1.png" in files)
            assertEquals(level, FeedbackNotice.saved(Result.success(missing)).level)
            assertEquals(level.takeIf { it == NoticeLevel.WARNING }, FeedbackNotice.packed(missing)?.level)
        }
        checkFile(true, false, NoticeLevel.SUCCESS) // 本来没有截图
        index.writeText("""[{"file":"error-1.png"},{"file":"error-2.png"}]""")
        checkFile(true, false, NoticeLevel.WARNING) // 全部缺失
        File(dir, "error-1.png").writeBytes(byteArrayOf(1))
        checkFile(true, true, NoticeLevel.WARNING) // 部分缺失
        checkFile(false, false, NoticeLevel.SUCCESS) // 主动不附图
        File(dir, "error-2.png").writeBytes(byteArrayOf(2))
        checkFile(true, true, NoticeLevel.SUCCESS)
    }

    @Test fun saveUsesTheFilesAvailableAtWriteTimeAndStillRequiresSuccessfulClose() {
        val dir = folder.newFolder()
        val index = File(dir, "frames.json")
        index.writeText("""[{"file":"error-1.png"}]""")
        File(dir, "error-1.png").writeBytes(byteArrayOf(1))
        val preview = readFeedbackAttachments(dir)
        val selection = FeedbackFrameSelection(selected = true, hasPreview = preview.frames.isNotEmpty())
        assertEquals(FeedbackFrameStatus.AVAILABLE, preview.status)

        // 选择保存位置期间索引发生变化，这次实际打包时缺图。
        index.writeText("""[{"file":"error-2.png"}]""")
        val log = folder.newFile().apply { writeText("test") }
        fun save(output: ByteArrayOutputStream) = FeedbackNotice.saved(runCatching {
            output.use {
                val attachments = readFeedbackAttachments(dir)
                val sources = FeedbackSources(null, log, emptyList(), attachments.frames, emptyMap(), "{}")
                writeFeedbackZip(it, sources, selection.withFrames)
                selection.missingFromPackage(attachments.status)
            }
        })
        assertEquals(NoticeLevel.WARNING, save(ByteArrayOutputStream()).level)
        val failed = object : ByteArrayOutputStream() {
            override fun close() = throw IOException("close failed")
        }
        assertEquals(NoticeLevel.ERROR, save(failed).level)
    }

    @Test fun changedFilesDoNotOverrideTheSelectionOrHideAWriteFailure() {
        val selected = FeedbackFrameSelection(selected = true, hasPreview = true)
        assertTrue(selected.missingFromPackage(FeedbackFrameStatus.NONE))
        val loading = FeedbackFrameSelection(selected = true, hasPreview = false)
        assertFalse(loading.withFrames)
        assertTrue(loading.missingFromPackage(FeedbackFrameStatus.AVAILABLE))
        val omitted = FeedbackFrameSelection(selected = false, hasPreview = true)
        assertFalse(omitted.missingFromPackage(FeedbackFrameStatus.UNAVAILABLE))
        assertEquals(NoticeLevel.INFO, FeedbackNotice.CANCELED.level)
        assertEquals(NoticeLevel.ERROR, FeedbackNotice.saved(Result.failure(IOException())).level)
        assertEquals(NoticeLevel.ERROR, FeedbackNotice.PICKER_FAILED.level)
        assertEquals(NoticeLevel.ERROR, FeedbackNotice.SHARE_FAILED.level)
    }

    @Test fun systemCopyConfirmationOnlyReplacesSuccessOnAndroid13AndLater() {
        assertEquals(NoticeLevel.SUCCESS, FeedbackNotice.copied(true, 32)?.level)
        assertNull(FeedbackNotice.copied(true, 33))
        for (sdk in listOf(32, 33, 37)) {
            assertEquals(NoticeLevel.ERROR, FeedbackNotice.copied(false, sdk)?.level)
        }
    }
}
