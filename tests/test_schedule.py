"""Tests for the upload planner (app/platforms/schedule.py): Hijri dates, occasions, upload times. No network.

    uv run python -m unittest tests.test_schedule -v
"""

import unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.platforms import schedule as s

DHAKA = ZoneInfo("Asia/Dhaka")


class HijriTest(unittest.TestCase):
    def test_known_dates(self):
        # Umm al-Qura: Rajab 1448 began Thu 10 Dec 2026; Sha'ban 9 Jan 2027; Ramadan 8 Feb 2027
        self.assertEqual(s.to_hijri(date(2026, 12, 10)), (1448, 7, 1))
        self.assertEqual(s.to_hijri(date(2026, 12, 14)), (1448, 7, 5))
        self.assertEqual(s.from_hijri(1448, 7, 27), date(2027, 1, 5))
        self.assertEqual(s.from_hijri(1448, 8, 1), date(2027, 1, 9))
        self.assertEqual(s.from_hijri(1448, 9, 1), date(2027, 2, 8))

    def test_round_trip_and_edges(self):
        for k in range(0, 3000, 37):
            d = date.fromordinal(s.FIRST_DAY.toordinal() + k)
            h = s.to_hijri(d)
            self.assertEqual(s.from_hijri(*h), d)
        self.assertIsNone(s.to_hijri(date(2020, 1, 1)))
        self.assertIsNone(s.from_hijri(1448, 7, 31))  # Rajab 1448 has 30 days at most


class OccasionsTest(unittest.TestCase):
    def test_days_around_14_dec_2026(self):
        names = lambda d: {o["id"] for o in s.occasions_on(d)}  # noqa: E731
        self.assertIn("monday_fast", names(date(2026, 12, 14)))
        self.assertEqual({"arabic_day", "jumuah"}, names(date(2026, 12, 18)))
        self.assertIn("white_days", names(date(2026, 12, 22)))  # 13 Rajab
        self.assertIn("isra_miraj", names(date(2027, 1, 5)))
        self.assertIn("ramadan_start", names(date(2027, 2, 8)))

    def test_upcoming_has_ramadan_and_lead(self):
        soon = {u["id"]: u for u in s.upcoming(date(2026, 12, 14))}
        self.assertEqual(soon["isra_miraj"]["in_days"], 22)
        self.assertEqual(soon["isra_miraj"]["start_posting"], "2026-12-29")
        self.assertEqual(soon["ramadan_start"]["in_days"], 56)

    def test_no_monday_fast_in_ramadan(self):
        self.assertNotIn("monday_fast", {o["id"] for o in s.occasions_on(date(2027, 2, 15))})


class PlanTest(unittest.TestCase):
    def test_seven_days_with_best_time(self):
        p = s.plan("Asia/Dhaka", "global", 7, now=datetime(2026, 12, 14, 9, 0, tzinfo=DHAKA))
        self.assertEqual(len(p["days"]), 7)
        for d in p["days"]:
            self.assertEqual(len(d["heat"]), 48)
            self.assertTrue(d["slots"])
            self.assertTrue(d["ideas"])
        best = p["days"][0]["slots"][0]
        self.assertEqual(best["utc"], "14:00")  # the South Asia evening for a global English audience
        self.assertEqual(best["time"], "8:00 PM")

    def test_second_slot_reaches_other_viewers(self):
        p = s.plan("UTC", "global", 2, now=datetime(2026, 12, 14, 0, 0, tzinfo=ZoneInfo("UTC")))
        second = p["days"][1]["slots"][1]
        self.assertIn("UK", second["why"])

    def test_past_times_are_skipped_today(self):
        p = s.plan("Asia/Dhaka", "global", 1, now=datetime(2026, 12, 14, 21, 0, tzinfo=DHAKA))
        for slot in p["days"][0]["slots"]:
            self.assertGreater(datetime.fromisoformat(slot["at"]), datetime(2026, 12, 14, 21, 0, tzinfo=DHAKA))
        self.assertTrue(p["days"][0]["heat"][0]["past"])

    def test_ramadan_moves_time_after_iftar(self):
        p = s.plan("Asia/Karachi", "south_asia", 1, start=date(2027, 2, 15),
                   now=datetime(2027, 2, 15, 0, 0, tzinfo=ZoneInfo("Asia/Karachi")))
        hour = datetime.fromisoformat(p["days"][0]["slots"][0]["at"]).hour
        self.assertGreaterEqual(hour, 19)  # never in the iftar dip

    def test_audience_changes_the_time(self):
        now = datetime(2026, 12, 14, 0, 0, tzinfo=ZoneInfo("UTC"))
        times = {a: s.plan("UTC", a, 1, now=now)["days"][0]["slots"][0]["utc"] for a in s.AUDIENCES}
        self.assertNotEqual(times["southeast_asia"], times["west"])

    def test_bad_input_falls_back(self):
        p = s.plan("Not/AZone", "nobody", 99)
        self.assertEqual(p["timezone"], "UTC")
        self.assertEqual(p["audience"]["id"], "global")
        self.assertEqual(len(p["days"]), 14)

    def test_slot_detail(self):
        d = s.slot_detail("2026-12-14T20:00:00+06:00")
        self.assertEqual(d["label"], "Your pick")
        self.assertGreater(d["score"], 90)


if __name__ == "__main__":
    unittest.main()
