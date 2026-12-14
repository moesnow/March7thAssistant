package top.m7a.ui

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class UpdateNotesMarkdownTest {
    @Test
    fun parsesReleaseAnnouncementWithBoldLinkDividerAndBullets() {
        val markdown = """
            使用 **v2026.12.5 ～ v2026.12.7** 且提示「更新被阻塞」的用户，请参阅 [旧版本升级处理办法](https://m7a.top/docs/#/assets/docs/UpdateBlocked)。

            ***

            开拓者开拓者！本姑娘又从「不可知域」里回来啦！✨

            对啦对啦！**星铁 4.8 前瞻兑换码**已经公布啦！

            - macOS 任务运行期间自动阻止系统空闲睡眠 [#1576](https://github.com/moesnow/March7thAssistant/pull/1576) @ruizhengu
            - 改进「不可知域」下一区域入口查找
        """.trimIndent()

        val blocks = parseUpdateNoteMarkdown(markdown)
        assertEquals(5, blocks.size)
        assertEquals(
            NoteBlock.Paragraph(
                listOf(
                    NoteInline.Text("使用 "),
                    NoteInline.Bold(listOf(NoteInline.Text("v2026.12.5 ～ v2026.12.7"))),
                    NoteInline.Text(" 且提示「更新被阻塞」的用户，请参阅 "),
                    NoteInline.Link(
                        "https://m7a.top/docs/#/assets/docs/UpdateBlocked",
                        listOf(NoteInline.Text("旧版本升级处理办法")),
                    ),
                    NoteInline.Text("。"),
                ),
            ),
            blocks[0],
        )
        assertEquals(NoteBlock.Divider, blocks[1])
        assertEquals(
            NoteBlock.Paragraph(listOf(NoteInline.Text("开拓者开拓者！本姑娘又从「不可知域」里回来啦！✨"))),
            blocks[2],
        )
        assertEquals(
            NoteBlock.Paragraph(
                listOf(
                    NoteInline.Text("对啦对啦！"),
                    NoteInline.Bold(listOf(NoteInline.Text("星铁 4.8 前瞻兑换码"))),
                    NoteInline.Text("已经公布啦！"),
                ),
            ),
            blocks[3],
        )
        val list = blocks[4] as NoteBlock.BulletList
        assertEquals(2, list.items.size)
        assertEquals(
            listOf(
                NoteInline.Text("macOS 任务运行期间自动阻止系统空闲睡眠 "),
                NoteInline.Link(
                    "https://github.com/moesnow/March7thAssistant/pull/1576",
                    listOf(NoteInline.Text("#1576")),
                ),
                NoteInline.Text(" @ruizhengu"),
            ),
            list.items[0].inlines,
        )
    }

    @Test
    fun parsesHeadingsOrderedListsNestedInlineCodeAndCjkPunctuationBold() {
        val markdown = """
            ### 旧版本无法自动更新？别担心，可以无损升级！

            - **v2026.12.4 及更早版本：** 不受此次问题影响。

            1. 在更新阻塞提示中点击「取消」。
            2. 找到并双击 `March7th Updater.exe`。

            **注意：不要删除原安装目录中的 `userdata` 文件夹！** 里面保存着配置。

            对啦！之前送给开拓者的**「桌面分身」**也有新进展哦！
        """.trimIndent()

        val blocks = parseUpdateNoteMarkdown(markdown)
        assertEquals(5, blocks.size)
        assertEquals(
            NoteBlock.Heading(3, listOf(NoteInline.Text("旧版本无法自动更新？别担心，可以无损升级！"))),
            blocks[0],
        )
        assertEquals(
            NoteBlock.BulletList(
                listOf(
                    NoteListItem(
                        inlines = listOf(
                            NoteInline.Bold(listOf(NoteInline.Text("v2026.12.4 及更早版本："))),
                            NoteInline.Text(" 不受此次问题影响。"),
                        ),
                    ),
                ),
            ),
            blocks[1],
        )
        assertEquals(
            NoteBlock.OrderedList(
                listOf(
                    NoteListItem(number = 1, inlines = listOf(NoteInline.Text("在更新阻塞提示中点击「取消」。"))),
                    NoteListItem(
                        number = 2,
                        inlines = listOf(
                            NoteInline.Text("找到并双击 "),
                            NoteInline.Code("March7th Updater.exe"),
                            NoteInline.Text("。"),
                        ),
                    ),
                ),
            ),
            blocks[2],
        )
        assertEquals(
            NoteBlock.Paragraph(
                listOf(
                    NoteInline.Bold(
                        listOf(
                            NoteInline.Text("注意：不要删除原安装目录中的 "),
                            NoteInline.Code("userdata"),
                            NoteInline.Text(" 文件夹！"),
                        ),
                    ),
                    NoteInline.Text(" 里面保存着配置。"),
                ),
            ),
            blocks[3],
        )
        assertEquals(
            NoteBlock.Paragraph(
                listOf(
                    NoteInline.Text("对啦！之前送给开拓者的"),
                    NoteInline.Bold(listOf(NoteInline.Text("「桌面分身」"))),
                    NoteInline.Text("也有新进展哦！"),
                ),
            ),
            blocks[4],
        )
    }

    @Test
    fun parsesDividersHeadingsQuotesCodeBlocksAndNestedLists() {
        val markdown = """
            ## 标题二 ##
            #### 标题四
            ---
            * * *
            ___
            > **提示：** 引用第一行
            > - 引用里的列表

            ```bash
            # 代码里的井号不是标题
            echo **not bold**
            ```

            - 父项一
              - 子项 A
              - 子项 B
            - 父项二
              1. 第一步
              2. 第二步
        """.trimIndent()

        val blocks = parseUpdateNoteMarkdown(markdown)
        assertEquals(NoteBlock.Heading(2, listOf(NoteInline.Text("标题二"))), blocks[0])
        assertEquals(NoteBlock.Heading(4, listOf(NoteInline.Text("标题四"))), blocks[1])
        assertEquals(NoteBlock.Divider, blocks[2])
        assertEquals(NoteBlock.Divider, blocks[3])
        assertEquals(NoteBlock.Divider, blocks[4])

        val quote = blocks[5] as NoteBlock.Quote
        assertEquals(2, quote.blocks.size)
        assertTrue(quote.blocks[0] is NoteBlock.Paragraph)
        assertTrue(quote.blocks[1] is NoteBlock.BulletList)

        val code = blocks[6] as NoteBlock.CodeBlock
        assertEquals("bash", code.language)
        assertEquals("# 代码里的井号不是标题\necho **not bold**", code.code)

        val list = blocks[7] as NoteBlock.BulletList
        assertEquals(2, list.items.size)
        assertEquals(listOf(NoteInline.Text("父项一")), list.items[0].inlines)
        val nestedBullets = list.items[0].children.single() as NoteBlock.BulletList
        assertEquals(listOf("子项 A", "子项 B"), nestedBullets.items.map { (it.inlines.single() as NoteInline.Text).text })
        val nestedOrdered = list.items[1].children.single() as NoteBlock.OrderedList
        assertEquals(listOf(1, 2), nestedOrdered.items.map { it.number })
    }

    @Test
    fun handlesEmphasisStrikethroughCodeSpansAndEscapesSafely() {
        assertEquals(
            listOf(
                NoteInline.Italic(listOf(NoteInline.Text("斜体"))),
                NoteInline.Text(" "),
                NoteInline.Italic(listOf(NoteInline.Text("下划线斜体"))),
                NoteInline.Text(" "),
                NoteInline.Bold(listOf(NoteInline.Text("下划线加粗"))),
                NoteInline.Text(" "),
                NoteInline.Bold(listOf(NoteInline.Italic(listOf(NoteInline.Text("粗斜体"))))),
                NoteInline.Text(" "),
                NoteInline.Strike(listOf(NoteInline.Text("旧功能 ~ 已移除"))),
            ),
            parseNoteInlines("*斜体* _下划线斜体_ __下划线加粗__ ***粗斜体*** ~~旧功能 ~ 已移除~~"),
        )

        assertEquals(
            listOf(
                NoteInline.Italic(
                    listOf(
                        NoteInline.Bold(listOf(NoteInline.Text("bold"))),
                        NoteInline.Text(" and italic"),
                    ),
                ),
            ),
            parseNoteInlines("***bold** and italic*"),
        )

        assertEquals(
            listOf(
                NoteInline.Bold(
                    listOf(
                        NoteInline.Italic(listOf(NoteInline.Text("italic"))),
                        NoteInline.Text(" and bold"),
                    ),
                ),
            ),
            parseNoteInlines("***italic* and bold**"),
        )

        assertEquals(
            listOf(
                NoteInline.Bold(
                    listOf(
                        NoteInline.Text("bold "),
                        NoteInline.Italic(listOf(NoteInline.Text("italic"))),
                    ),
                ),
            ),
            parseNoteInlines("**bold *italic***"),
        )

        // 单词内下划线、分辨率乘号与 Windows 路径反斜杠保持原文。
        assertEquals(
            listOf(NoteInline.Text("Auto_Simulated_Universe、power_total、borrow_character_enable")),
            parseNoteInlines("Auto_Simulated_Universe、power_total、borrow_character_enable"),
        )
        assertEquals(
            listOf(NoteInline.Text("支持 1920*1080 和 2560*1440 分辨率，目录 Fhoe-Rail\\map")),
            parseNoteInlines("支持 1920*1080 和 2560*1440 分辨率，目录 Fhoe-Rail\\map"),
        )

        // 转义与多反引号行内代码。
        assertEquals(
            listOf(
                NoteInline.Text("*字面星号* "),
                NoteInline.Code("`nested` **raw**"),
            ),
            parseNoteInlines("\\*字面星号\\* `` `nested` **raw** ``"),
        )

        // 未闭合标记不吞掉后面的合法标记。
        assertEquals(
            listOf(
                NoteInline.Text("**未闭合 "),
                NoteInline.Italic(listOf(NoteInline.Text("斜体"))),
            ),
            parseNoteInlines("**未闭合 *斜体*"),
        )
    }

    @Test
    fun handlesFormattedLinksAutolinksCommentsBreaksAndRejectsUnsafeSchemes() {
        assertEquals(
            listOf(
                NoteInline.Link(
                    "https://example.com/path_(1)",
                    listOf(
                        NoteInline.Bold(listOf(NoteInline.Text("说明"))),
                        NoteInline.Text(" [v2]"),
                    ),
                ),
                NoteInline.Text(" "),
                NoteInline.Link("https://m7a.top", listOf(NoteInline.Text("https://m7a.top"))),
                NoteInline.Text(" 详见"),
                NoteInline.Link("https://m7a.top/docs/", listOf(NoteInline.Text("https://m7a.top/docs/"))),
                NoteInline.Text("。"),
            ),
            parseNoteInlines("""[**说明** [v2]](https://example.com/path_(1) "标题") <https://m7a.top> 详见https://m7a.top/docs/。"""),
        )

        // 非 https 协议不生成可点击链接。
        for (unsafe in listOf(
            "[脚本](javascript:alert(1))",
            "[本地](file:///etc/passwd)",
            "[意图](intent://scan/#Intent;end)",
            "[明文](http://example.com)",
        )) {
            val inlines = parseNoteInlines(unsafe)
            assertFalse(unsafe, inlines.any { it is NoteInline.Link })
        }

        // 行内注释与换行。
        assertEquals(
            listOf(
                NoteInline.Text("第一行"),
                NoteInline.LineBreak,
                NoteInline.Text("第二行"),
            ),
            parseNoteInlines("第一行<!-- 注释 --><br/>第二行"),
        )
    }

    @Test
    fun buildsAnnotatedStringWithNestedStylesAndLinks() {
        val opened = mutableListOf<String>()
        val colors = NoteTextColors(
            link = Color(0xFFC93A76),
            strong = Color(0xFF221A1E),
            codeText = Color(0xFF221A1E),
            codeBackground = Color(0xFFF8E4EA),
        )
        val inlines = parseNoteInlines(
            "请看 [**加粗链接**](https://m7a.top) **[外层加粗](https://m7a.top/b)** [`cmd`](https://m7a.top/c) 和 **重要 `userdata`** 以及 ~~[旧链接](https://m7a.top/old)~~ *斜体*",
        )

        val annotated = buildNoteAnnotatedString(inlines, colors) { opened += it }
        assertEquals("请看 加粗链接 外层加粗 cmd 和 重要 userdata 以及 旧链接 斜体", annotated.text)

        val links = annotated.getLinkAnnotations(0, annotated.length)
        assertEquals(4, links.size)
        val firstLink = links[0].item as LinkAnnotation.Url
        assertEquals("https://m7a.top", firstLink.url)
        firstLink.linkInteractionListener?.onClick(firstLink)
        assertEquals(listOf("https://m7a.top"), opened)

        // 链接内加粗应保留链接主色而不被 strong 覆盖。
        val boldInLink = annotated.spanStyles.first { it.start == links[0].start && it.item.fontWeight == FontWeight.Bold }
        assertEquals(Color.Unspecified, boldInLink.item.color)

        // 加粗包裹的链接保持链接可点击与加粗。
        val outerBoldLink = links[1].item as LinkAnnotation.Url
        assertEquals("https://m7a.top/b", outerBoldLink.url)
        assertEquals(colors.link, outerBoldLink.styles?.style?.color)
        assertTrue(annotated.spanStyles.any { it.start == links[1].start && it.item.fontWeight == FontWeight.Bold })

        // 链接内行内代码保留链接主色并带有等宽背景。
        val codeInLink = annotated.spanStyles.first { it.start == links[2].start && it.item.fontFamily == FontFamily.Monospace }
        assertEquals(Color.Unspecified, codeInLink.item.color)
        assertEquals(colors.codeBackground, codeInLink.item.background)

        // 行内代码带有等宽字体与背景色。
        val codeStart = annotated.text.indexOf("userdata")
        val codeSpan = annotated.spanStyles.first { it.start == codeStart && it.item.fontFamily == FontFamily.Monospace }
        assertEquals(colors.codeBackground, codeSpan.item.background)

        // 删除线中的链接同时保留下划线和删除线。
        val strikeLink = links[3].item as LinkAnnotation.Url
        assertEquals(
            TextDecoration.combine(listOf(TextDecoration.Underline, TextDecoration.LineThrough)),
            strikeLink.styles?.style?.textDecoration,
        )

        val italicStart = annotated.text.indexOf("斜体")
        assertTrue(annotated.spanStyles.any { it.start == italicStart && it.item.fontStyle == FontStyle.Italic })
    }

    @Test
    fun handlesCrlfReleaseBodyListContinuationsAndDeepNestingSafely() {
        val crlfBody = "使用 **v2026.12.5**\r\n\r\n***\r\n\r\n- 第一项\r\n  续行内容\r\n\r\n  第二段说明\r\n<!-- m7a:hide -->\r\n隐藏\r\n<!-- /m7a:hide -->"
        val blocks = parseUpdateNoteMarkdown(cleanUpdateNote(crlfBody))
        assertEquals(3, blocks.size)
        assertEquals(NoteBlock.Divider, blocks[1])
        val item = (blocks[2] as NoteBlock.BulletList).items.single()
        assertEquals(
            listOf(NoteInline.Text("第一项"), NoteInline.LineBreak, NoteInline.Text("续行内容")),
            item.inlines,
        )
        assertEquals(listOf(NoteBlock.Paragraph(listOf(NoteInline.Text("第二段说明")))), item.children)

        // 极端嵌套不会栈溢出。
        val deepQuote = "> ".repeat(20) + "内容"
        assertTrue(parseUpdateNoteMarkdown(deepQuote).isNotEmpty())
        val deepBold = "**".repeat(30) + "内容" + "**".repeat(30)
        assertTrue(parseNoteInlines(deepBold).isNotEmpty())
    }

    @Test
    fun parsesGfmAlertsWhilePreservingRegularBlockquotes() {
        val markdown = """
            > [!WARNING]
            > 使用 **v2026.12.5 ～ v2026.12.7**，请参阅 [处理办法](https://m7a.top/docs/#/assets/docs/UpdateBlocked)。

            > [!tip]
            > - 第一步
            > - 第二步

            > [!IMPORTANT]
            >
            > 第一段
            >
            > 第二段

            > [!CAUTION]
            > 勿删 `userdata`

            > [!NOTE]
            > 补充说明

            > 普通引用块

            > [!WARNING] 同行文字不算告警

            > [!WARNING]
        """.trimIndent()

        val blocks = parseUpdateNoteMarkdown(markdown)
        assertEquals(8, blocks.size)
        assertEquals(NoteAlertKind.WARNING, (blocks[0] as NoteBlock.Alert).kind)
        val tipAlert = blocks[1] as NoteBlock.Alert
        assertEquals(NoteAlertKind.TIP, tipAlert.kind)
        assertEquals(2, (tipAlert.blocks.single() as NoteBlock.BulletList).items.size)
        val importantAlert = blocks[2] as NoteBlock.Alert
        assertEquals(NoteAlertKind.IMPORTANT, importantAlert.kind)
        assertEquals(2, importantAlert.blocks.size)
        assertEquals(NoteAlertKind.CAUTION, (blocks[3] as NoteBlock.Alert).kind)
        assertEquals(NoteAlertKind.NOTE, (blocks[4] as NoteBlock.Alert).kind)
        assertTrue(blocks[5] is NoteBlock.Quote)
        assertTrue(blocks[6] is NoteBlock.Quote)
        assertTrue(blocks[7] is NoteBlock.Quote)
    }

    @Test
    fun parsesEntireRepositoryChangelogWithoutLeakingCommonMarkdownMarkers() {
        val changelog = File("../../assets/docs/Changelog.md")
        assertTrue("未找到更新日志文件: ${changelog.path}", changelog.isFile)
        val document = changelog.readText(Charsets.UTF_8)
        val sections = document.split(Regex("""(?m)^## """)).drop(1)
        assertTrue(sections.isNotEmpty())

        for (section in sections) {
            val header = section.substringBefore('\n').trim()
            val body = cleanUpdateNote(section.substringAfter('\n', ""))
            val blocks = parseUpdateNoteMarkdown(body)
            val plainTexts = collectPlainText(blocks)
            for (text in plainTexts) {
                assertFalse("$header 不应残留加粗标记: $text", text.contains("**"))
                assertFalse("$header 不应残留分隔线标记: $text", text.trim() == "***" || text.trim() == "---")
                assertFalse("$header 不应残留标题标记: $text", text.startsWith("### "))
            }
        }
    }

    private fun collectPlainText(blocks: List<NoteBlock>): List<String> = buildList {
        for (block in blocks) {
            when (block) {
                is NoteBlock.Heading -> collectInlineText(block.inlines, this)
                is NoteBlock.Paragraph -> collectInlineText(block.inlines, this)
                is NoteBlock.BulletList -> for (item in block.items) {
                    collectInlineText(item.inlines, this)
                    addAll(collectPlainText(item.children))
                }
                is NoteBlock.OrderedList -> for (item in block.items) {
                    collectInlineText(item.inlines, this)
                    addAll(collectPlainText(item.children))
                }
                is NoteBlock.Quote -> addAll(collectPlainText(block.blocks))
                is NoteBlock.Alert -> addAll(collectPlainText(block.blocks))
                NoteBlock.Divider, is NoteBlock.CodeBlock -> Unit
            }
        }
    }

    private fun collectInlineText(inlines: List<NoteInline>, out: MutableList<String>) {
        for (inline in inlines) {
            when (inline) {
                is NoteInline.Text -> out += inline.text
                is NoteInline.Bold -> collectInlineText(inline.children, out)
                is NoteInline.Italic -> collectInlineText(inline.children, out)
                is NoteInline.Strike -> collectInlineText(inline.children, out)
                is NoteInline.Link -> collectInlineText(inline.children, out)
                is NoteInline.Code, NoteInline.LineBreak -> Unit
            }
        }
    }
}
