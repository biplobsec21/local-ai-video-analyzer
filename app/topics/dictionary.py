"""The topics Topic Search knows, with the names people give them.

One line per topic:  id | Name | group | names | said | seen | scholar topics | when

names   what it is called: English, and Arabic, Bangla and Urdu as they are written in Latin letters and in their own
        script. A search for any of them, or for something that sounds like it, is about this topic, and a talk that
        says one is too, unless it only names the chapter of the Quran ("Surah At-Tawbah says..." is not about
        repentance); that counts for the topics of the group quran alone. "?" in front: only understood in a search, because in a talk it often means something else.
        "!" in front: something else that has the name in it ("!abu dawud", a book of hadith).
said    what is said when somebody talks about it without naming it; counts less than a name
seen    what footage that suits it shows
scholar topics   the topics Scholars files such a talk under (scholars/insight.py), a small push
when    the day it falls on, month-day of the Islamic calendar, or "friday": for "Coming up" on the page

To teach it something new, add a line or a name. Nothing has to be read or analyzed again.
"""

from dataclasses import dataclass

GROUPS = {
    "days": "Special days and nights",
    "worship": "Worship",
    "quran": "Quran",
    "belief": "Belief and the unseen",
    "hereafter": "Death and the hereafter",
    "heart": "The heart",
    "character": "Character",
    "family": "Family and relationships",
    "life": "Daily life",
    "people": "Prophets and companions",
    "dawah": "Calling to Islam",
}

