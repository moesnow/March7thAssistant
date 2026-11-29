import unittest
from itertools import product
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

from tools.kitchen import (
    BULK_TRAYS,
    KITCHEN_EQUIPMENT,
    COUNTER_DROPS,
    Order,
    PARFAIT,
    REFERENCE_HEIGHT,
    REFERENCE_WIDTH,
    TRIPLE_FISH,
    TRIPLE_SCOOP,
    TRIPLE_TOFU,
    UNKNOWN_PLATE,
    _counter_fruit,
    _bulk_tray_orders,
    _counter_plan,
    _counter_stack_fallback,
    _equipment_orders,
    _customer_slot,
    _finished_prep_recipe,
    _is_assisted_cooking,
    _last_supply_order,
    _surplus_counter_plate,
    _wide_order_customer,
    is_open_kitchen,
)
from tools.kitchen_recipes import FISH, SCOOP, TOFU, stacked_ingredients


class KitchenRecipeTests(unittest.TestCase):
    def test_stack_preserves_ingredient_order(self):
        for ingredients in product((TOFU, FISH), repeat=3):
            with self.subTest(ingredients=ingredients):
                hsv = np.full((150, 126, 3), (0, 0, 233), dtype=np.uint8)
                for ingredient, bottom in zip(ingredients, (144, 96, 48)):
                    if ingredient == TOFU:
                        hsv[bottom - 40:bottom, 43:83] = (19, 190, 245)
                    else:
                        hsv[bottom - 32:bottom, 32:94] = (12, 200, 226)

                self.assertEqual(stacked_ingredients(hsv, 111), ingredients)
                hsv[:48] = (0, 0, 233)
                hsv[4:23, 45:74] = (19, 190, 245)
                self.assertEqual(stacked_ingredients(hsv, 111), ())

    def test_opening_reserve_has_a_fixed_right_slot_for_triple_fish(self):
        left, middle, right = COUNTER_DROPS
        self.assertEqual(_counter_plan(True), ((PARFAIT, left), (TRIPLE_FISH, right), (PARFAIT, middle)))
        self.assertEqual(_counter_plan(False), ((PARFAIT, left), (PARFAIT, middle), (PARFAIT, right)))

    def test_assisted_cooking_requires_the_active_banner(self):
        rgb = np.full((REFERENCE_HEIGHT, REFERENCE_WIDTH, 3), 255, dtype=np.uint8)
        image = Image.fromarray(rgb)
        with patch("tools.kitchen._read_label", side_effect=["5/6", "狂热时刻", "0/6"]):
            self.assertFalse(_is_assisted_cooking(image, rgb))
            self.assertTrue(_is_assisted_cooking(image, rgb))
            self.assertFalse(_is_assisted_cooking(image, rgb))

    def test_full_counter_only_discards_a_plate_beyond_current_demand(self):
        scoop_tofu = (TOFU, SCOOP)
        fish_tofu = (TOFU, FISH, TOFU)
        left, middle, right = (
            Order(*point, recipe) for point, recipe in zip(COUNTER_DROPS, (scoop_tofu, scoop_tofu, fish_tofu))
        )
        waiting = (Order(.91, .29, scoop_tofu), Order(.91, .42, TRIPLE_SCOOP), Order(.48, .29))
        self.assertEqual(_surplus_counter_plate((left, middle, right), waiting, PARFAIT), right)
        self.assertEqual(_surplus_counter_plate((left, middle, right), waiting + (right,), PARFAIT), left)
        self.assertIsNone(_surplus_counter_plate((left, right), waiting, PARFAIT))
        self.assertIsNone(_surplus_counter_plate((left, middle, right), (left,), None))
        unknown = tuple(Order(*point, UNKNOWN_PLATE) for point in COUNTER_DROPS)
        self.assertIsNone(_surplus_counter_plate(unknown, waiting, PARFAIT))

    def test_counter_recognizes_the_two_upper_and_one_lower_tofu_pieces(self):
        rgb = np.zeros((REFERENCE_HEIGHT, REFERENCE_WIDTH, 3), dtype=np.uint8)
        x, y = 466, 460
        rgb[y - 60:y - 35, x - 41:x - 11] = (245, 183, 68)
        rgb[y - 60:y - 35, x + 11:x + 40] = (245, 183, 68)
        rgb[y - 19:y + 12, x - 15:x + 16] = (245, 183, 68)
        plate = Order(x / REFERENCE_WIDTH, y / REFERENCE_HEIGHT, UNKNOWN_PLATE)
        self.assertEqual(_counter_stack_fallback(rgb, plate), TRIPLE_TOFU)
        rgb[y - 60:y - 35, x + 11:x + 40] = 0
        self.assertNotEqual(_counter_stack_fallback(rgb, plate), TRIPLE_TOFU)

    def test_untimed_wide_order_has_one_customer(self):
        rgb = np.zeros((REFERENCE_HEIGHT, REFERENCE_WIDTH, 3), dtype=np.uint8)
        rgb[135:315, 600:1085] = (230, 226, 225)
        self.assertFalse(is_open_kitchen(Image.fromarray(rgb)))
        rgb[540:638, 390:545] = (61, 115, 222)
        self.assertTrue(is_open_kitchen(Image.fromarray(rgb)))
        orders = tuple(Order(x, .33) for x in (.50, .58, .66, .74, .82))
        self.assertEqual([_customer_slot(order) for order in _wide_order_customer(orders)], [1] * 5)

    def test_wide_ingredient_order_uses_whole_trays_and_skips_checked_icons(self):
        hsv = np.full((REFERENCE_HEIGHT, REFERENCE_WIDTH, 3), (0, 0, 232), dtype=np.uint8)
        for x, hue in zip((639, 739, 840), (5, 109, 24)):
            hsv[194:265, x - 31:x + 31] = (hue, 173, 205)
        self.assertEqual(tuple(order.recipe for order in _bulk_tray_orders(hsv)), tuple(BULK_TRAYS))
        hsv[217:240, 624:652] = (79, 130, 200)
        self.assertEqual(tuple(order.recipe for order in _bulk_tray_orders(hsv)), tuple(BULK_TRAYS)[1:])

    def test_wide_equipment_order_uses_whole_devices_and_skips_checked_icons(self):
        hsv = np.full((REFERENCE_HEIGHT, REFERENCE_WIDTH, 3), (0, 0, 232), dtype=np.uint8)
        hsv[183:197, 649:821] = (0, 0, 70)
        hsv[203:252, 655:812] = (17, 160, 200)
        hsv[210:254, 910:930] = (92, 120, 190)
        hsv[210:254, 930:950] = (22, 140, 195)
        hsv[194:263, 1008:1054] = (7, 80, 215)
        hsv[204:256, 1095:1157] = (108, 120, 210)
        four_devices = tuple(KITCHEN_EQUIPMENT)
        self.assertEqual(tuple(order.recipe for order in _equipment_orders(hsv)), four_devices)
        hsv[219:239, 721:751] = (79, 130, 200)
        self.assertEqual(tuple(order.recipe for order in _equipment_orders(hsv)), four_devices[1:])

    def test_final_decoration_order_is_a_separate_supply_order(self):
        hsv = np.full((REFERENCE_HEIGHT, REFERENCE_WIDTH, 3), (0, 0, 225), dtype=np.uint8)
        hsv[194:213, 622:654] = (22, 84, 211)
        hsv[254:267, 611:666] = (89, 65, 140)
        self.assertEqual(tuple(order.recipe for order in _last_supply_order(hsv)), ("整盒装饰牌",))
        hsv[550:635, 402:535] = (101, 95, 207)
        self.assertFalse(_last_supply_order(hsv))

    def test_blue_plate_with_strawberry_color_still_needs_blueberries(self):
        hsv = np.zeros((134, 170, 3), dtype=np.uint8)
        hsv[40:95, 22:72] = (6, 180, 163)
        hsv[44:93, 96:140] = (105, 95, 222)
        self.assertFalse(_counter_fruit(hsv, 80, 75))
        hsv[50:76, 111:129] = (109, 180, 170)
        self.assertTrue(_counter_fruit(hsv, 80, 75))

    def test_prep_accepts_blueberries_partly_covered_by_sparkle(self):
        hsv = np.zeros((REFERENCE_HEIGHT, REFERENCE_WIDTH, 3), dtype=np.uint8)
        hsv[555:635, 590:736] = (105, 110, 235)
        hsv[570:612, 630:682] = (8, 70, 240)
        hsv[562:629, 597:630] = (6, 180, 190)

        def recipe():
            return _finished_prep_recipe(Image.fromarray(cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)))

        self.assertNotEqual(recipe(), PARFAIT)
        hsv[566:605, 687:696] = (109, 180, 170)
        self.assertEqual(recipe(), PARFAIT)

    def test_prep_recognizes_fish_between_two_tofu_pieces(self):
        hsv = np.zeros((REFERENCE_HEIGHT, REFERENCE_WIDTH, 3), dtype=np.uint8)
        hsv[529:635, 590:736] = (105, 110, 235)
        hsv[478:510, 641:688] = (22, 174, 225)
        hsv[584:620, 641:688] = (22, 150, 205)
        hsv[534:570, 609:710] = (11, 155, 190)

        def recipe():
            return _finished_prep_recipe(Image.fromarray(cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)))

        self.assertEqual(recipe(), (TOFU, FISH, TOFU))
        hsv[478:510, 641:688] = 0
        self.assertNotEqual(recipe(), (TOFU, FISH, TOFU))

    def test_two_ingredients_with_a_scoop_over_tofu(self):
        hsv = np.full((145, 132, 3), (0, 0, 234), dtype=np.uint8)
        hsv[98:136, 45:87] = (19, 190, 245)
        hsv[53:96, 41:91] = (9, 70, 240)
        self.assertEqual(stacked_ingredients(hsv, 122), (TOFU, SCOOP))
        hsv[53:96, 41:91] = (0, 0, 234)
        hsv[16:59, 41:91] = (9, 70, 240)
        self.assertEqual(stacked_ingredients(hsv, 122), ())

    def test_unlisted_pairs_are_generated_from_ingredients(self):
        colors_and_sizes = {
            TOFU: ((19, 190, 245), 42, 38),
            FISH: ((12, 200, 226), 65, 34),
            SCOOP: ((9, 70, 240), 49, 42),
        }
        for ingredients in product(colors_and_sizes, repeat=2):
            with self.subTest(ingredients=ingredients):
                hsv = np.full((145, 132, 3), (0, 0, 234), dtype=np.uint8)
                for ingredient, bottom in zip(ingredients, (136, 91)):
                    color, width, height = colors_and_sizes[ingredient]
                    left = (hsv.shape[1] - width) // 2
                    hsv[bottom - height:bottom, left:left + width] = color
                self.assertEqual(stacked_ingredients(hsv, 122), ingredients)

    def test_touching_fish_above_a_vertical_fish(self):
        hsv = np.full((105, 110, 3), (0, 0, 234), dtype=np.uint8)
        hsv[20:50, 7:103] = (12, 200, 226)
        hsv[49:89, 38:72] = (12, 200, 226)
        self.assertEqual(stacked_ingredients(hsv, 92), (FISH, FISH, FISH))
        hsv[50:] = (0, 0, 234)
        self.assertEqual(stacked_ingredients(hsv, 92), ())

    def test_compact_three_fish_on_the_counter_needs_the_lower_fish(self):
        hsv = np.full((93, 132, 3), (0, 0, 234), dtype=np.uint8)
        hsv[13:41, 7:125] = (12, 140, 148)
        hsv[40:74, 45:86] = (12, 140, 148)
        self.assertEqual(stacked_ingredients(hsv, 120, physical=True), TRIPLE_FISH)
        hsv[41:] = (0, 0, 234)
        self.assertNotEqual(stacked_ingredients(hsv, 120, physical=True), TRIPLE_FISH)
