"""Harvested high-rigor tests for `src/rate_limiter.py` and `src/csv_cleaner.py`."""

import unittest

from src.csv_cleaner import clean_score_records
from src.rate_limiter import SlidingWindowLimiter


class TestRateLimiterHarvested(unittest.TestCase):
    def test_init_validation_boundaries(self) -> None:
        with self.assertRaisesRegex(ValueError, "limit"):
            SlidingWindowLimiter(0, 10.0)
        with self.assertRaisesRegex(ValueError, "limit"):
            SlidingWindowLimiter(-2, 10.0)
        with self.assertRaisesRegex(ValueError, "window_seconds"):
            SlidingWindowLimiter(1, 0.0)
        with self.assertRaisesRegex(ValueError, "window_seconds"):
            SlidingWindowLimiter(1, -5.0)

    def test_sliding_window_exact_expiry_and_remaining(self) -> None:
        now = [100.0]
        limiter = SlidingWindowLimiter(limit=2, window_seconds=10.0, clock=lambda: now[0])

        self.assertEqual(limiter.remaining("k1"), 2)
        self.assertIs(limiter.allow("k1"), True)
        self.assertEqual(limiter.remaining("k1"), 1)

        now[0] = 105.0
        self.assertIs(limiter.allow("k1"), True)
        self.assertEqual(limiter.remaining("k1"), 0)
        # At limit -> denied (assertIs kills `return False -> return None` mutant)
        self.assertIs(limiter.allow("k1"), False)

        # Just before expiry (109.999): ts=100.0 > cutoff=99.999 -> still inside window
        now[0] = 109.999
        self.assertIs(limiter.allow("k1"), False)
        self.assertEqual(limiter.remaining("k1"), 0)

        # Exact window boundary (110.0): cutoff=100.0, ts=100.0 is NOT > 100.0 -> pruned!
        now[0] = 110.0
        self.assertEqual(limiter.remaining("k1"), 1)
        self.assertIs(limiter.allow("k1"), True)
        self.assertEqual(limiter.remaining("k1"), 0)

        # Separate keys are isolated
        self.assertIs(limiter.allow("k2"), True)
        self.assertEqual(limiter.remaining("k2"), 1)

    def test_empty_key_rejected(self) -> None:
        limiter = SlidingWindowLimiter(1, 5.0, clock=lambda: 0.0)
        with self.assertRaisesRegex(ValueError, "key"):
            limiter.allow("")
        with self.assertRaisesRegex(ValueError, "key"):
            limiter.remaining("")


class TestCsvCleanerHarvested(unittest.TestCase):
    def test_empty_and_whitespace_inputs(self) -> None:
        empty_expected = {
            "valid_count": 0,
            "dropped_count": 0,
            "duplicate_count": 0,
            "average_score": 0.0,
            "records": [],
        }
        self.assertEqual(clean_score_records(""), empty_expected)
        self.assertEqual(clean_score_records("   \n\t  "), empty_expected)

    def test_header_detection_boundaries_and_deduplication(self) -> None:
        csv_text = (
            "ID, Name , Score\n"
            " 1 , Alice , 0 \n"
            " 2 , Bob , 100 \n"
            " 1 , Alice Updated , 50 \n"
            " 3 , BadLow , -0.1 \n"
            " 4 , BadHigh , 100.1 \n"
            " 5 , BadText , N/A \n"
            " , MissingId , 80 \n"
            " 6 ,  , 80 \n"
            " short_row,only_two \n"
        )
        res = clean_score_records(csv_text)
        self.assertEqual(res["valid_count"], 2)
        self.assertEqual(res["dropped_count"], 6)
        self.assertEqual(res["duplicate_count"], 1)
        self.assertEqual(res["average_score"], 75.0)
        self.assertEqual(
            res["records"],
            [
                {"id": "1", "name": "Alice Updated", "score": 50.0},
                {"id": "2", "name": "Bob", "score": 100.0},
            ],
        )

    def test_no_header_and_all_rows_invalid(self) -> None:
        no_header = clean_score_records("10,Carol,82.5\n11,Dan,90.5\n")
        self.assertEqual(no_header["valid_count"], 2)
        self.assertEqual(no_header["dropped_count"], 0)
        self.assertEqual(no_header["average_score"], 86.5)

        all_bad = clean_score_records("id,name,score\n1,X,999\n2,Y,-5\n")
        self.assertEqual(all_bad["valid_count"], 0)
        self.assertEqual(all_bad["dropped_count"], 2)
        self.assertEqual(all_bad["average_score"], 0.0)


if __name__ == "__main__":
    unittest.main()