LINES = """
friday | Friday | days | friday, jumuah, jumma, jummah, juma, jumah, jumu ah, jumuah mubarak, jumma mubarak, শুক্রবার, জুমা, জুম্মা, الجمعة, جمعة, جمعہ, ?jummar namaz, ?shukrobar, ?jumar din | khutbah, surah al kahf, surah kahf, best day of the week, hour on friday | mosque, congregation, people praying, minaret, quran | prayer | friday
ramadan | Ramadan | days | ramadan, ramadhan, ramzan, ramadaan, romjan, ramjan, month of fasting, রমজান, রমাদান, মাহে রমজান, رمضان, ?mahe ramadan, ?romzan mash | fasting, suhoor, iftar, taraweeh, last ten nights, laylatul qadr, gates of paradise are opened | crescent moon, lantern, dates, iftar, mosque at night, quran | ramadan_and_fasting | 9-1
laylat-al-qadr | Laylat al-Qadr (Night of Decree) | days | laylatul qadr, laylat al qadr, laylatil qadr, leylatil qadr, lailatul qadr, lailat al qadr, lailat ul qadr, laylatul qadar, night of decree, night of power, night of destiny, shab e qadr, shab e qadar, shabe qadr, shobe kodor, shab e kadar, lailatul kadar, better than a thousand months, better than 1000 months, শবে কদর, লাইলাতুল কদর, ليلة القدر, شب قدر, ?qadr, ?kadr, ?kodor, ?qadr night, ?kadr night, ?kodorer rat, ?night of qadr | last ten nights, odd nights, 27th night, surah al qadr, allahumma innaka afuwwun, thousand months, itikaf | mosque at night, night sky, stars, person praying, quran, moon | ramadan_and_fasting | 9-27
last-ten-nights | Last ten nights | days | last ten nights, last 10 nights, last ten days of ramadan, last 10 days of ramadan, itikaf, ihtikaf, etekaf, শেষ দশ রাত, ইতিকাফ, العشر الأواخر, اعتكاف | odd nights, laylatul qadr, stay in the mosque, tighten his belt | mosque at night, person praying, quran, night sky | ramadan_and_fasting | 9-21
eid-al-fitr | Eid al-Fitr | days | eid al fitr, eid ul fitr, eidul fitr, eid, eid mubarak, rojar eid, rozar eid, ঈদ, ঈদুল ফিতর, عيد الفطر, ?choto eid | takbir, zakat al fitr, fitrah, new moon, shawwal | crescent moon, lantern, mosque, celebration, crowd praying | ramadan_and_fasting | 10-1
eid-al-adha | Eid al-Adha and sacrifice | days | eid al adha, eid ul adha, eidul adha, qurbani, udhiyah, udhiya, sacrifice of ibrahim, korbani, kurbani, bakra eid, ঈদুল আযহা, কুরবানি, কোরবানি, عيد الأضحى, أضحية, قربانی, ?sacrifice, ?boro eid | ibrahim and ismail, slaughter, takbir | sheep, mosque, kaaba, desert | hajj_and_umrah | 12-10
dhul-hijjah | First ten days of Dhul Hijjah | days | dhul hijjah, dhul hijja, zul hijjah, zilhajj, jilhajj, ten days of dhul hijjah, best ten days, জিলহজ, ذو الحجة | fasting on the day of arafah, takbir, udhiyah | kaaba, pilgrims, mosque | hajj_and_umrah | 12-1
arafah | Day of Arafah | days | arafah, arafat, day of arafah, day of arafat, আরাফাত, আরাফা, عرفة | standing at arafah, expiates the sins of two years, dhul hijjah | mountain, pilgrims, desert, crowd | hajj_and_umrah | 12-9
shab-e-barat | Shab-e-Barat (15 Shaban) | days | shab e barat, shab e baraat, shabe barat, shobe borat, middle of shaban, mid shaban, 15th of shaban, fifteenth of shaban, nisf shaban, শবে বরাত, ليلة النصف من شعبان, شب برات, ?laylatul barat | shaban, night of forgiveness | night sky, moon, mosque at night, person praying | ramadan_and_fasting | 8-15
shaban | Month of Shaban | days | shaban, shabaan, sha ban, month of shaban, শাবান, شعبان | preparing for ramadan, fasted most of shaban | crescent moon, mosque | ramadan_and_fasting | 8-1
shab-e-meraj | Shab-e-Meraj (Isra and Miraj) | days | isra and miraj, isra wal miraj, isra wa al miraj, isra miraj, ?isra, ?al isra, miraj, meraj, shab e meraj, shab e miraj, shobe meraj, during the night journey, on the night journey, prophets night journey, ?night journey, শবে মেরাজ, মেরাজ, الإسراء والمعراج, معراج | al aqsa, buraq, seven heavens, sidratul muntaha | night sky, stars, dome of the rock, galaxy, mosque at night | prophet_and_sunnah | 7-27
muharram | Muharram and the Islamic new year | days | muharram, moharram, islamic new year, hijri new year, new hijri year, মহররম, محرم | month of allah, hijrah, sacred month | crescent moon, desert, sunrise | ramadan_and_fasting | 1-1
ashura | Ashura | days | ashura, ashoora, aashura, day of ashura, 10th of muharram, tenth of muharram, আশুরা, عاشوراء | muharram, musa and pharaoh, husayn, karbala | sea, desert, sunrise | ramadan_and_fasting | 1-10
rabi-al-awwal | Birth of the Prophet (Rabi al-Awwal) | days | rabi al awwal, rabiul awwal, mawlid, milad, milad un nabi, eid e miladunnabi, birth of the prophet, prophets birthday, মিলাদুন্নবী, রবিউল আউয়াল, المولد النبوي, ربيع الأول | born in makkah, year of the elephant | madinah, green dome, mosque | prophet_and_sunnah | 3-12

salah | Salah (prayer) | worship | salah, salat, salaah, namaz, namaaz, namaj, five daily prayers, five prayers, praying five times, নামাজ, নামায, সালাত, صلاة, الصلاة, نماز, ?prayer, ?pray, ?praying, ?prayers | pray on time, missed prayer, prostrate, first thing you will be asked about, stand before allah | person praying, prayer mat, mosque, prostration | prayer |
fajr | Fajr | worship | fajr, fajar, fajr prayer, dawn prayer, subh prayer, fojor, fozor, ফজর, الفجر, فجر, ?wake up early, ?morning prayer | wake up for prayer, two rakah before, prayer is better than sleep | sunrise, dawn, mosque, person praying | prayer |
tahajjud | Tahajjud (night prayer) | worship | tahajjud, tahajud, tahajjut, qiyam al layl, qiyam ul layl, qiyamul layl, qiyam, night prayer, last third of the night, তাহাজ্জুদ, قيام الليل, تهجد, ?praying at night, ?tahazzud | wake up at night, who is calling upon me, lowest heaven | night sky, stars, person praying, moon | prayer |
khushu | Focus in prayer (khushu) | worship | khushu, khushoo, khushoo in salah, focus in prayer, concentration in prayer, focus in salah, খুশু, خشوع, ?mind wanders in prayer | distracted in prayer, rushing the prayer | person praying, prostration, candle | prayer |
sujood | Sujood (prostration) | worship | sujood, sujud, sajdah, sajda, prostration, prostrate, sijdah, সিজদা, سجود, سجدة | closest to his lord, forehead on the ground | person praying, prostration, prayer mat | prayer |
wudu | Wudu | worship | wudu, wudhu, ablution, wuzu, ozu, oju, অজু, ওযু, وضوء | wash your face, sins fall with the water, purification | water, washing hands, river | prayer |
adhan | Adhan (call to prayer) | worship | adhan, azan, athan, adhaan, call to prayer, muezzin, আযান, আজান, أذان | hayya ala salah, when you hear the call | mosque, minaret, sunset | prayer |
mosque | The mosque | worship | masjid, mosque, masajid, moshjid, মসজিদ, مسجد, ?praying in congregation, ?jamaat | pray in congregation, house of allah, twenty seven times | mosque, minaret, dome, people praying | prayer |
fasting | Fasting | worship | fasting, siyam, sawm, sawn, roza, roja, rojar, fast for the sake of allah, রোজা, রোযা, صيام, صوم, روزه, ?fast, ?fasts, ?rojar fojilot, ?benefits of fasting, ?white days | suhoor, iftar, break his fast, gate of rayyan, monday and thursday | iftar, dates, water, sunset | ramadan_and_fasting |
iftar | Iftar and suhoor | worship | iftar, suhoor, suhur, sehri, sahri, sahur, ইফতার, সেহরি, إفطار, سحور | break your fast, dates and water | iftar, dates, food, sunset, lantern | ramadan_and_fasting |
taraweeh | Taraweeh | worship | taraweeh, tarawih, taraweh, tarabi, তারাবি, তারাবীহ, تراويح | night prayer in ramadan | mosque at night, people praying | ramadan_and_fasting |
zakat | Zakat | worship | zakat, zakah, zakaat, jakat, 2.5 percent, যাকাত, জাকাত, زكاة | nisab, eligible to receive | coins, giving, market | charity_and_zakat |
sadaqah | Charity (sadaqah) | worship | sadaqah, sadaqa, sadaka, sadaqah jariyah, charity, give charity, giving charity, donate, সদকা, দান, صدقة, ?helping the poor, ?dan sodka, ?donation | charity does not decrease wealth, feed the poor, orphan, in the way of allah | giving, helping people, food, poor, children | charity_and_zakat |
hajj | Hajj | worship | hajj, haj, pilgrimage, hojj, pilgrim, pilgrims, হজ্জ, হজ, حج, الحج | ihram, mina, muzdalifah, tawaf, kaaba | kaaba, pilgrims, makkah, crowd | hajj_and_umrah | 12-8
umrah | Umrah | worship | umrah, umra, omra, ওমরাহ, عمرة | tawaf, sai, ihram, safa and marwa | kaaba, makkah, pilgrims | hajj_and_umrah |
makkah-madinah | Makkah and Madinah | worship | makkah, mecca, makka, madinah, medina, madina, kaaba, kabah, kaba, black stone, zamzam, zam zam, মক্কা, মদিনা, কাবা, مكة, المدينة, الكعبة | masjid al haram, tawaf, prophets mosque | kaaba, makkah, madinah, green dome, pilgrims | hajj_and_umrah |
dua | Dua | worship | dua, duaa, duas, make dua, supplication, supplicate, invocation, দোয়া, দোআ, دعاء, ?ask allah, ?doa, ?duwa | raise your hands, allah answers, call upon me, delayed answer, ya allah | raised hands, person praying, sky, sunset | dua_and_dhikr |
dua-accepted | When dua is accepted | worship | dua is accepted, duas are accepted, dua accepted, dua be accepted, answered dua, dua answered, duas answered, dua not answered, unanswered dua, time when dua is accepted, dua kobul, dua qabul, দোয়া কবুল, استجابة الدعاء | last third of the night, between the adhan and iqamah, while fasting, traveler, be patient with your dua, hasten | raised hands, person praying, rain, night sky | dua_and_dhikr |
dhikr | Dhikr (remembering Allah) | worship | dhikr, zikr, zikir, dikr, thikr, remembrance of allah, remember allah, subhanallah, subhan allah, alhamdulillah, la ilaha illallah, la hawla wala quwwata, jikir, যিকির, জিকির, ذكر الله, ?tasbih, ?morning and evening adhkar, ?adhkar | light on the tongue, heavy on the scale, hearts find rest, hundred times | prayer beads, person praying, sunrise, nature | dua_and_dhikr |
salawat | Salawat (durood) | worship | salawat, durood, darood, durud, dorud, send blessings upon the prophet, blessings upon the prophet, salutations upon the prophet, allahumma salli ala muhammad, দরুদ, الصلاة على النبي, درود | ten blessings, sends one blessing | madinah, green dome, mosque, flowers | dua_and_dhikr |
istikhara | Istikhara | worship | istikhara, istikharah, estekhara, prayer for guidance, ইস্তেখারা, استخارة, ?making a decision, ?big decision | seek allahs guidance, two rakah, make a choice | crossroads, person praying, path | dua_and_dhikr |
janazah | Janazah and burial | worship | janazah, janaza, janajah, funeral, funeral prayer, burial, জানাজা, جنازة, جنازه | washing the body, shroud, graveyard, carried on shoulders | cemetery, graveyard, people walking | death_and_hereafter |
good-deeds | Good deeds and reward | worship | good deeds, good deed, hasanat, rewards from allah, small deeds, sawab, nek amal, nek amol, নেক আমল, সওয়াব, حسنات | scale of good deeds, consistent deeds, multiplied ten times | light, path, sunrise | |

quran | Quran | quran | quran, koran, quraan, quran recitation, reciting quran, read quran, কুরআন, কোরআন, القرآن, قرآن, ?tilawat, ?recitation, ?reading the quran | every letter ten rewards, book of allah, memorise, ayah, hafidh | quran, book, mosque, person reading | quran |
hifz | Memorising the Quran | quran | hifz, memorise the quran, memorize the quran, memorising the quran, memorizing the quran, hafiz, hafidh, huffaz, হিফজ, হাফেজ, حفظ القرآن | forget the quran, crown on the day of judgement, revise | quran, child reading, book | quran |
ayatul-kursi | Ayat al-Kursi | quran | ayatul kursi, ayat al kursi, ayat ul kursi, aytul kursi, verse of the throne, throne verse, আয়াতুল কুরসি, آية الكرسي | protection until morning, greatest verse | night sky, stars, quran, galaxy | quran |
surah-fatiha | Surah Al-Fatiha | quran | surah al fatiha, surah fatiha, al fatiha, fatiha, al fatihah, surah al fatihah, সূরা ফাতিহা, الفاتحة | guide us to the straight path, seven verses | quran, path, sunrise | quran |
surah-kahf | Surah Al-Kahf | quran | surah al kahf, surah kahf, al kahf, kahf, people of the cave, সূরা কাহফ, الكهف | friday light, protected from dajjal, first ten verses | cave, quran, mountain, light | quran |
surah-yasin | Surah Yasin | quran | surah yasin, surah yaseen, ya sin, yaseen, সূরা ইয়াসিন, يس | heart of the quran | quran, sunset | quran |
surah-mulk | Surah Al-Mulk | quran | surah al mulk, surah mulk, al mulk, tabarak, সূরা মুলক, الملك | before sleeping, protects from the grave | night sky, stars, quran | quran |
surah-baqarah | Surah Al-Baqarah | quran | surah al baqarah, surah baqarah, al baqarah, baqarah, baqara, সূরা বাকারা, البقرة | shaytan runs from the house, last two verses | quran, house | quran |
surah-ikhlas | Surah Al-Ikhlas | quran | surah al ikhlas, surah ikhlas, qul huwallahu ahad, qul hu allah, সূরা ইখলাস, الإخلاص | third of the quran, allah is one | quran, sky | quran, belief |

tawheed | Oneness of Allah (tawheed) | belief | tawheed, tawhid, tauhid, oneness of allah, oneness of god, one god, তাওহীদ, توحيد, ?kalima | worship none but allah, no partner, purpose of life | sky, galaxy, mountains, sunrise | belief |
shirk | Shirk | belief | shirk, sirk, associating partners, partners with allah, idol, idols, idol worship, শিরক, شرك | unforgivable sin, graves and saints, amulet | statue, temple | belief, other_religions |
names-of-allah | Names of Allah | belief | names of allah, 99 names, ar rahman, ar rahim, al wadud, al ghaffar, allahs names, asmaul husna, আল্লাহর নাম, أسماء الله الحسنى, ?allahr nam | the most merciful, the all knowing, his names | sky, galaxy, mountains, ocean | belief |
love-of-allah | Love of Allah | belief | love of allah, allah loves, love allah, loved by allah, allahs love, আল্লাহর ভালোবাসা, محبة الله, ?allah loves you | closer to allah, jibril allah loves so and so | sunrise, sky, flowers, light | belief, dua_and_dhikr |
mercy-of-allah | Mercy of Allah | belief | mercy of allah, allahs mercy, rahmah, do not despair, never despair, rahmat, রহমত, رحمة الله, ?hope, ?allahr rohmot | my mercy encompasses, more merciful than a mother, hope in allah, ninety nine parts | rain, sunrise, light, sky | repentance_and_sins, belief |
iman | Iman (faith) | belief | iman, eman, imaan, strengthen your faith, weak iman, low iman, faith in allah, ঈমান, إيمان, ?faith, ?feeling far from allah | iman goes up and down, sweetness of faith | light, sunrise, person praying | belief |
destiny | Destiny (qadar) | belief | qadar, divine decree, decree of allah, allahs plan, plan of allah, predestined, destiny, taqdeer, taqdir, তাকদীর, تقدير, ?fate, ?everything happens for a reason, ?tokdir | already written, best of planners, what was meant for you, perhaps you hate a thing | path, sky, ocean, crossroads | belief, patience_and_hardship |
tawakkul | Trust in Allah (tawakkul) | belief | tawakkul, tawakul, tawakkal, trust in allah, trust allah, rely on allah, reliance on allah, তাওয়াক্কুল, توكل, ?allahr upor vorosa, ?trust allahs plan | tie your camel, allah is sufficient, hasbunallah, he will provide, leave it to allah | birds, sky, ocean, path, sunrise | belief, patience_and_hardship |
angels | Angels | belief | angel, angels, jibril, jibreel, gabriel, kiraman katibin, ferishta, ফেরেশতা, ملائكة, ?fereshta | write down your deeds, angels say ameen, recording angels | clouds, sky, light | belief |
shaytan | Shaytan | belief | shaytan, shaitan, satan, iblis, devil, whispers of shaytan, waswas, waswasa, shoytan, শয়তান, ইবলিস, شيطان, إبليس | open enemy, refused to prostrate, whispers | fire, smoke, dark forest, shadow | belief, repentance_and_sins |
jinn | Jinn | belief | jinn, jin, jinns, possessed, possession, জিন, জ্বিন, جن | smokeless fire, unseen world | fog, dark forest, smoke, night | belief |
evil-eye | Evil eye and black magic | belief | evil eye, nazar, ayn, black magic, sihr, magic, sorcery, ruqyah, ruqya, নজর, কালো জাদু, রুকইয়াহ, عين, سحر, رقية, ?bodnojor, ?kalo jadu, ?protection | say mashallah, three quls, protection from evil | eye, smoke, night, dark | belief, dua_and_dhikr |
dajjal | Dajjal | belief | dajjal, dajal, antichrist, anti christ, false messiah, masih ad dajjal, দাজ্জাল, دجال | one eyed, greatest trial, kafir written, first ten verses of surah kahf | storm, desert, dark sky, eye, fire | death_and_hereafter, belief |
signs-of-the-hour | Signs of the Hour | belief | signs of the hour, signs of the day of judgement, signs of qiyamah, end times, end of times, last hour, the hour will not come, major signs, minor signs, kiyamoter alamot, কেয়ামতের আলামত, علامات الساعة, ?end of the world | sun rises from the west, tall buildings, gog and magog, time passes quickly | storm, red sky, skyscraper, desert | death_and_hereafter |
mahdi-isa-return | Imam Mahdi and the return of Isa | belief | mahdi, imam mahdi, return of jesus, return of isa, jesus will return, isa will return, ইমাম মাহদী, المهدي | descend, white minaret, kill the dajjal | minaret, sky, light, desert | death_and_hereafter, prophets_and_history |
gog-magog | Yajuj and Majuj | belief | yajuj, majuj, yajuj and majuj, yajooj, gog and magog, gog, ইয়াজুজ মাজুজ, يأجوج ومأجوج | dhul qarnayn, barrier, wall | mountains, wall, crowd, desert | death_and_hereafter |

death | Death | hereafter | death, dying, die, dies, dead, moment of death, deathbed, angel of death, malak al mawt, mrittu, mrityu, মৃত্যু, মউত, موت, ?mawt, ?mout, ?passed away, ?losing someone | every soul shall taste, soul leaves the body, destroyer of pleasures, last words, before it is too late | cemetery, sunset, empty road, candle, autumn leaves | death_and_hereafter |
grave | The grave | hereafter | grave, graves, barzakh, qabr, kabr, kobor, punishment of the grave, munkar and nakir, কবর, কবরের আযাব, قبر, برزخ, ?questions in the grave | who is your lord, two angels, darkness of the grave, squeezed | cemetery, graveyard, dark, soil | death_and_hereafter |
day-of-judgement | Day of Judgement | hereafter | day of judgement, day of judgment, judgement day, judgment day, qiyamah, qiyama, kiyamah, day of resurrection, akhirah, hereafter, yawm al qiyamah, kiyamot, keyamot, akhirat, কিয়ামত, কেয়ামত, আখিরাত, يوم القيامة, آخرة, قیامت | the scale, book of deeds, sirat, held accountable, hisab, sun will be brought close, stand before allah | fire sky, galaxy, desert, storm, crowd | death_and_hereafter |
jannah | Paradise (Jannah) | hereafter | jannah, jannat, paradise, firdaws, firdaus, heaven, জান্নাত, جنة, الجنة, جنت | no eye has seen, rivers beneath, eternal, gates of paradise, see allah | waterfall, garden, river, flowers, meadow, light | death_and_hereafter |
jahannam | Hell (Jahannam) | hereafter | jahannam, jahannum, hellfire, hell fire, hell, jahanam, জাহান্নাম, جهنم, دوزخ, ?the fire, ?dozokh | save yourself from the fire, protect us from the fire, punishment | fire, lava, volcano, flames | death_and_hereafter |
intercession | Intercession and the Hawd | hereafter | intercession, shafaah, shafaa, hawd, al kawthar, kawthar, শাফায়াত, شفاعة, ?hawze kawsar | my ummah my ummah, drink from his hand | river, water, desert | death_and_hereafter, prophet_and_sunnah |

repentance | Repentance (tawbah) | heart | tawbah, tawba, taubah, tauba, repent, repentance, repented, toba, tawbah accepted, তওবা, তাওবা, توبة, توبه, ?tobah, ?turn back to allah, ?guilt | turn back to allah, door of repentance, never too late, return to allah, regret, killed ninety nine, 99 people | sunrise, light, rain, person praying, path | repentance_and_sins |
istighfar | Asking forgiveness (istighfar) | heart | istighfar, astaghfirullah, astagfirullah, seek forgiveness, ask for forgiveness, ask allah for forgiveness, allahs forgiveness, ইস্তেগফার, ক্ষমা, استغفار, ?forgiveness, ?forgive me, ?khoma | allah forgives all sins, sins like the foam of the sea, the most forgiving | rain, ocean, person praying, sunrise | repentance_and_sins, dua_and_dhikr |
sins | Sins and temptation | heart | sin, sins, sinning, sinner, sinful, major sins, gunah, guna, temptation, desires, গুনাহ, পাপ, ذنوب, گناه, ?addiction, ?bad habit, ?nafs | black dot on the heart, sin in private, desires, nafs, keep falling into the same sin | dark, shadow, chains, smoke | repentance_and_sins |
patience | Patience (sabr) | heart | patience, sabr, patient, be patient, sobor, sabar, ?sober, ধৈর্য, সবর, صبر | allah is with the patient, reward without measure, with hardship comes ease, hold on | mountain, ocean, tree, rain, path | patience_and_hardship |
trials | Trials and hardship | heart | trials, trial, hardship, hardships, tested by allah, allah tests, test from allah, calamity, difficulty, difficulties, struggle, struggling, with hardship comes ease, musibah, musibat, বিপদ, পরীক্ষা, ابتلاء, مصيبة, ?hard times, ?bipod, ?why does allah test us, ?problem, ?problems | raise your rank, expiation for sins, allah does not burden a soul, inna lillahi | storm, rain, mountain, ocean waves | patience_and_hardship |
sadness | Sadness and anxiety | heart | sadness, sad, depression, depressed, anxiety, anxious, worry, worries, worried, grief, stress, stressed, overthinking, broken heart, heartbroken, broken hearted, tears, দুঃখ, হতাশা, চিন্তা, حزن, هم, غم, ?dukkho, ?hotasha, ?mon kharap, ?feeling down, ?mental health, ?crying | do not be sad, hearts find rest, allah knows your pain, ease your heart | rain, window, lonely person, ocean, fog | patience_and_hardship |
loneliness | Loneliness | heart | lonely, loneliness, ?alone, feel alone, nobody understands, একা, একাকী, وحدة, ?ekaki, ?no one understands me | allah is always with you, you are not alone, closer than your jugular vein | lonely person, empty road, ocean, fog | patience_and_hardship |
gratitude | Gratitude (shukr) | heart | gratitude, grateful, thankful, shukr, shukar, thank allah, blessings, count your blessings, shukriya, শুকর, কৃতজ্ঞতা, شكر, ?blessing, ?shokor, ?ungrateful | if you are grateful i will increase you, say alhamdulillah, look at those below you | sunrise, nature, flowers, food, river | patience_and_hardship, character |
sincerity | Sincerity (ikhlas) | heart | ikhlas, sincerity, sincere, for the sake of allah, niyyah, niyah, intention, intentions, niyat, নিয়ত, ইখলাস, إخلاص, نية | actions are by intentions, hidden deeds, purely for allah | light, path, candle | character, belief |
showing-off | Showing off (riya) | heart | showing off, show off, riya, riyaa, seen by people, রিয়া, লোক দেখানো, رياء, ?peoples praise | hidden shirk, to be seen, praise of people | mirror, crowd, phone | character, repentance_and_sins |
taqwa | Taqwa (being mindful of Allah) | heart | taqwa, takwa, fear allah, fear of allah, god conscious, piety, pious, তাকওয়া, تقوى, ?allah is watching | allah is watching, whoever fears allah he will make a way out | path, light, mountain | belief, character |
heart | Purifying the heart | heart | purify the heart, purification of the heart, hard heart, hardened heart, hearts harden, disease of the heart, diseases of the heart, tazkiyah, soft heart, sound heart, clean heart, অন্তর, قلب سليم, ?heart, ?qalb | piece of flesh, if it is sound, rust | light, water, sunrise | character, repentance_and_sins |
guidance | Guidance | heart | guidance, hidayah, hidayat, guided, straight path, হেদায়েত, هداية, ?lost, ?hedayet | allah guides whom he wills, misguided, guide our hearts | path, light, lighthouse, sunrise | belief |

humility | Humility and pride | character | humility, humble, pride, proud, arrogance, arrogant, kibr, kibir, takabbur, ego, অহংকার, বিনয়, كبر, تواضع, تكبر, ?ohongkar, ?show humility | atom of arrogance, better than others, iblis refused | mountain, mirror, crowd | character |
anger | Anger | character | anger, angry, control your anger, gussa, রাগ, غضب, ?rag, ?temper, ?losing my temper | do not get angry, strong is the one who controls himself, sit down, make wudu | fire, storm, lava | character |
envy | Envy | character | envy, hasad, jealous, jealousy, envious, jealousness, হিংসা, حسد, ?hingsa | wish the blessing is taken away, eats good deeds like fire eats wood | fire, shadow, eye | character |
backbiting | Backbiting and the tongue | character | backbiting, backbite, gheebah, ghibah, gibah, geebat, gibat, gossip, slander, guard your tongue, guard the tongue, control your tongue, গীবত, غيبة, ?gibot, ?gossiping, ?tongue | flesh of your dead brother, speak good or remain silent | whispering, people talking, fire | character, repentance_and_sins |
honesty | Honesty and lying | character | honesty, honest, truthful, truthfulness, lying, liar, ?lies, tell the truth, সত্যবাদিতা, মিথ্যা, صدق, كذب, ?mittha, ?trustworthy | sign of a hypocrite, truth leads to paradise | light, mirror | character |
hypocrisy | Hypocrisy | character | hypocrite, hypocrites, hypocrisy, munafiq, munafik, nifaq, মুনাফিক, منافق | when he speaks he lies, breaks his promise, two faces | mask, mirror, shadow | character, belief |
forgiving-others | Forgiving others | character | forgive others, forgiving others, forgive people, forgive them, forgive those, pardon others, let it go, grudge, grudges, মাফ করা, عفو, ?forgive someone, ?betrayed, ?revenge, ?hurt me | would you not love that allah forgives you, hold no grudge, he who forgives | sunrise, hands, water | character |
kindness | Kindness and good manners | character | kindness, ?kind, good manners, good character, akhlaq, akhlak, manners, smile, gentle, gentleness, আখলাক, সুন্দর ব্যবহার, أخلاق, رفق, ?behaviour, ?behavior, ?being nice | heaviest on the scale, smile is charity, best of you in character, neighbour | helping people, smile, flowers, hands | character |
neighbours | Neighbours | character | neighbour, neighbours, neighbor, neighbors, প্রতিবেশী, جار, ?protibeshi | jibril kept advising me, sleeps full while his neighbour is hungry | houses, street, people | character, marriage_and_family |
brotherhood | Brotherhood and friends | character | brotherhood, good friend, good friends, bad friend, bad friends, friendship, righteous company, good company, bad company, best friend, বন্ধু, أخوة, صديق, ?friend, ?friends, ?bondhu, ?company | upon the religion of his friend, perfume seller, shade of allah | friends, people walking, sunset | character, youth_and_society |

parents | Parents | family | parents, mother and father, birr al walidayn, kindness to parents, disobedient to parents, obey your parents, ma baba, maa baap, baba ma, pita mata, মা বাবা, বাবা মা, পিতা মাতা, والدين, ماں باپ, ?obedience to parents, ?abbu ammu | say uff, lower the wing of humility, paradise lies at the feet | elderly, old man, family, hands | marriage_and_family |
mother | Mother | family | mother, mothers, your mother, mom, mum, ummi, amma, মা, أم, ماں, ?ma, ?ammu, ?maa | paradise lies at the feet of mothers, then your mother, carried you | mother and child, elderly woman, family | marriage_and_family |
father | Father | family | father, fathers, your father, dad, abbu, বাবা, أب, والد, ?baba, ?abba | middle gate of paradise, works hard for you | father and child, family | marriage_and_family |
marriage | Marriage | family | marriage, married, marry, nikah, nikkah, wedding, spouse, spouses, biye, shadi, biya, বিয়ে, বিবাহ, زواج, نكاح, شادی, ?bibaho, ?finding a spouse, ?getting married | half of your deen, mahr, proposal, tranquility, garments for one another | wedding, couple, rings, family | marriage_and_family |
husband-wife | Husband and wife | family | husband, wife, husbands, wives, husband and wife, rights of the wife, rights of the husband, স্বামী, স্ত্রী, زوج, زوجة, ?shami stri, ?swami stri, ?husband wife rights | best of you to his family, argue at home, love and mercy | couple, home, family | marriage_and_family, women |
children | Raising children | family | children, child, raising children, raise your children, parenting, my son, my daughter, your kids, kids, সন্তান, أولاد, تربية, ?son, ?daughter, ?shontan, ?baby, ?kid | teach them to pray at seven, righteous child who prays, trust from allah | children, father and child, mother and child, playing | marriage_and_family |
divorce | Divorce | family | divorce, divorced, talaq, talaaq, khula, talak, তালাক, طلاق | iddah, most hated halal | rain, window, empty house | marriage_and_family |
relatives | Family ties | family | family ties, ties of kinship, kinship, relatives, silat ar rahim, silat al rahim, আত্মীয়, صلة الرحم, ?attiyo, ?cut off family | cut ties, long life and provision | family, people eating, home | marriage_and_family |
orphans | Orphans | family | orphan, orphans, yateem, yatim, এতিম, يتيم, ?etim | me and the one who looks after an orphan like this | child, poor, hands | charity_and_zakat, character |
haram-relationships | Haram relationships | family | zina, haram relationship, haram relationships, girlfriend, boyfriend, fornication, adultery, dating, illicit relationship, যিনা, زنا, ?gf, ?bf, ?love before marriage, ?prem, ?in love, ?crush, ?valentine, ?valentines day | do not go near zina, left it for the sake of allah, secret relationship | couple, phone, night city | repentance_and_sins, marriage_and_family, youth_and_society |
hijab | Hijab and modesty | family | hijab, hijaab, niqab, modesty, modest, haya, veil, headscarf, purdah, porda, parda, হিজাব, পর্দা, حجاب, حياء, پرده, ?burka | lower their gaze, dress code, beauty | woman in hijab, mosque | women |
women | Women in Islam | family | women in islam, rights of women, womens rights, muslim woman, muslim women, role of women, নারী, المرأة, ?woman, ?women, ?sisters, ?nari | equal before allah, honour women | woman in hijab, family | women |

lowering-gaze | Lowering the gaze and pornography | life | lower your gaze, lowering the gaze, lower the gaze, pornography, porn, masturbation, guard your eyes, haram on your phone, চোখের হেফাজত, غض البصر, ?porn addiction, ?private sins, ?nojor hefajot | poisoned arrow, when you are alone, secret sins, delete it | phone, dark room, eye, shadow | repentance_and_sins, youth_and_society |
music | Music | life | music, songs, singing, musical instruments, listening to music, গান, موسيقى, ?song, ?gan, ?nasheed | instead of the quran, concert, is music haram | headphones, concert, guitar | halal_and_haram, youth_and_society |
social-media | Social media and phones | life | social media, tiktok, instagram, facebook, youtube, smartphone, your phone, on your phone, scrolling, internet, মোবাইল, ?phone, ?mobile, ?screen time | followers, likes, hours on your phone | phone, person using phone, computer | youth_and_society |
youth | Youth | life | youth, young people, young man, young men, teenager, teenagers, your youth, যুবক, তরুণ, شباب, ?jubok, ?young, ?student, ?students, ?exam, ?exams | seven under the shade, five before five, prime of your life | young people, friends, city, school | youth_and_society |
time | Time and procrastination | life | wasting time, waste time, waste your time, value of time, time is running out, procrastination, procrastinate, tomorrow is not guaranteed, সময়, الوقت, ?time, ?somoy, ?lazy, ?laziness | by time mankind is in loss, surah al asr, take advantage of five before five, free time | clock, hourglass, time lapse, sunset | youth_and_society, death_and_hereafter |
dunya | This world (dunya) | life | dunya, duniya, this world, worldly life, worldly, materialism, love of this world, love of the dunya, temporary life, temporary world, দুনিয়া, دنيا, ?materialistic, ?life is short, ?short life | traveller under a tree, wing of a mosquito, you cannot take it with you, life of this world is play | city, skyscraper, luxury, desert road, money | death_and_hereafter, character |
rizq | Provision and work (rizq) | life | rizq, rizk, rijik, provision, sustenance, wealth, earning, livelihood, রিজিক, রিযিক, رزق, ?job, ?work, ?money, ?income, ?business, ?poor, ?poverty, ?lost my job, ?taka, ?rich | allah is the provider, barakah in your wealth, tie your camel, halal income | market, farm, coins, birds, work | halal_and_haram, patience_and_hardship |
debt | Debt | life | debt, debts, loan, in debt, ঋণ, دين, قرض, ?rin, ?borrowed money | pay back, soul is held by his debt | coins, money, paper | halal_and_haram |
riba | Interest (riba) | life | riba, ?interest, usury, reba, shud, mortgage, সুদ, ربا, ?sud, ?bank, ?bank loan, ?credit card | war from allah and his messenger | bank, money, coins | halal_and_haram |
halal-haram | Halal and haram | life | halal, haram, halal and haram, is it haram, is it halal, permissible, prohibited, forbidden, হালাল, হারাম, حلال, حرام | doubtful matters, leave what makes you doubt, what is the ruling | food, market | halal_and_haram |
halal-food | Halal food | life | halal food, halal meat, haram food, pork, zabiha, halal slaughter, eating pork, non veg, হালাল খাবার, ?meat, ?eating, ?food | say bismillah before eating, slaughtered in the name of allah | food, meat, market, restaurant | halal_and_haram |
alcohol | Alcohol and drugs | life | alcohol, wine, ?drinking, drunk, drugs, intoxicants, khamr, smoking, cigarette, vape, weed, gambling, মদ, নেশা, জুয়া, خمر, ?mod, ?nesha, ?drug, ?gamble, ?betting | mother of all evils, every intoxicant is haram | smoke, bottle, night city | halal_and_haram, repentance_and_sins |
knowledge | Seeking knowledge | life | seeking knowledge, seek knowledge, islamic knowledge, knowledge, ?scholars, ?scholar, learn your religion, ilm, elem, জ্ঞান, ইলম, علم, ?learning, ?study, ?ilom | path to paradise made easy, ink of scholars, act upon what you know | book, library, quran, person reading | knowledge |
health | Sickness and health | life | sickness, illness, sick, disease, shifa, cure, healing, health, good health, অসুস্থ, شفاء, مرض, ?osustho, ?hospital, ?cancer | sins fall like leaves, visit the sick, no disease without a cure | hospital, honey, water, nature | patience_and_hardship, dua_and_dhikr |
sleep | Sleep | life | before you sleep, before sleeping, go to sleep, when you sleep, sleeping, sunnah of sleeping, ঘুম, نوم, ?sleep, ?ghum, ?bedtime | dust your bed, right side, ayatul kursi before sleep | night sky, moon, bed, stars | dua_and_dhikr, prophet_and_sunnah |
palestine | Palestine and the ummah | life | palestine, palestinian, palestinians, gaza, al aqsa, masjid al aqsa, aqsa, ummah, oppressed, jerusalem, ফিলিস্তিন, গাজা, মসজিদুল আকসা, فلسطين, غزة, الأقصى, ?filistin, ?war | one body, brothers and sisters are suffering, oppressor | dome of the rock, ruins, children, mosque | youth_and_society |
oppression | Justice and oppression | life | oppression, oppressor, injustice, justice, dhulm, zulm, jolum, unjust, জুলুম, ظلم, عدل, ?julum | dua of the oppressed, darkness on the day of judgement | storm, chains, scales | character, youth_and_society |

prophet-muhammad | Prophet Muhammad ﷺ | people | prophet muhammad, muhammad, messenger of allah, rasulullah, rasul, seerah, sirah, nabi, nabiji, prophet peace be upon him, last prophet, মুহাম্মদ, নবী, রাসুল, সীরাত, محمد, رسول الله, سيرة, ?prophet, ?the prophet, ?mohammad | his character, mercy to the worlds, madinah, hijrah | madinah, green dome, desert, mosque | prophet_and_sunnah |
sunnah | Following the Sunnah | people | sunnah, sunnahs, sunna, follow the prophet, ?hadith, ?hadeeth, ?hadis, হাদিস, সুন্নাহ, سنة, حديث, ?sunnat, ?forgotten sunnah | revive a sunnah, the prophet used to, innovation, bidah | madinah, mosque, dates | prophet_and_sunnah |
adam | Prophet Adam | people | prophet adam, adam, adam and hawwa, adam and eve, আদম, آدم | first human, prostrate to adam, the tree | garden, clay, tree | prophets_and_history |
nuh | Prophet Nuh (Noah) | people | nuh, nooh, prophet nuh, noah, নূহ, نوح | ark, flood, 950 years | flood, ocean, storm, ship, rain | prophets_and_history |
ibrahim | Prophet Ibrahim (Abraham) | people | ibrahim, prophet ibrahim, ibraheem, abraham, ইব্রাহিম, إبراهيم, ?ibrahim nobi | friend of allah, thrown into the fire, hajar, ismail, built the kaaba | fire, desert, kaaba | prophets_and_history, hajj_and_umrah |
yusuf | Prophet Yusuf (Joseph) | people | yusuf, prophet yusuf, yousuf, yusuf alayhis salam, ইউসুফ, يوسف, ?joseph | thrown into the well, yaqub, his brothers, prison, beauty | well, desert, prison, market | prophets_and_history, patience_and_hardship |
musa | Prophet Musa (Moses) | people | musa, prophet musa, moses, firaun, pharaoh, firawn, মূসা, ফেরাউন, موسى, فرعون, ?feraun | staff, split the sea, bani israel, khidr | sea, pyramids, desert, mountain | prophets_and_history |
isa | Prophet Isa (Jesus) | people | jesus, isa, prophet isa, jesus christ, jesus in islam, son of mary, isa alayhis salam, যীশু, ঈসা, عيسى, المسيح, ?esa, ?yeshu, ?christmas | was not crucified, messiah, spoke in the cradle | sky, olive tree, church, light | other_religions, prophets_and_history |
maryam | Maryam (Mary) | people | maryam, mariam, virgin mary, maryam alayhas salam, মরিয়ম, مريم, ?mary | mother of isa, palm tree, chosen above women | palm tree, dates, desert | prophets_and_history, women |
yunus | Prophet Yunus (Jonah) | people | yunus, prophet yunus, jonah, younus, belly of the whale, ইউনুস, يونس, ?whale | la ilaha illa anta subhanaka, three darknesses | whale, ocean, storm, underwater | prophets_and_history, dua_and_dhikr |
ayyub | Prophet Ayyub (Job) | people | ayyub, ayub, prophet ayyub, ayoub, আইয়ুব, أيوب | lost his health wealth and children, adversity has touched me | water, nature | prophets_and_history, patience_and_hardship |
sulaiman-dawud | Prophets Dawud and Sulaiman | people | sulaiman, sulayman, suleiman, solomon, dawud, dawood, prophet david, bilqis, !omar suleiman, !abu dawud, !abu dawood, সুলাইমান, দাউদ, سليمان, داود | understood the birds, ant, hoopoe, kingdom | birds, ant, palace, wind | prophets_and_history |
abu-bakr | Abu Bakr | people | abu bakr as siddiq, abu bakr siddiq, abu bakr, abubakar, !abu bakr zoud, আবু বকর, أبو بكر | cave of thawr, first caliph, siddiq | desert, cave | prophets_and_history |
umar | Umar ibn al-Khattab | people | umar, umar ibn al khattab, umar bin khattab, omar ibn al khattab, omar, !omar suleiman, ওমর, উমর, عمر بن الخطاب | second caliph, shaytan takes another path | desert, night, city | prophets_and_history |
uthman-ali | Uthman and Ali | people | uthman, uthman ibn affan, usman, ali ibn abi talib, ali radiallahu anhu, hazrat ali, উসমান, আলী, عثمان, علي بن أبي طالب | angels are shy, lion of allah | desert, quran | prophets_and_history |
companions | The companions | people | companions, ?companion, sahaba, sahabah, sahabi, sahabas, bilal, khalid ibn al walid, abu hurairah, সাহাবা, صحابة | battle of badr, battle of uhud, ansar, muhajirun | desert, camel, horse, sword | prophets_and_history |
women-companions | Khadijah, Aisha and Fatimah | people | khadijah, khadija, aisha, aishah, ayesha, fatimah, fatima, mothers of the believers, খাদিজা, আয়েশা, ফাতিমা, خديجة, عائشة, فاطمة | first to believe, daughter of the prophet | madinah, desert | prophets_and_history, women |
history | Stories from history | people | stories of the prophets, people of the past, islamic history, people of lut, people of ad, people of thamud, কাহিনী, قصص, ?story, ?stories, ?history, ?kahini, ?golpo | long ago, there was a man, bani israel, a king | desert, ruins, castle, camel | prophets_and_history |

dawah | Giving dawah | dawah | dawah, dawat, daee, daees, dai, call people to islam, calling to islam, convey the message, দাওয়াত, دعوة, ?spread islam, ?preach | invite to the way of your lord, convey from me even one verse, non muslims | crowd, city, people talking | other_religions, knowledge |
converts | Accepting Islam | dawah | convert, converts, converted to islam, revert, reverts, accept islam, accepted islam, embrace islam, embraced islam, take shahada, take your shahada, নওমুসলিম, ইসলাম গ্রহণ, اعتنق الإسلام, ?shahada, ?becoming muslim, ?new muslim, ?converting | bear witness, why i became muslim | mosque, crowd, light | other_religions |
christianity | Christianity and the Bible | dawah | christianity, christian, christians, bible, trinity, gospel, church, old testament, new testament, খ্রিস্টান, বাইবেল, إنجيل, نصارى | jesus never said i am god, father is greater than i, verse of the bible | church, book, cross | other_religions |
hinduism | Hinduism and idol worship | dawah | hindu, hindus, hinduism, vedas, veda, upanishad, bhagavad gita, vedic, হিন্দু, هندوس | na tasya pratima asti, one god without images | temple, statue | other_religions |
atheism | Atheism and proof of God | dawah | atheist, atheists, atheism, does god exist, existence of god, proof of god, existence of allah, evolution, darwin, !media evolution, নাস্তিক, ملحد, إلحاد, ?nastik, ?who created god, ?is god real | who created the universe, big bang, something from nothing | galaxy, stars, earth, dna | other_religions, belief |
science | Science and the Quran | dawah | quran and science, quran and modern science, science and the quran, scientific miracles, scientific miracle, modern science, embryology, বিজ্ঞান, الإعجاز العلمي, ?science, ?scientific, ?miracle of the quran, ?space | big bang, mountains as pegs, seas do not mix, expanding universe | galaxy, earth, ocean, dna, laboratory | other_religions, quran |
misconceptions | Misconceptions about Islam | dawah | misconceptions, misconception, terrorism, terrorist, terrorists, jihad, polygamy, islam and peace, why do muslims, جهاد, جہاد, ?peace, ?is islam violent, ?four wives | spread by the sword, media, most common questions | news, crowd, city | other_religions |
question-answer | Questions answered | dawah | question and answer, questions and answers, prashna, প্রশ্ন উত্তর, فتوى, ?questions, ?question, ?q and a, ?fatwa, ?ask the sheikh | my question is, the brother asked, the sister asked, good question | crowd, microphone | halal_and_haram, other_religions |
"""


@dataclass(frozen=True)
class Topic:
    id: str
    name: str
    group: str
    names: tuple[str, ...]  # called this in talks and in searches
    asks: tuple[str, ...]   # called this in searches only
    others: tuple[str, ...]  # not this, though the name is in it
    said: tuple[str, ...]
    seen: tuple[str, ...]
    filed: tuple[str, ...]  # scholars/insight.py TOPICS
    when: str


def _list(text: str) -> list[str]:
    return [x.strip() for x in text.replace("،", ",").split(",") if x.strip()]


def _read(line: str) -> Topic:
    cells = [c.strip() for c in line.split("|")]
    cells += [""] * (8 - len(cells))
    tid, name, group, names, said, seen, filed, when = cells
    called = _list(names)
    return Topic(tid, name, group, tuple(n for n in called if n[0] not in "?!"),
                 tuple(n[1:] for n in called if n[0] == "?"),
                 tuple(n[1:] for n in called if n[0] == "!"),
                 tuple(_list(said)), tuple(_list(seen)), tuple(_list(filed)), when)


TOPICS = {t.id: t for t in (_read(line) for line in LINES.strip().splitlines() if line.strip())}
