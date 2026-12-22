import unittest

from autopilot_lane import slugify, word_count


class SlugifyTests(unittest.TestCase):
    def test_basic(self) -> None:
        self.assertEqual(slugify("Hello, World!"), "hello-world")

    def test_collapses_separators(self) -> None:
        self.assertEqual(slugify("  a__b  --  c  "), "a-b-c")

    def test_empty(self) -> None:
        self.assertEqual(slugify(""), "")


class WordCountTests(unittest.TestCase):
    def test_counts_words(self) -> None:
        self.assertEqual(word_count("one two  three\nfour"), 4)

    def test_empty(self) -> None:
        self.assertEqual(word_count("   "), 0)


if __name__ == "__main__":
    unittest.main()
