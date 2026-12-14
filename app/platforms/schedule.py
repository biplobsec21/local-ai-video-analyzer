"""Upload planner for an Islamic Shorts channel: the best upload times for the next days, the Islamic and other
occasions around them, and what to post.

No network and no model: everything here is worked out from the clock and fixed tables, so it is the same every time
for the same day. The live "trending on YouTube now" part is in youtube.trending() and is only joined in by the route.

How a time is scored
--------------------
The audience is a mix of regions (Pakistan, the Gulf, the UK, ...), each with a weight. For every region there is a
curve of how busy Shorts viewers are at each local hour (evening peak, a lunch bump, quiet nights), changed by:
  - the region's weekend (busier late mornings and afternoons),
  - Friday prayer in Muslim-majority regions (a dip around Jumu'ah),
  - Ramadan in that region (a dip at iftar, a late-evening peak, a suhoor bump).
A Short gets most of its first push in the hours after it goes up, so an upload time is scored by how busy the
audience is from 30 minutes to 3 hours after it, summed over the regions by weight. Times are given in the user's
own time zone, every half hour; the best one per day, and a second one at least 4 hours away from it, are picked.

Hijri dates use the Umm al-Qura calendar (Saudi Arabia), from a table made with ICU's calendar data. Many countries
start months by local moon sighting, often a day later (Pakistan, India, Bangladesh), so dates of occasions are
shown with that note.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# ---------- Hijri calendar (Umm al-Qura) ----------

# Gregorian date of the 1st of each Hijri month, from 1 Muharram 1447 to 1 Shawwal 1456 (ICU islamic-umalqura).
_FIRST_YEAR = 1447
_MONTH_STARTS = [date.fromisoformat(s) for s in """
2025-06-26 2025-07-26 2025-08-24 2025-09-23 2025-10-23 2025-11-22 2025-12-21 2026-01-20 2026-02-18 2026-03-20 2026-04-18 2026-05-18
2026-06-16 2026-07-15 2026-08-14 2026-09-12 2026-10-12 2026-11-11 2026-12-10 2027-01-09 2027-02-08 2027-03-09 2027-04-08 2027-05-07
2027-06-06 2027-07-05 2027-08-03 2027-09-02 2027-10-01 2027-10-31 2027-11-29 2027-12-29 2028-01-28 2028-02-26 2028-03-27 2028-04-26
2028-05-25 2028-06-24 2028-07-23 2028-08-22 2028-09-20 2028-10-19 2028-11-18 2028-12-17 2029-01-16 2029-02-14 2029-03-16 2029-04-15
2029-05-14 2029-06-13 2029-07-13 2029-08-12 2029-09-10 2029-10-09 2029-11-08 2029-12-07 2030-01-05 2030-02-04 2030-03-06 2030-04-04
2030-05-04 2030-06-03 2030-07-02 2030-08-01 2030-08-31 2030-09-29 2030-10-28 2030-11-27 2030-12-26 2031-01-24 2031-02-23 2031-03-24
2031-04-23 2031-05-23 2031-06-21 2031-07-21 2031-08-20 2031-09-18 2031-10-18 2031-11-16 2031-12-16 2032-01-14 2032-02-12 2032-03-13
2032-04-11 2032-05-11 2032-06-09 2032-07-09 2032-08-08 2032-09-06 2032-10-06 2032-11-05 2032-12-04 2033-01-03 2033-02-01 2033-03-03
2033-04-01 2033-04-30 2033-05-30 2033-06-28 2033-07-28 2033-08-27 2033-09-25 2033-10-25 2033-11-23 2033-12-23 2034-01-22 2034-02-20
2034-03-22 2034-04-20 2034-05-19 2034-06-18 2034-07-17 2034-08-16 2034-09-14 2034-10-14 2034-11-12 2034-12-12
""".split()]
FIRST_DAY, LAST_DAY = _MONTH_STARTS[0], _MONTH_STARTS[-1] - timedelta(days=1)

HIJRI_MONTHS = ["Muharram", "Safar", "Rabi al-Awwal", "Rabi al-Thani", "Jumada al-Ula", "Jumada al-Akhirah", "Rajab",
                "Sha'ban", "Ramadan", "Shawwal", "Dhul Qa'dah", "Dhul Hijjah"]
SACRED_MONTHS = {1, 7, 11, 12}


def to_hijri(d: date) -> tuple[int, int, int] | None:
    """(year, month, day) in the Umm al-Qura calendar, or None outside the table (mid-2025 to late 2034)."""
    if not FIRST_DAY <= d <= LAST_DAY:
        return None
    lo, hi = 0, len(_MONTH_STARTS) - 1
    while lo < hi:  # the last month start on or before d
        mid = (lo + hi + 1) // 2
        if _MONTH_STARTS[mid] <= d:
            lo = mid
        else:
            hi = mid - 1
    return _FIRST_YEAR + lo // 12, lo % 12 + 1, (d - _MONTH_STARTS[lo]).days + 1


def from_hijri(year: int, month: int, day: int) -> date | None:
    i = (year - _FIRST_YEAR) * 12 + month - 1
    if not 0 <= i < len(_MONTH_STARTS) - 1:
        return None
    d = _MONTH_STARTS[i] + timedelta(days=day - 1)
    return d if d < _MONTH_STARTS[i + 1] else None


def hijri_label(h: tuple[int, int, int] | None) -> str:
    return f"{h[2]} {HIJRI_MONTHS[h[1] - 1]} {h[0]}" if h else ""


# ---------- audience ----------

@dataclass(frozen=True)
class Region:
    id: str
    name: str
    tz: str
    weekend: tuple[int, ...]  # Python weekdays: Monday = 0 ... Sunday = 6
    muslim_majority: bool
    sighting_lag: int = 0  # days its Hijri months usually start after Umm al-Qura


REGIONS = {r.id: r for r in [
    Region("pk", "Pakistan", "Asia/Karachi", (5, 6), True, 1),
    Region("in", "India", "Asia/Kolkata", (6,), False, 1),
    Region("bd", "Bangladesh", "Asia/Dhaka", (4, 5), True, 1),
    Region("sa", "Saudi Arabia", "Asia/Riyadh", (4, 5), True),
    Region("ae", "UAE & Gulf", "Asia/Dubai", (5, 6), True),
    Region("eg", "Egypt & North Africa", "Africa/Cairo", (4, 5), True),
    Region("tr", "Turkey", "Europe/Istanbul", (5, 6), True),
    Region("ng", "Nigeria & West Africa", "Africa/Lagos", (5, 6), False),
    Region("id", "Indonesia", "Asia/Jakarta", (5, 6), True),
    Region("my", "Malaysia", "Asia/Kuala_Lumpur", (5, 6), True),
    Region("uk", "UK", "Europe/London", (5, 6), False),
    Region("eu", "Europe", "Europe/Paris", (5, 6), False),
    Region("us", "US & Canada East", "America/New_York", (5, 6), False),
    Region("usw", "US West", "America/Los_Angeles", (5, 6), False),
]}

# Who watches, by preset. "Global" is an English-language international Islamic channel: South Asia is the largest
# English-speaking Muslim audience, then the Gulf, the UK/US diaspora, Africa and Southeast Asia.
AUDIENCES = {
    "global": ("Global (English)", {"pk": 16, "in": 10, "bd": 10, "sa": 9, "ae": 4, "eg": 5, "tr": 2, "ng": 6, "id": 6,
                                    "my": 4, "uk": 9, "eu": 4, "us": 11, "usw": 4}),
    "south_asia": ("South Asia", {"pk": 40, "in": 25, "bd": 25, "ae": 5, "uk": 5}),
    "arab": ("Arab world", {"sa": 35, "ae": 15, "eg": 35, "tr": 5, "eu": 10}),
    "southeast_asia": ("Southeast Asia", {"id": 60, "my": 35, "sa": 5}),
    "west": ("UK, Europe & North America", {"uk": 30, "eu": 15, "us": 40, "usw": 15}),
    "africa": ("Africa", {"ng": 55, "eg": 35, "uk": 10}),
}
DEFAULT_AUDIENCE = "global"

# How busy Shorts viewers are at each local hour on a working day (1 = the evening peak). From the shape published
# studies report for short video: a morning rise, a lunch bump, then the strongest hours from about 7 to 10 PM.
_WEEKDAY = [0.34, 0.2, 0.12, 0.08, 0.08, 0.13, 0.22, 0.34, 0.42, 0.44, 0.45, 0.48, 0.56, 0.56, 0.5, 0.5, 0.55, 0.63,
            0.72, 0.84, 0.96, 1.0, 0.9, 0.6]


def activity(local: datetime, region: Region) -> float:
    """How busy this region's viewers are at this local moment, about 0 to 1.2."""
    h = local.hour + local.minute / 60
    i = int(h) % 24
    frac = h - int(h)
    a = _WEEKDAY[i] * (1 - frac) + _WEEKDAY[(i + 1) % 24] * frac
    wd = local.weekday()
    if wd in region.weekend:
        if 9 <= h < 18:
            a += 0.16  # free late mornings and afternoons
        if h >= 23 or h < 1.5:
            a += 0.1  # later nights
    elif (wd + 1) % 7 in region.weekend and (h >= 22 or h < 1):
        a += 0.08  # the night before the weekend
    if region.muslim_majority and wd == 4 and 12 <= h < 14.5:
        a *= 0.6  # Friday prayer
    if region.muslim_majority and 5 <= h < 6.5:
        a += 0.05  # after Fajr
    h_local = to_hijri(local.date() - timedelta(days=region.sighting_lag))
    if h_local and h_local[1] == 9:  # Ramadan
        if 17.5 <= h < 19.5:
            a *= 0.55  # iftar and Maghrib
        elif 20.5 <= h < 24:
            a = min(1.25, a + 0.15)  # after Isha and taraweeh
        elif 2.5 <= h < 5:
            a += 0.3  # suhoor
        elif 15 <= h < 17.5:
            a += 0.1  # waiting for iftar
    return a


