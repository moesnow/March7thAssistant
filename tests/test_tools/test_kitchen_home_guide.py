import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from tools import kitchen_home_guide as guide


# 在 1280×720 下录到的三处高亮位置及对应旁白。
PROGRESS = (841, 151, 1201, 213)
OBJECTIVES = (791, 211, 1202, 417)
OPEN = (936, 400, 1223, 606)
PROGRESS_TEXT = "这里显示的是我们的赶稿进"
OBJECTIVES_TEXT = "达成甜品店的经营目标，就能"
OPEN_TEXT = "都准备好啦，让我们正式开业"


def screen(*boxes):
    image = Image.new("RGB", (1280, 720), (107, 95, 84))
    draw = ImageDraw.Draw(image)
    for box in boxes:
        draw.rectangle(box, outline=(85, 226, 220), width=4)
    return image


class KitchenHomeGuideTests(unittest.TestCase):
    def test_each_narration_confirms_its_own_highlight_and_click_point(self):
        cases = (
            (PROGRESS, PROGRESS_TEXT, "home-guide-progress"),
            ((768, 79, 1275, 287), PROGRESS_TEXT, "home-guide-progress"),  # 边框正在收拢。
            (OBJECTIVES, OBJECTIVES_TEXT, "home-guide-objectives"),
            (OPEN, OPEN_TEXT, "home-guide-open"),
        )
        for box, words, name in cases:
            with self.subTest(box=box), patch.object(guide, "_read_label", return_value=words):
                frame = screen(box)
                self.assertEqual(guide.identify_home_guide(frame), name)
                x, y = guide.HOME_GUIDE_POINTS[name]
                self.assertTrue(box[0] < x * frame.width < box[2] and box[1] < y * frame.height < box[3])

    def test_ordinary_labels_and_a_different_highlight_do_not_advance(self):
        for box, text in ((OPEN, "开始营业"), (PROGRESS, "赶稿进度"), (OPEN, OBJECTIVES_TEXT), (OBJECTIVES, OPEN_TEXT)):
            with self.subTest(box=box, text=text), patch.object(guide, "_read_label", return_value=text):
                self.assertIsNone(guide.identify_home_guide(screen(box)))

    def test_normal_briefing_and_one_remaining_edge_need_no_ocr(self):
        frame = screen()
        for partial_frame in (frame, screen((841, 150, 1201, 153))):
            with patch.object(guide, "_read_label", return_value=PROGRESS_TEXT) as read:
                self.assertIsNone(guide.identify_home_guide(partial_frame))
                read.assert_not_called()

    def test_inconsistent_frame_never_selects_two_targets(self):
        def narration(image, box):
            return PROGRESS_TEXT if box[1] < .3 else OPEN_TEXT

        with patch.object(guide, "_read_label", side_effect=narration):
            self.assertIsNone(guide.identify_home_guide(screen(PROGRESS, OPEN)))
