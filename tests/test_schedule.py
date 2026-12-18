"""Tests for the upload planner (app/platforms/schedule.py): Hijri dates, occasions, upload times. No network.

    uv run python -m unittest tests.test_schedule -v
"""

import unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.platforms import schedule as s

DHAKA = ZoneInfo("Asia/Dhaka")


def best(day: dict) -> dict:
    return next(s for s in day["slots"] if s["rank"] == 1)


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

    def test_western_dates(self):
        self.assertEqual(s._nth_weekday(2026, 11, 3, 4), date(2026, 11, 26))  # Thanksgiving
        self.assertEqual(s._nth_weekday(2027, 5, 6, 2), date(2027, 5, 9))  # US Mother's Day
        self.assertEqual(s._nth_weekday(2026, 2, 6, -1), date(2026, 2, 22))  # last Sunday
        self.assertIn("thanksgiving", {o["id"] for o in s.occasions_on(date(2026, 11, 26))})

    def test_radar_upcoming_by_region(self):
        us = {u["id"] for u in s.radar_upcoming("us", date(2027, 1, 20))}
        pk = {u["id"] for u in s.radar_upcoming("pk", date(2027, 1, 20))}
        self.assertIn("black_history", us)
        self.assertNotIn("black_history", pk)
        self.assertIn("mid_shaban", pk)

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
        top = best(p["days"][0])
        self.assertEqual(top["utc"], "14:00")  # the South Asia evening for a global English audience
        self.assertEqual(top["time"], "8:00 PM")

    def test_second_slot_reaches_other_viewers(self):
        p = s.plan("UTC", "global", 2, now=datetime(2026, 12, 14, 0, 0, tzinfo=ZoneInfo("UTC")), per_day=2)
        second = next(x for x in p["days"][1]["slots"] if x["rank"] == 2)
        self.assertIn("UK", second["why"])

    def test_four_a_day_cover_the_world(self):
        p = s.plan("Asia/Dhaka", "global", 7, now=datetime(2026, 12, 14, 0, 0, tzinfo=DHAKA), per_day=4)
        for d in p["days"]:
            slots = d["slots"]
            self.assertEqual(len(slots), 4)
            self.assertEqual([x["at"] for x in slots], sorted(x["at"] for x in slots))  # in time order
            ats = [datetime.fromisoformat(x["at"]) for x in slots]
            self.assertTrue(all((b - a).total_seconds() >= 4 * 3600 for a, b in zip(ats, ats[1:])))
            focus = {f for x in slots for f in x["focus"]}
            self.assertIn("pk", focus)  # South Asia's evening...
            self.assertTrue(focus & {"us", "usw"})  # ...and the US both get a time
            self.assertEqual(len({x["idea"]["topic"] for x in slots}), 4)  # a different idea for each upload
            for x in slots:
                if x["west"]:
                    self.assertTrue(x["idea"]["west"])

    def test_christmas_ideas_go_to_western_times(self):
        p = s.plan("Asia/Dhaka", "global", 1, start=date(2026, 12, 23),
                   now=datetime(2026, 12, 23, 0, 0, tzinfo=DHAKA), per_day=4)
        west = [x["idea"]["topic"] for x in p["days"][0]["slots"] if x["west"]]
        self.assertIn("Who is Isa (Jesus) in the Quran?", west)

    def test_same_times_every_day(self):
        now = datetime(2026, 12, 18, 10, 0, tzinfo=DHAKA)
        for per in (1, 2, 4, 6):
            p = s.plan("Asia/Dhaka", "global", 7, now=now, per_day=per, same=True)
            self.assertTrue(p["same"])
            clocks = {tuple(x["time"] for x in d["slots"]) for d in p["days"]}
            self.assertEqual(len(clocks), 1, per)  # one set of times, every day
            (times,) = clocks
            self.assertEqual(len(times), per)
            for d in p["days"]:
                self.assertEqual(sorted(x["rank"] for x in d["slots"]), list(range(1, per + 1)))
                self.assertEqual([x["at"] for x in d["slots"]], sorted(x["at"] for x in d["slots"]))
                self.assertTrue(all(x["idea"] and x["why"] for x in d["slots"]))
        four = s.plan("Asia/Dhaka", "global", 7, now=now, per_day=4, same=True)
        self.assertEqual([x["time"] for x in four["days"][0]["slots"]], ["12:00 AM", "7:00 AM", "4:00 PM", "8:00 PM"])
        self.assertEqual([x["past"] for x in four["days"][0]["slots"]], [True, True, False, False])
        self.assertFalse(any(x["past"] for x in four["days"][1]["slots"]))
        self.assertFalse(s.plan("Asia/Dhaka", "global", 7, now=now)["same"])
        # each day keeps its own score: the same time is stronger on some days
        self.assertGreater(len({x["score"] for d in four["days"] for x in d["slots"] if x["rank"] == 1}), 1)

    def test_times_work_around_what_is_scheduled(self):
        now = datetime(2026, 12, 18, 10, 0, tzinfo=DHAKA)
        taken = [datetime(2026, 12, 19 + k, h, 0, tzinfo=DHAKA).timestamp() for k in range(3) for h in (1, 6)]
        p = s.plan("Asia/Dhaka", "global", 7, now=now, per_day=4, taken=taken)
        for d in p["days"][1:4]:  # 1 AM and 6 AM are taken: 2 more, at least 4 hours from them
            self.assertEqual(len(d["slots"]), 2, d["label"])
            for x in d["slots"]:
                at = datetime.fromisoformat(x["at"])
                for h in (1, 6):
                    self.assertGreaterEqual(abs((at - at.replace(hour=h, minute=0)).total_seconds()), 4 * 3600)
        self.assertEqual(len(p["days"][4]["slots"]), 4)  # nothing scheduled that day
        self.assertEqual(sorted(x["rank"] for x in p["days"][1]["slots"]), [1, 2])
        full = s.plan("Asia/Dhaka", "global", 7, now=now, per_day=2, taken=taken)
        self.assertEqual(full["days"][1]["slots"], [])  # its 2 are scheduled
        same = s.plan("Asia/Dhaka", "global", 7, now=now, per_day=4, taken=taken, same=True)
        self.assertEqual(len(same["days"][1]["slots"]), 4)  # fixed times stay fixed

    def test_your_own_times(self):
        now = datetime(2026, 12, 18, 10, 0, tzinfo=DHAKA)
        mine = s.parse_times("23:30, 01:00,06:00,20:00,01:00")
        self.assertEqual(mine, [(1, 0), (6, 0), (20, 0), (23, 30)])
        p = s.plan("Asia/Dhaka", "global", 7, now=now, per_day=2, mine=mine, taken=[now.timestamp() + 3600])
        self.assertEqual((p["mode"], p["mine"]), ("mine", ["01:00", "06:00", "20:00", "23:30"]))
        for d in p["days"]:
            self.assertEqual([x["time"] for x in d["slots"]], ["1:00 AM", "6:00 AM", "8:00 PM", "11:30 PM"])
            self.assertEqual(sorted(x["rank"] for x in d["slots"]), [1, 2, 3, 4])
            best = min(d["slots"], key=lambda x: x["rank"])
            self.assertEqual(best["score"], max(x["score"] for x in d["slots"]))
        self.assertEqual([x["past"] for x in p["days"][0]["slots"]], [True, True, False, False])
        self.assertEqual(s.parse_times("07:05")[0], (7, 5))  # any minute, not only half hours
        self.assertEqual(s.plan("Asia/Dhaka", "global", 1, now=now, mine=[(7, 5)])["days"][0]["slots"][0]["time"], "7:05 AM")
        for bad in ("25:00", "7pm", "12:60", ",".join(f"{h:02d}:00" for h in range(13))):
            with self.assertRaises(ValueError, msg=bad):
                s.parse_times(bad)

    def test_a_days_times_stay_put_all_day(self):
        def today(h, m=0):
            return s.plan("Asia/Dhaka", "global", 1, now=datetime(2026, 12, 18, h, m, tzinfo=DHAKA))["days"][0]["slots"]
        start = [x["at"] for x in today(0)]
        self.assertEqual(len(start), 4)
        for h, m in ((8, 0), (9, 45), (11, 0), (21, 0)):
            self.assertEqual([x["at"] for x in today(h, m)], start, f"{h}:{m:02}")
        self.assertEqual([x["past"] for x in today(21)], [True, True, True, True])
        morning = datetime(2026, 12, 18, 9, 45, tzinfo=DHAKA)
        self.assertEqual([x["past"] for x in today(9, 45)], [datetime.fromisoformat(a) <= morning for a in start])
        self.assertIn(False, [x["past"] for x in today(9, 45)])
        p = s.plan("Asia/Dhaka", "global", 2, now=datetime(2026, 12, 18, 21, 0, tzinfo=DHAKA))
        self.assertTrue(p["days"][0]["heat"][0]["past"])
        self.assertFalse(any(x["past"] for x in p["days"][1]["slots"]))

    def test_ramadan_moves_time_after_iftar(self):
        p = s.plan("Asia/Karachi", "south_asia", 1, start=date(2027, 2, 15),
                   now=datetime(2027, 2, 15, 0, 0, tzinfo=ZoneInfo("Asia/Karachi")))
        hour = datetime.fromisoformat(best(p["days"][0])["at"]).hour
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
