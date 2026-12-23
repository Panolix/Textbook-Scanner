import unittest
from textbook_scanner.qa import dehyphenate_text, phrase_check, error_rates


class QualityTests(unittest.TestCase):
    def test_wrapped_fragments_are_not_automatically_compounds(self):
        for left, right in [
            ("Eu", "ropa"), ("Eu", "ropas"), ("Eu", "ropäischen"),
            ("eu", "ropäische"), ("eu", "ropäischen"), ("eu", "re"),
            ("eu", "rer"), ("Pre", "sident"), ("pre", "sent"), ("multi", "ple"),
            ("mid", "dle"), ("post", "poned"), ("us", "ing"), ("well", "ness"),
        ]:
            for wrap in ("-\n", "- \r\n ", "\u00ad\n"):
                with self.subTest(left=left, right=right, wrap=wrap):
                    self.assertEqual(dehyphenate_text(left + wrap + right), left + right)
        self.assertEqual(dehyphenate_text("EU-\nweit"), "EU-weit")
        self.assertEqual(dehyphenate_text("well-\nknown"), "well-known")
        self.assertEqual(dehyphenate_text("well\u00ad\nknown"), "wellknown")
        self.assertEqual(dehyphenate_text("Eu-\n\f\nropa"), "Eu-\n\f\nropa")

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

    def test_line_wraps_can_join_words_without_erasing_literal_hyphens(self):
        result = phrase_check(
            "Familien-\nmitglieder und Nord-\nSüd sowie Vor- und Nachteile",
            ["Familienmitglieder", "Nord-Süd", "Vornachteile", "mitglieder"],
        )
        self.assertEqual(result["missing_phrases"], ["Vornachteile", "mitglieder"])
        self.assertTrue(
            phrase_check(
                "Familien-\nmitglieder und Nord-\nSüd",
                ["Familienmitglieder", "Nord-Süd"],
            )["expected_order_retained"]
        )
