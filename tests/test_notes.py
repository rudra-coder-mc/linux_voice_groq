"""Unit tests for voice notes parsing and newest-first formatting."""

import unittest

from whisper_typing.notes import (
    format_notes_newest_first,
    parse_recent_history,
    split_note_entries,
)


class TestNotes(unittest.TestCase):
    def test_empty_notes(self):
        self.assertEqual(split_note_entries(""), [])
        self.assertEqual(format_notes_newest_first(""), "")
        self.assertEqual(parse_recent_history(""), [])

    def test_splits_and_orders_newest_first(self):
        sample = (
            "[2026-12-27 10:00:00]\nFirst entry.\n\n"
            "[2026-12-27 10:05:12]\nSecond entry.\n"
        )
        entries = split_note_entries(sample)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0][1], "First entry.")
        self.assertEqual(entries[1][1], "Second entry.")

        formatted = format_notes_newest_first(sample)
        self.assertLess(formatted.index("Second entry."), formatted.index("First entry."))

        history = parse_recent_history(sample, max_items=1)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["time"], "10:05:12")
        self.assertEqual(history[0]["text"], "Second entry.")

    def test_unstructured_preamble_preserved(self):
        entries = split_note_entries("Just plain text without timestamps.")
        self.assertEqual(entries, [("", "Just plain text without timestamps.")])


if __name__ == "__main__":
    unittest.main()
