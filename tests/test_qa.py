import unittest
from textbook_scanner.qa import phrase_check, error_rates


class QualityTests(unittest.TestCase):
    def test_missing_word_is_not_satisfied_by_part_of_another_word(self):
        result = phrase_check("Der Grund ist bekannt.", ["rund"])
        self.assertEqual(result["missing_phrases"], ["rund"])

    def test_phrase_recall_and_reading_order_are_separate(self):
        result = phrase_check("zwei eins", ["eins", "zwei"])
        self.assertEqual(result["phrase_recall"], 1)
        self.assertFalse(result["expected_order_retained"])

    def test_error_rates_use_a_real_reference_not_text_length(self):
        result = error_rates("Das ist ein Buch", "Das ist Buch")
        self.assertEqual(result["word_error_rate"], 0.25)
        self.assertEqual(result["character_error_rate"], 0.25)

    def test_absent_ground_truth_is_not_an_accuracy_score(self):
        self.assertIsNone(phrase_check("some text", [])["phrase_recall"])