def _window_score(when: datetime, weights: dict[str, float]) -> tuple[float, dict[str, float]]:
    """How strong an upload at `when` is: the audience's activity from 30 minutes to 3 hours later, by weight."""
    total = 0.0
    parts: dict[str, float] = {}
    samples = [when + timedelta(minutes=30 + 15 * k) for k in range(11)]
    for rid, w in weights.items():
        r = REGIONS[rid]
        tz = ZoneInfo(r.tz)
        a = sum(activity(s.astimezone(tz), r) for s in samples) / len(samples)
        parts[rid] = a
        total += w * a
    return total, parts


# ---------- occasions ----------

# Each occasion: when it is, how many days ahead to start posting about it, and what to post.
# kind: islamic (Hijri date), weekly, global (Gregorian date), month (Hijri month theme), season.
# Ideas are (format, topic, hook). References are only ones that are well known; check every claim with a
# qualified scholar before posting.

def _idea(fmt: str, topic: str, hook: str) -> dict:
    return {"format": fmt, "topic": topic, "hook": hook}


ISLAMIC = [
    # (month, first day, last day, id, name, lead days, note, ideas, hashtags)
    (1, 1, 1, "hijri_new_year", "Islamic New Year", 5, "1 Muharram: the Hijri year begins.",
     [_idea("Story", "The Hijrah to Madinah in 60 seconds", "Why does the Islamic year start with a journey?"),
      _idea("Reminder", "A new Hijri year: 3 intentions to set", "New year, same sins? Start here."),
      _idea("Text on b-roll", "The four sacred months (Quran 9:36)", "Allah named 4 months sacred. Do you know them?")],
     ["#islamicnewyear", "#hijri", "#muharram"]),
    (1, 9, 10, "ashura", "Day of Ashura", 6, "10 Muharram. Fasting the 9th and 10th is a sunnah.",
     [_idea("Story", "Musa (AS), Pharaoh and the parting of the sea", "The day Allah saved Musa from Pharaoh."),
      _idea("Reminder", "Fast Ashura: the reward the Prophet ﷺ mentioned (Muslim)", "One fast. A whole year of sins."),
      _idea("Checklist", "How to fast the 9th and 10th of Muharram", "Don't fast just one day: here's why.")],
     ["#ashura", "#muharram", "#fasting"]),
    (3, 12, 12, "mawlid", "12 Rabi al-Awwal", 7,
     "Many Muslims mark the Prophet's ﷺ birth today; others don't. Seerah content suits every viewer.",
     [_idea("Story", "The Prophet's ﷺ childhood in Makkah", "Orphaned at 6. Raised to change the world."),
      _idea("Character", "5 habits of the Prophet ﷺ you can start today", "His smile was charity. What else?"),
      _idea("Recitation", "Salawat on the Prophet ﷺ with translation", "Send salawat and Allah sends ten on you.")],
     ["#seerah", "#prophetmuhammad", "#sunnah"]),
    (7, 1, 1, "rajab_start", "Rajab begins", 3, "A sacred month (Quran 9:36). Two months to Ramadan.",
     [_idea("Reminder", "Rajab is a sacred month: what that means", "Deeds weigh more this month. Good and bad."),
      _idea("Countdown", "Rajab → Sha'ban → Ramadan: your 60-day plan", "Ramadan starts now, not on day one."),
      _idea("Myth check", "Is the popular Rajab dua authentic?", "You've seen this dua everywhere. Here's the truth.")],
     ["#rajab", "#sacredmonths", "#ramadanprep"]),
    (7, 27, 27, "isra_miraj", "Isra & Mi'raj", 7,
     "Commonly marked on 27 Rajab (the night before). The exact date isn't firmly established; the event is in "
     "Quran 17:1.",
     [_idea("Story", "The Night Journey: Makkah to Al-Aqsa to the heavens", "One night. A journey beyond the skies."),
      _idea("Lesson", "The gift of the Mi'raj: 5 daily prayers", "50 prayers became 5. Are you praying them?"),
      _idea("Recitation", "Surah Al-Isra 17:1 with translation", "Glory be to the One who took His servant by night.")],
     ["#israwalmiraj", "#shabemiraj", "#alaqsa"]),
    (8, 1, 1, "shaban_start", "Sha'ban begins", 3, "The month before Ramadan; the Prophet ﷺ fasted much of it.",
     [_idea("Reminder", "Sha'ban: the month people neglect (Nasa'i)", "Between Rajab and Ramadan, most forget this."),
      _idea("Checklist", "Make up missed fasts before Ramadan", "Still owe fasts from last Ramadan? 30 days left."),
      _idea("Countdown", "30 days to Ramadan: one habit a week", "Start these 4 habits now.")],
     ["#shaban", "#ramadan", "#ramadanprep"]),
    (8, 15, 15, "mid_shaban", "Mid-Sha'ban (Shab-e-Barat)", 5,
     "Widely marked in South Asia; scholars differ on special acts. Keep content to what is agreed: dua, "
     "forgiveness, repairing ties.",
     [_idea("Reminder", "Forgive before mid-Sha'ban: the hadith on grudges", "Don't let a grudge block your forgiveness."),
      _idea("Dua", "Duas for forgiveness with translation", "Say this tonight before you sleep."),
      _idea("Explainer", "Shab-e-Barat: what's agreed and what's debated", "Calm, honest answer in 60 seconds.")],
     ["#shabebarat", "#midshaban", "#forgiveness"]),
    (9, 1, 1, "ramadan_start", "Ramadan begins", 21, "Confirmed only by moon sighting the night before.",
     [_idea("Countdown", "Ramadan in N days: what to do this week", "Your Ramadan is decided before it starts."),
      _idea("Checklist", "First fast checklist: suhoor, niyyah, duas", "Save this for your first suhoor."),
      _idea("Dua", "Dua for seeing the new moon", "Say this when you see the Ramadan crescent.")],
     ["#ramadan", "#ramadan2027", "#ramadanmubarak"]),
    (9, 2, 20, "ramadan_days", "Ramadan", 0, "Daily series do best: one short per day at the same time.",
     [_idea("Daily series", "Ramadan day N: one ayah, one action", "Day N of 30. Today's ayah."),
      _idea("Dua", "Iftar dua with translation", "Say this before you break your fast."),
      _idea("Reminder", "Taraweeh tired? The reward of standing at night", "Whoever stands in Ramadan with faith...")],
     ["#ramadan", "#ramadanmubarak", "#iftar"]),
    (9, 21, 30, "last_ten", "Last 10 nights of Ramadan", 2, "Seek Laylat al-Qadr in the odd nights (Quran 97).",
     [_idea("Reminder", "Laylat al-Qadr: better than 1,000 months (Quran 97:3)", "83 years of worship in one night."),
      _idea("Dua", "Allahumma innaka 'afuwwun: the dua for tonight", "Aisha (RA) asked what to say tonight."),
      _idea("Checklist", "Odd-night plan for workers and students", "No time? Do these 5 things tonight.")],
     ["#laylatulqadr", "#last10nights", "#ramadan"]),
    (10, 1, 1, "eid_fitr", "Eid al-Fitr", 7, "1 Shawwal. Zakat al-Fitr is due before the Eid prayer.",
     [_idea("Checklist", "Eid sunnahs: what to do on Eid morning", "Before you leave for Eid prayer, do this."),
      _idea("Reminder", "Zakat al-Fitr: who pays and when", "Pay it before Eid prayer or it doesn't count."),
      _idea("Greeting", "Taqabbal Allahu minna wa minkum: Eid greeting", "Say this instead of just 'Eid Mubarak'.")],
     ["#eidalfitr", "#eidmubarak", "#eid"]),
    (10, 2, 30, "six_shawwal", "Six days of Shawwal", 0, "Fasting six days of Shawwal (Muslim).",
     [_idea("Reminder", "Six fasts of Shawwal: like fasting the whole year", "Ramadan + 6 = a full year (Muslim)."),
      _idea("Q&A", "Make-up fasts or Shawwal fasts first?", "The question everyone asks after Eid.")],
     ["#shawwal", "#sunnahfasting"]),
    (12, 1, 7, "dhul_hijjah", "First 10 days of Dhul Hijjah", 5, "The best days of the year (Bukhari).",
     [_idea("Reminder", "The best 10 days of the year start now", "Better than the last 10 nights of Ramadan?"),
      _idea("Checklist", "Dhul Hijjah: takbir, fasting, Qurbani rules", "Planning Qurbani? Don't cut your nails."),
      _idea("Story", "Ibrahim (AS) and the sacrifice", "The test that became Eid al-Adha.")],
     ["#dhulhijjah", "#hajj", "#takbeer"]),
    (12, 8, 8, "hajj", "Hajj begins", 3, "8 Dhul Hijjah: the days of Hajj begin.",
     [_idea("Explainer", "Hajj step by step in 60 seconds", "What pilgrims do each day of Hajj."),
      _idea("B-roll", "Labbaik Allahumma labbaik with translation", "2 million voices, one call.")],
     ["#hajj", "#makkah", "#labbaik"]),
    (12, 9, 9, "arafah", "Day of Arafah", 4, "9 Dhul Hijjah. Fasting it expiates two years (Muslim).",
     [_idea("Reminder", "Fast the Day of Arafah", "One fast for two years of sins (Muslim)."),
      _idea("Dua", "The best dua on Arafah", "The best dua is the dua of Arafah.")],
     ["#arafah", "#dayofarafah", "#dhulhijjah"]),
    (12, 10, 10, "eid_adha", "Eid al-Adha", 7, "10 Dhul Hijjah; the days of Tashriq follow (11–13).",
     [_idea("Checklist", "Qurbani rules in 60 seconds", "Before you sacrifice, check these rules."),
      _idea("Greeting", "Eid al-Adha takbir with translation", "Allahu akbar, Allahu akbar, la ilaha illallah..."),
      _idea("Story", "Ibrahim, Ismail and the ram", "The story behind every Eid al-Adha.")],
     ["#eidaladha", "#eidmubarak", "#qurbani"]),
]

