import unittest
from collections import deque
from itertools import product

import numpy as np

from tools.kitchen import COUNTER_DROPS, PARFAIT, PREP_PLATE, TRIPLE_SCOOP, Order, _free_counter_drop, _idle_recipe
from tools.kitchen_recipes import FISH, TOFU, stacked_ingredients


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
