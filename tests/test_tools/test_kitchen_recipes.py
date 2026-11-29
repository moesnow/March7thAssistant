import unittest
from collections import deque
from itertools import product

import cv2
import numpy as np
from PIL import Image

from tools.kitchen import (
    COUNTER_DROPS,
    PARFAIT,
    PREP_PLATE,
    REFERENCE_HEIGHT,
    REFERENCE_WIDTH,
    TRIPLE_SCOOP,
    UNKNOWN_PLATE,
    Order,
    _counter_can_store,
    _counter_fruit,
    _finished_prep_recipe,
    _free_counter_drop,
    _idle_recipe,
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

    def test_idle_stock_fills_two_parfaits_and_two_combinations(self):
        mixed = (TOFU, FISH, TOFU)
        recent = deque([mixed, mixed, TRIPLE_SCOOP])
        first, second = tuple(Order(*point) for point in COUNTER_DROPS[:2])
        third = Order(*COUNTER_DROPS[2], mixed)

        self.assertEqual(_idle_recipe((first,), recent), PARFAIT)
        self.assertEqual(_idle_recipe((first, second), recent), mixed)
        self.assertEqual(_idle_recipe((first, second, third), recent), TRIPLE_SCOOP)
        self.assertIsNone(_idle_recipe((first, second, third, Order(*PREP_PLATE, TRIPLE_SCOOP)), recent))
        self.assertIsNone(_free_counter_drop(COUNTER_DROPS))

    def test_only_parfait_can_be_stored_twice(self):
        rare = (TOFU, SCOOP)
        first, second = tuple(Order(*point) for point in COUNTER_DROPS[:2])
        stored = (first, second, Order(*COUNTER_DROPS[2], rare))
        self.assertTrue(_counter_can_store(stored, PARFAIT))
        self.assertFalse(_counter_can_store(stored, rare))
        self.assertTrue(_counter_can_store(stored, TRIPLE_SCOOP))
        unknown = (first, second, Order(*COUNTER_DROPS[2], UNKNOWN_PLATE))
        self.assertFalse(_counter_can_store(unknown, rare))
        self.assertIsNone(_idle_recipe(unknown, deque([rare])))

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