MONTH_THEMES = {
    1: ("Muharram: a sacred month and the new Hijri year", ["Hijrah stories", "Ashura fasting", "fresh-start intentions"]),
    3: ("Rabi al-Awwal: the month of the Prophet's ﷺ birth", ["seerah stories", "sunnah habits", "salawat"]),
    7: ("Rajab: a sacred month, two months before Ramadan",
        ["Ramadan countdown", "making up missed fasts", "Isra & Mi'raj", "repentance (tawbah)"]),
    8: ("Sha'ban: the month to get ready for Ramadan", ["Ramadan prep", "sunnah fasting", "Quran goals"]),
    9: ("Ramadan", ["daily series", "iftar/suhoor duas", "Quran recitation", "Laylat al-Qadr"]),
    10: ("Shawwal: Eid and the six fasts", ["Eid sunnahs", "six fasts", "keeping Ramadan habits"]),
    11: ("Dhul Qa'dah: a sacred month before Hajj", ["Hajj preparation", "Ibrahim (AS) stories"]),
    12: ("Dhul Hijjah: Hajj and Eid al-Adha", ["the best 10 days", "Arafah", "Qurbani"]),
}

WEEKLY = {
    0: ("monday_fast", "Monday: sunnah fast", "The Prophet ﷺ fasted Mondays and Thursdays (Muslim, Tirmidhi).",
        [_idea("Reminder", "Fast tomorrow? Monday & Thursday fasting", "Deeds are shown to Allah on these 2 days.")],
        ["#sunnahfasting", "#monday"]),
    3: ("friday_eve", "Thursday: Friday eve", "Post Friday reminders this evening so they are spreading by Friday.",
        [_idea("Reminder", "Surah Al-Kahf on Friday: the reward", "Read this before Friday ends."),
         _idea("Reminder", "Send salawat tonight: the night of Jumu'ah", "Your salawat reaches him ﷺ.")],
        ["#jummah", "#surahkahf", "#salawat"]),
    4: ("jumuah", "Friday (Jumu'ah)", "The strongest day for Islamic content. Post before Jumu'ah in your main region.",
        [_idea("Reminder", "5 sunnahs of Friday most people miss", "Ghusl, early, Kahf... and this one."),
         _idea("Dua", "The hour on Friday when dua is answered", "Don't miss the last hour of Friday."),
         _idea("Greeting", "Jumu'ah Mubarak with a short ayah", "Share this with someone you love.")],
        ["#jummahmubarak", "#friday", "#jumuah"]),
}

