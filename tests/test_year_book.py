"""The year book: which photos it takes, the songs' dates, and that the owner's own words stay."""
import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import year_book as yb


def photo(n, day, flags=0, w=4000, h=3000, kind=0, t=None):
    return [f"id{n}", f"sha{n}", day, w, h, kind, flags, 0, 0, 0, t if t is not None else n]


class Photos(unittest.TestCase):
    def ids(self, *a, **k):
        return [i[0] for i in yb.pick(*a, **k)]

    def test_one_a_day_spread_over_the_month(self):
        items = [photo(d * 10 + k, f"2026-03-{d:02}") for d in range(1, 31) for k in range(3)]
        got = yb.pick(items, set(), "2026-03")
        self.assertEqual(yb.SHOWN, len({i[2] for i in got}))
        self.assertLess(got[0][2], "2026-03-06")
        self.assertGreater(got[-1][2], "2026-03-25")

    def test_never_what_was_hidden_or_a_screenshot(self):
        items = [photo(1, "2026-03-01", yb.ARCHIVED), photo(2, "2026-03-02", yb.TRASHED), photo(3, "2026-03-03", yb.SCREENSHOT),
                 photo(4, "2026-03-04", yb.DAMAGED), photo(5, "2026-03-05", kind=1), photo(6, "2026-03-06", w=2400, h=1080), photo(7, "2026-04-01"), photo(8, "2026-03-08")]
        self.assertEqual(["id8"], self.ids(items, set(), "2026-03"))

    def test_the_album_comes_first_and_its_days_are_not_taken_twice(self):
        items = [photo(1, "2026-03-01"), photo(2, "2026-03-01"), photo(3, "2026-03-09", yb.SCREENSHOT), photo(4, "2026-03-20")]
        self.assertEqual(["id2", "id3", "id4"], self.ids(items, {"id2", "id3"}, "2026-03"))

    def test_an_archived_photo_stays_out_even_from_the_album(self):
        self.assertEqual([], self.ids([photo(1, "2026-03-01", yb.ARCHIVED)], {"id1"}, "2026-03"))

    def test_an_album_with_more_than_fit(self):
        items = [photo(d, f"2026-03-{d:02}") for d in range(1, 21)]
        self.assertEqual(yb.SHOWN, len(set(self.ids(items, {i[0] for i in items}, "2026-03"))))


class Words(unittest.TestCase):
    def test_what_the_owner_wrote_stays(self):
        kept = {"title": "Ours", "months": {"May": "The coast"}, "habits": {"Weigh": False}}
        got = yb.merged(kept, 2026, [{"name": "Weigh"}, {"name": "Read"}])
        self.assertEqual(("Ours", "The coast", ""), (got["title"], got["months"]["May"], got["months"]["June"]))
        self.assertEqual({"Weigh": False, "Read": True}, got["habits"])

    def test_song_days(self):
        self.assertEqual(datetime.date(2026, 10, 18), yb.song_date(263))
        self.assertEqual(datetime.date(2026, 1, 29), yb.song_date(1))

    def test_a_habits_month(self):
        habits = [{"id": "a", "name": "Read"}, {"id": "b", "name": "Never"}]
        entries = [{"habit": "a", "date": "2026-02-28", "done": True}, {"habit": "a", "date": "2026-02-01", "done": False}, {"habit": "a", "date": "2026-03-01", "done": True}]
        (name, days), = yb.habit_rows(entries, habits, 2026, 2)
        self.assertEqual(("Read", 28, 1, True), (name, len(days), sum(days), days[-1]))

    def test_names_are_written_as_text(self):
        got = yb.page(2026, {"title": "<b>", "months": {"May": "a<i>"}}, [("May", [], [(datetime.date(2026, 5, 1), "<x>", "&")], [])], None)
        self.assertNotIn("<x>", got)
        self.assertIn("&lt;x&gt;", got)
        self.assertIn("a&lt;i&gt;", got)
        self.assertNotIn("June", got)


if __name__ == "__main__":
    unittest.main()