GLOBAL = [
    # (month, day, id, name, lead days, note, ideas, hashtags)
    (2, 1, "hijab_day", "World Hijab Day", 3, "Personal hijab stories do well; keep it kind.",
     [_idea("Story", "Why I wear hijab: one sister's story", "She was told to take it off. She didn't."),
      _idea("Explainer", "Hijab in the Quran (24:31, 33:59)", "What the Quran actually says, in 40 seconds.")],
     ["#worldhijabday", "#hijab"]),
    (3, 15, "islamophobia_day", "International Day to Combat Islamophobia (UN)", 2, "Keep it positive and factual.",
     [_idea("Explainer", "Common myths about Islam, answered calmly", "You've heard these 3 myths. Here's the truth.")],
     ["#islam", "#endislamophobia"]),
    (12, 18, "arabic_day", "World Arabic Language Day (UN)", 3, "Learning Quranic Arabic is very searched.",
     [_idea("Lesson", "5 Arabic words you say in every salah", "You say them 17 times a day. Know what they mean?"),
      _idea("Lesson", "Learn the meaning of Al-Fatiha word by word", "The surah you recite most, finally understood.")],
     ["#arabic", "#learnarabic", "#quranicarabic"]),
    (12, 21, "longest_night", "Longest night of the year (north)", 2, "Long winter nights make tahajjud easier.",
     [_idea("Reminder", "The longest night of the year: pray tahajjud", "14 hours of night. Give Allah 10 minutes."),
      _idea("Lesson", "How to pray tahajjud in 60 seconds", "Never prayed tahajjud? Start tonight.")],
     ["#tahajjud", "#qiyam", "#winter"]),
    (12, 25, "christmas", "Christmas week: Jesus (Isa) in Islam", 5,
     "Searches for Jesus in Islam rise this week. Respectful, Quran-based explainers, no mockery.",
     [_idea("Explainer", "Who is Isa (Jesus) in the Quran?", "Muslims believe in Jesus. Here's how."),
      _idea("Recitation", "Surah Maryam 19:16–34 with translation", "The story of Maryam, as the Quran tells it."),
      _idea("Q&A", "Can Muslims say Merry Christmas? Scholars' views", "A calm answer to a common question.")],
     ["#isa", "#jesusinislam", "#maryam"]),
    (1, 1, "new_year", "New Year", 3, "A natural moment for reflection and goals.",
     [_idea("Reminder", "Surah Al-Asr: the surah about time", "Another year gone. This surah is about you."),
      _idea("Checklist", "5 Islamic goals for this year", "Resolutions that count on the Day of Judgement.")],
     ["#newyear", "#islamicreminder", "#goals"]),
]

SEASONS = {  # northern hemisphere, where most of the audience lives
    "winter": ((12, 1, 2), "Winter: long nights, short fasting days",
               [_idea("Reminder", "Short winter days: make up your missed fasts now", "The easiest fasts of the year."),
                _idea("Lesson", "Wudu in cold weather: wiping over socks", "Cold water? The sunnah makes it easier.")]),
    "summer": ((6, 7, 8), "Summer: long days, holidays",
               [_idea("Reminder", "Summer holidays: a Quran goal for the break", "8 weeks off. One goal.")]),
}

EVERGREEN = [
    _idea("Recitation", "Short surah with on-screen English translation", "Listen to this before you sleep."),
    _idea("Story", "A companion's story in 60 seconds", "He was the last person you'd expect to accept Islam."),
    _idea("Dua", "Dua for anxiety (Bukhari) with translation", "Feeling heavy? Say this."),
    _idea("Q&A", "Common 'Is it halal?' questions with scholars' answers", "Is this halal? Most people get it wrong."),
    _idea("Revert story", "How I found Islam: a short revert story", "I tried to prove the Quran wrong."),
    _idea("Reminder", "One ayah, one minute of reflection", "This ayah was revealed for moments like this."),
    _idea("Kids", "Prophet stories for kids, animated", "Tell your children this story tonight."),
    _idea("Nasheed", "Vocals-only nasheed clip with lyrics", "This nasheed will stay in your head all day."),
]


def _gregorian_hits(d: date) -> list[tuple]:
    return [g for g in GLOBAL if (g[0], g[1]) == (d.month, d.day)]


def occasions_on(d: date) -> list[dict]:
    """Occasions that fall on this day (Umm al-Qura for Hijri ones)."""
    out = []
    h = to_hijri(d)
    if h:
        for m, first, last, oid, name, lead, note, ideas, tags in ISLAMIC:
            if h[1] == m and first <= h[2] <= last:
                out.append({"id": oid, "kind": "islamic", "name": name, "note": note, "ideas": ideas, "hashtags": tags,
                            "lead": lead})
        if 13 <= h[2] <= 15:
            out.append({"id": "white_days", "kind": "islamic", "name": "White days (13–15)",
                        "note": "Fasting the 13th, 14th and 15th of each Hijri month is a sunnah.",
                        "ideas": [_idea("Reminder", "The white days: fast 3 days a month", "3 fasts a month = a year's reward.")],
                        "hashtags": ["#ayyamulbeed", "#sunnahfasting"], "lead": 1})
    for _m, _d, oid, name, lead, note, ideas, tags in _gregorian_hits(d):
        out.append({"id": oid, "kind": "global", "name": name, "note": note, "ideas": ideas, "hashtags": tags,
                    "lead": lead})
    w = WEEKLY.get(d.weekday())
    if w and not (w[0] == "monday_fast" and h and h[1] == 9):  # every day is a fast in Ramadan
        oid, name, note, ideas, tags = w
        out.append({"id": oid, "kind": "weekly", "name": name, "note": note, "ideas": ideas, "hashtags": tags, "lead": 0})
    return out


def upcoming(d: date, days: int = 75) -> list[dict]:
    """The next big occasions after d (not weekly ones, not the white days), each once, nearest first."""
    out, seen = [], set()
    for k in range(1, days + 1):
        x = d + timedelta(days=k)
        for o in occasions_on(x):
            if o["kind"] == "weekly" or o["id"] in ("white_days", "ramadan_days", "six_shawwal") or o["id"] in seen:
                continue
            seen.add(o["id"])
            out.append({**o, "date": x.isoformat(), "in_days": k, "hijri": hijri_label(to_hijri(x)),
                        "start_posting": (x - timedelta(days=o["lead"])).isoformat()})
    return out


def ideas_for(d: date, today: list[dict], soon: list[dict]) -> list[dict]:
    """What to post on day d, strongest first: today's occasions, what is coming up soon, the month, the season, then
    evergreen formats that rotate by day so each day differs."""
    out = []

    def add(idea: dict, why: str, tags: list[str]) -> None:
        if len(out) < 7 and all(i["topic"] != idea["topic"] for i in out):
            out.append({**idea, "why": why, "hashtags": tags})

    for o in sorted(today, key=lambda o: {"islamic": 0, "global": 1, "weekly": 2}[o["kind"]]):
        for i in o["ideas"]:
            add(i, f"Today: {o['name']}", o["hashtags"])
    for o in soon:
        if o["in_days"] <= max(o["lead"], 1):
            for i in o["ideas"][:2]:
                add(i, f"{o['name']} in {o['in_days']} day{'s' * (o['in_days'] != 1)}", o["hashtags"])
    h = to_hijri(d)
    ramadan = next((o for o in soon if o["id"] == "ramadan_start"), None)
    if ramadan and ramadan["in_days"] <= 70 and not (h and h[1] == 9):
        n = ramadan["in_days"]
        weeks = n // 7
        add(_idea("Countdown", f"Ramadan in {weeks} weeks: start one habit now" if weeks >= 2 else
                  f"Ramadan in {n} days: last-minute plan", f"Ramadan is {n} days away. Are you ready?"),
            f"Ramadan in {n} days", ["#ramadan", "#ramadanprep", "#ramadan2027"])
    if h and h[1] in MONTH_THEMES:
        theme, topics = MONTH_THEMES[h[1]]
        for o in ISLAMIC:
            if o[0] == h[1] and o[1] == 1 and o[3] in ("rajab_start", "shaban_start"):
                for i in o[7][:2]:
                    add(i, theme, o[8])
    for key, (months, title, ideas) in SEASONS.items():
        if d.month in months:
            add(ideas[d.toordinal() % len(ideas)], title, ["#islamicreminder", f"#{key}"])
    start = d.toordinal() % len(EVERGREEN)
    for k in range(len(EVERGREEN)):
        add(EVERGREEN[(start + k) % len(EVERGREEN)], "Evergreen format that does well on Shorts",
            ["#islamicshorts", "#islam", "#muslim"])
    return out


def month_theme(d: date) -> dict | None:
    h = to_hijri(d)
    if not h:
        return None
    theme = MONTH_THEMES.get(h[1])
    return {"month": HIJRI_MONTHS[h[1] - 1], "sacred": h[1] in SACRED_MONTHS,
            "title": theme[0] if theme else HIJRI_MONTHS[h[1] - 1], "topics": theme[1] if theme else []}


# ---------- the plan ----------

def zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _clock(dt: datetime) -> str:
    return dt.strftime("%-I:%M %p")


def _band(a: float) -> str:
    return "peak" if a >= 0.85 else "busy" if a >= 0.6 else "steady" if a >= 0.4 else "quiet"


def _slot(when: datetime, score: float, parts: dict[str, float], weights: dict[str, float], top: float,
          label: str, vs: dict[str, float] | None = None) -> dict:
    regions = []
    for rid, a in sorted(parts.items(), key=lambda kv: -weights[kv[0]] * kv[1]):
        r = REGIONS[rid]
        local = when.astimezone(ZoneInfo(r.tz))
        regions.append({"id": rid, "name": r.name, "time": _clock(local), "day": local.strftime("%a"),
                        "weight": weights[rid], "activity": round(a, 3), "band": _band(a)})
    if vs:  # a second time: say who it adds
        extra = sorted((x for x in regions if x["activity"] > vs[x["id"]] + 0.1),
                       key=lambda x: -x["weight"] * (x["activity"] - vs[x["id"]]))[:3]
        why = ("Reaches viewers the best time misses: " + ", ".join(f"{x['name']} ({x['time']})" for x in extra)
               if extra else "A second push for the same viewers")
    else:
        lead = sorted((x for x in regions if x["band"] in ("peak", "busy")), key=lambda x: -x["activity"])[:3] \
            or regions[:2]
        why = "Its first hours land when viewers are busiest in " + ", ".join(f"{x['name']} ({x['time']})" for x in lead)
    return {"at": when.isoformat(), "utc": when.astimezone(ZoneInfo("UTC")).strftime("%H:%M"), "time": _clock(when),
            "label": label, "score": round(100 * score / top) if top else 0, "why": why, "regions": regions}


def plan(tz_name: str | None = None, audience: str = DEFAULT_AUDIENCE, days: int = 7, start: date | None = None,
         now: datetime | None = None) -> dict:
    """The next `days` days in the user's time zone: for each, its Hijri date, occasions, the best upload times, a
    half-hour heat strip, and what to post."""
    tz = zone(tz_name)
    if audience not in AUDIENCES:
        audience = DEFAULT_AUDIENCE
    name, raw = AUDIENCES[audience]
    total = sum(raw.values())
    weights = {k: v / total for k, v in raw.items()}
    now = (now or datetime.now(tz)).astimezone(tz)
    first = start or now.date()
    days = max(1, min(days, 14))

    scored = []  # per day: [(when, score, parts)]
    for k in range(days):
        d = first + timedelta(days=k)
        row = []
        for half in range(48):
            when = datetime.combine(d, time(half // 2, 30 * (half % 2)), tz)
            s, parts = _window_score(when, weights)
            row.append((when, s, parts))
        scored.append(row)
    top = max(s for row in scored for _w, s, _p in row) or 1

    out = []
    for k, row in enumerate(scored):
        d = first + timedelta(days=k)
        h = to_hijri(d)
        future = [x for x in row if x[0] > now] if d == now.date() else row
        best = max(future, key=lambda x: x[1]) if future else None
        second = None
        if best:
            # the second time should reach the viewers the best one misses (often the UK/US evening), not just be the
            # next-highest point of the same peak: extra reach over the best time, plus a little of its own score
            far = [x for x in future if abs((x[0] - best[0]).total_seconds()) >= 4 * 3600]
            gain = lambda x: sum(w * max(0.0, x[2][r] - best[2][r]) for r, w in weights.items()) + 0.15 * x[1]  # noqa: E731
            second = max(far, key=gain) if far else None
        today = occasions_on(d)
        soon = upcoming(d)
        slots = [_slot(*best, weights, top, "Best")] if best else []
        if second:
            slots.append(_slot(*second, weights, top, "Second slot", vs=best[2]))
        out.append({
            "date": d.isoformat(),
            "weekday": d.strftime("%A"),
            "label": d.strftime("%a %-d %b"),
            "is_today": d == now.date(),
            "hijri": hijri_label(h),
            "hijri_month": h[1] if h else None,
            "theme": month_theme(d),
            "slots": slots,
            "heat": [{"time": _clock(w), "at": w.isoformat(), "score": round(100 * s / top),
                      "past": w <= now} for w, s, _p in row],
            "occasions": [{k2: v for k2, v in o.items() if k2 != "ideas"} for o in today],
            "upcoming": [{k2: v for k2, v in o.items() if k2 != "ideas"} for o in soon[:6]],
            "ideas": ideas_for(d, today, soon),
        })
    return {
        "timezone": str(tz.key),
        "now": now.isoformat(),
        "audience": {"id": audience, "name": name,
                     "regions": [{"id": k, "name": REGIONS[k].name, "share": round(100 * v)} for k, v in
                                 sorted(weights.items(), key=lambda kv: -kv[1])]},
        "audiences": [{"id": k, "name": v[0]} for k, v in AUDIENCES.items()],
        "days": out,
        "calendar_note": "Hijri dates follow the Umm al-Qura calendar. Pakistan, India and Bangladesh often start "
                         "months a day later by local moon sighting.",
        "trends": TRENDS,
    }


def slot_detail(at: str, audience: str = DEFAULT_AUDIENCE) -> dict:
    """One upload time in full (for a time picked on the heat strip)."""
    when = datetime.fromisoformat(at)
    if when.tzinfo is None:
        when = when.replace(tzinfo=ZoneInfo("UTC"))
    if audience not in AUDIENCES:
        audience = DEFAULT_AUDIENCE
    raw = AUDIENCES[audience][1]
    total = sum(raw.values())
    weights = {k: v / total for k, v in raw.items()}
    s, parts = _window_score(when, weights)
    # scale against the best time of that day, so the number reads like the heat strip
    day_best = max(_window_score(datetime.combine(when.date(), time(h // 2, 30 * (h % 2)), when.tzinfo), weights)[0]
                   for h in range(48))
    return _slot(when, s, parts, weights, day_best, "Your pick")


# ---------- trends (researched 14 Dec 2026) ----------

# What is doing well for Islamic content on each platform, from a web search on 14 Dec 2026. Public platforms give
# no Islamic-niche trend data, so these are the formats and topics that showed up repeatedly across TikTok discovery
# pages, hashtag trackers and creator guides, plus what the calendar makes searched right now. The live list from
# YouTube (search, last 7 days, by views) is fetched separately.
TRENDS = {
    "researched": "2026-12-14",
    "stale_after_days": 30,
    "now": [
        {"topic": "Rajab & the Ramadan countdown", "why": "Rajab 1448 began 10–11 Dec; Ramadan is expected around 8 Feb 2027.",
         "angles": ["60-day Ramadan plan", "make up missed fasts in winter", "is the popular Rajab dua authentic?"]},
        {"topic": "Isra & Mi'raj", "why": "Expected 5–6 Jan 2027 (27 Rajab); searches build in the week before.",
         "angles": ["the Night Journey story", "how the 5 prayers were given", "Al-Aqsa in Quran 17:1"]},
        {"topic": "Jesus (Isa) in Islam", "why": "Christmas week every year brings searches on Jesus in the Quran.",
         "angles": ["Surah Maryam recitation", "who is Isa in Islam", "Muslims and Christmas greetings: scholars' views"]},
        {"topic": "Winter worship", "why": "Long northern nights and short days.",
         "angles": ["tahajjud on the longest night (21 Dec)", "easy winter fasts", "wiping over socks in wudu"]},
        {"topic": "New year reflection", "why": "31 Dec–1 Jan.", "angles": ["Surah Al-Asr", "Islamic goals for 2027"]},
    ],
    "platforms": [
        {"id": "youtube", "name": "YouTube Shorts",
         "formats": ["30–60 s emotional reminders ('Islamic status' clips)",
                     "Quran recitation with on-screen English translation",
                     "Prophet and companion stories (also for kids)", "'Is it halal?' Q&A answers",
                     "Vocals-only nasheeds"],
         "hashtags": ["#islamicshorts", "#islamicstatus", "#quran", "#islamicreminder", "#muslim"]},
        {"id": "tiktok", "name": "TikTok",
         "formats": ["Revert stories (#revert, #reverttoislam)", "Quran journaling how-tos with tafsir notes",
                     "Dua and nasheed clips for status", "Day in the life of a Muslim", "Short lecture (bayan) clips"],
         "hashtags": ["#islamictiktok", "#revert", "#quranjournaling", "#muslimtiktok", "#dua"]},
        {"id": "instagram", "name": "Instagram Reels",
         "formats": ["Makkah and Madinah b-roll with dua text", "Aesthetic reminder text over nature footage",
                     "Carousel-style 'save this' checklists", "Hijab and modest-lifestyle stories"],
         "hashtags": ["#islamicreels", "#islamicdaily", "#islamicpost", "#islamiclife", "#islamicquotes"]},
        {"id": "facebook", "name": "Facebook",
         "formats": ["1–3 min lecture clips from known scholars", "Duas families share with each other",
                     "Rajab → Ramadan preparation series", "Jumu'ah Mubarak posts on Fridays"],
         "hashtags": ["#jummahmubarak", "#islamicreminder", "#ramadan"]},
    ],
    "tips": [
        "Check every hadith and ayah reference before posting; mistakes spread fast and cost trust.",
        "Keep the main keyword (e.g. 'Rajab', 'Isra Miraj') in the first 40 characters of the title.",
        "Post at the same time every day; consistency helps the Shorts feed more than the exact minute.",
    ],
    "sources": [
        {"title": "TikTok: Trending Islamic hashtags", "url": "https://www.tiktok.com/discover/trending-islamic-hashtags?lang=en"},
        {"title": "TikTok: Quran journaling", "url": "https://www.tiktok.com/discover/quran-journaling?lang=en"},
        {"title": "TikTok: Muslim revert", "url": "https://www.tiktok.com/discover/Muslim-revert?lang=en"},
        {"title": "Best Islamic hashtags 2026", "url": "https://hashtagsforlikes.co/islamic"},
        {"title": "Khaleej Times: Rajab starts 10 Dec", "url": "https://www.khaleejtimes.com/uae-rajab-december-10-countdown-ramadan-2027"},
        {"title": "IslamicFinder: Isra and Mi'raj 2027", "url": "https://www.islamicfinder.org/special-islamic-days/isra-and-miraj-2027/"},
        {"title": "Buffer: best time to post on YouTube (1.8M videos)", "url": "https://buffer.com/resources/best-time-to-post-on-youtube/"},
        {"title": "Islam21c: Rajab, the Ramadan gateway", "url": "https://www.islam21c.com/seasonal-reminders/rajab-the-ramadan-gateway"},
    ],
}

# What to search YouTube for, for the live list, by occasion; anything else uses the default.
LIVE_QUERIES = {
    "rajab_start": "rajab islamic", "isra_miraj": "isra miraj", "shaban_start": "shaban ramadan",
    "mid_shaban": "shab e barat", "ramadan_start": "ramadan", "ramadan_days": "ramadan", "last_ten": "laylatul qadr",
    "eid_fitr": "eid al fitr", "dhul_hijjah": "dhul hijjah", "arafah": "day of arafah", "eid_adha": "eid al adha",
    "ashura": "ashura", "hijri_new_year": "islamic new year", "mawlid": "prophet muhammad", "christmas": "jesus in islam",
    "jumuah": "jummah", "friday_eve": "surah kahf", "arabic_day": "learn quranic arabic", "longest_night": "tahajjud",
    "new_year": "islamic reminder new year", "hijab_day": "hijab",
}
DEFAULT_QUERY = "islamic shorts"
