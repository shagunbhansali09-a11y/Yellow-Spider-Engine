import csv, json, os, random, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
TMP = tempfile.mkdtemp()
os.environ["CRAWL_DIR"] = TMP
import analysis, bot, cmds, olc, parse, store, voice

# tiny map: 3 Mumbai stores (one central), 2 Pune, 1 Delhi, 1 Bangalore
_c = olc.decode("7JFJ2222+22")  # anchor: mumbai store 1 sits on it, store 3 ~5 km away, store 2 ~35 km away
ROWS = [dict(id=str(900001 + i), plus_code=pc, city=c, lat=str(la), lon=str(lo)) for i, (pc, c, la, lo) in enumerate([
    ("7JFJ2222+22", "mumbai", _c[0], _c[1]), ("7JFJ3333+33", "mumbai", _c[0] + .3, _c[1]), ("7JFJ4444+44", "mumbai", _c[0] + .04, _c[1]),
    ("7JCM2222+22", "pune", 18.50, 73.80), ("7JCM3333+33", "pune", 18.60, 73.90),
    ("7JWV2222+22", "delhi", 28.60, 77.20), ("7J4V2222+22", "bangalore", 12.97, 77.59)])]


class Olc(unittest.TestCase):
    def test_decode_known(self):
        lat, lon = olc.decode("6JWRCWRV+HR4")
        self.assertAlmostEqual(lat, 8.441387, 3); self.assertAlmostEqual(lon, 76.944578, 3)

    def test_short_code_rejected(self):
        with self.assertRaises(ValueError): olc.decode("WRV+HR4")

    def test_km(self):
        self.assertAlmostEqual(olc.km((19, 72.8), (19, 72.8)), 0)
        self.assertTrue(100 < olc.km((19.07, 72.87), (18.52, 73.85)) < 140)


class Parse(unittest.TestCase):
    def sel(self, q, **k):
        r = parse.parse_request(q, ROWS, rng=random.Random(1), **k); return r

    def test_basic_city_and_id(self):
        self.assertEqual(len(self.sel("pune")["stores"]), 2)
        self.assertEqual([r["id"] for r in self.sel("900001 900006")["stores"]], ["900001", "900006"])

    def test_one_per_city_is_central(self):
        r = self.sel("1 per city")["stores"]
        self.assertEqual(len(r), 4)
        self.assertIn("900003", [x["id"] for x in r])  # the store 0.04 deg off is nearest the mumbai centroid

    def test_n_per_city_and_one_word(self):
        self.assertEqual(len(self.sel("mumbai 2 per city")["stores"]), 2)
        self.assertEqual(len(self.sel("one per city")["stores"]), 4)

    def test_random(self):
        self.assertEqual(len(self.sel("random 3")["stores"]), 3)
        self.assertEqual(len(self.sel("sample 50")["stores"]), 7)

    def test_state_region(self):
        self.assertEqual(len(self.sel("state maharashtra")["stores"]), 5)
        self.assertEqual(len(self.sel("region south")["stores"]), 1)
        self.assertEqual(len(self.sel("region north 1 per city")["stores"]), 1)

    def test_near_and_within(self):
        r = self.sel("nearest 2 7JFJ2222+22")["stores"]
        self.assertEqual([x["id"] for x in r], ["900001", "900003"])
        self.assertEqual([x["id"] for x in self.sel("within 20 km 7JFJ2222+22")["stores"]], ["900001", "900003"])

    def enriched(self):
        loc = ["bandra", "bandra", "bandra", "kothrud", "baner", "connaught place", "koramangala"]
        pin = ["400050"] * 3 + ["411038", "411045", "110001", "560034"]
        return [dict(r, locality=l.title(), neighbourhood="", pincode=p) for r, l, p in zip(ROWS, loc, pin)]

    def test_area(self):
        rows = self.enriched()
        r = parse.parse_request("area Bandra", rows)
        self.assertEqual(len(r["stores"]), 3)
        r = parse.parse_request("area Koramangala, Kothrud", rows)
        self.assertEqual(sorted(x["city"] for x in r["stores"]), ["bangalore", "pune"])
        self.assertTrue(parse.parse_request("area Nowhere", rows)["bad"])
        self.assertTrue(parse.parse_request("area Bandra", ROWS)["bad"])  # map without area data

    def test_pin_with_enriched_map(self):
        rows = self.enriched()
        self.assertEqual(len(parse.parse_request("pin 4001", rows)["stores"]), 0)
        self.assertEqual(len(parse.parse_request("pin 400", rows)["stores"]), 3)
        self.assertEqual(len(parse.parse_request("pune pin 41103", rows)["stores"]), 1)

    def test_dense(self):
        rows = self.enriched()
        r = parse.parse_request("top 1 dense", rows)
        self.assertEqual({x["locality"] for x in r["stores"]}, {"Bandra"})
        r = parse.parse_request("top 1 dense areas per city", rows)
        self.assertEqual(len(r["stores"]), 3 + 1 + 1 + 1)  # bandra(3), one pune area, delhi, bangalore
        self.assertEqual(len(parse.parse_request("pune top 1 dense", rows)["stores"]), 1)

    def test_dense_without_area_data_uses_grid(self):
        rows = [dict(r) for r in ROWS]
        rows[3]["lat"], rows[3]["lon"] = rows[4]["lat"], str(float(rows[4]["lon"]) + .002)  # both pune stores in one cell
        r = parse.parse_request("top 1 dense", rows)
        self.assertEqual([x["city"] for x in r["stores"]], ["pune", "pune"])

    def test_landmark_radius(self):
        calls = []
        def fake(name, hint=""):
            calls.append((name, hint)); return (_c[0], _c[1], "Phoenix Mall, Lower Parel, Mumbai, Maharashtra, India")
        r = parse.parse_request("near Phoenix Mall 3 km", ROWS, geocode=fake)
        self.assertEqual([x["id"] for x in r["stores"]], ["900001"]); self.assertEqual(calls[-1], ("Phoenix Mall", ""))
        r = parse.parse_request("2 km of Phoenix Mall mumbai brand saffola", ROWS, geocode=fake)
        self.assertEqual([x["id"] for x in r["stores"]], ["900001"])
        self.assertEqual(calls[-1], ("Phoenix Mall", "mumbai")); self.assertEqual(r["rowfilter"], {"brand": "saffola"})
        r = parse.parse_request("around Phoenix Mall 10 km", ROWS, geocode=fake)
        self.assertEqual([x["id"] for x in r["stores"]], ["900001", "900003"])
        r = parse.parse_request("near Nowhere 3 km", ROWS, geocode=lambda n, h="": None)
        self.assertTrue(r["bad"]); self.assertEqual(r["stores"], [])

    def test_geocoder_cache(self):
        import geo, json as _j
        g = geo.Geocoder(os.path.join(TMP, "lm.json")); g.cache["x|"] = [1.0, 2.0, "X, India"]
        self.assertEqual(g("X"), (1.0, 2.0, "X, India"))
        g.cache["y|"] = None; self.assertIsNone(g("Y"))

    def test_pin_needs_column(self):
        r = self.sel("pin 560")
        self.assertTrue(r["bad"]); self.assertEqual(r["stores"], [])
        rows = [dict(x, pincode="560001" if x["city"] == "bangalore" else "400001") for x in ROWS]
        r = parse.parse_request("pin 560", rows)
        self.assertEqual([x["city"] for x in r["stores"]], ["bangalore"])

    def test_prid_and_row_filters(self):
        r = self.sel("pune prid 12345, 67890 brand Saffola Gold pack 1 L in stock discount > 10% xlsx")
        self.assertEqual(r["prids"], ["12345", "67890"])
        self.assertEqual(r["rowfilter"], {"discount": 10.0, "instock": True, "pack": "1l", "brand": "saffola gold"})
        self.assertTrue(r["xlsx"]); self.assertEqual(len(r["stores"]), 2)

    def test_prid_digits_not_store_ids(self):
        self.assertEqual(self.sel("prid 900001")["stores"], [])

    def test_groups(self):
        r = self.sel("crawl north", groups={"north": "delhi, pune"})
        self.assertEqual(len(r["stores"]), 3)

    def test_unknown(self):
        self.assertEqual(self.sel("900999")["unknown"], ["900999"])


class Cmds(unittest.TestCase):
    def test_commands(self):
        self.assertEqual(cmds.command("help")[0], "help")
        self.assertEqual(cmds.command("Progress")[0], "progress")
        self.assertEqual(cmds.command("cancel all")[0], "cancel_all")
        self.assertEqual(cmds.command("save north = Delhi, Noida"), ("save", {"name": "north", "spec": "Delhi, Noida"}))
        self.assertEqual(cmds.command("delete north"), ("unsave", {"name": "north"}))
        self.assertEqual(cmds.command("every day 9am north"), ("schedule", {"time": "09:00", "spec": "north"}))
        self.assertEqual(cmds.command("daily at 9:30 pm pune 1 per city")[1]["time"], "21:30")
        self.assertEqual(cmds.command("every day 25:00 x")[0], "badtime")
        self.assertEqual(cmds.command("unschedule 3"), ("unschedule", {"id": 3}))
        self.assertEqual(cmds.command("crawl north"), ("crawl", {"spec": "north"}))
        self.assertIsNone(cmds.command("pune 1 per city"))


def write_csv(path, rows):
    F = ["date", "time", "location_id", "lat", "lon", "merchant_id", "product_id", "name", "unit", "price", "mrp", "inventory", "brand", "seed_prid"]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, F); w.writeheader()
        for r in rows: w.writerow({k: r.get(k, "") for k in F})


DATA = [
    dict(location_id="900001", product_id="1", name="Saffola Gold 1 L", unit="1 L", price="170", mrp="200", inventory="5", brand="Saffola"),
    dict(location_id="900002", product_id="1", name="Saffola Gold 1 L", unit="1 L", price="190", mrp="200", inventory="5", brand="Saffola"),
    dict(location_id="900001", product_id="2", name="Fortune Oil 500 ml", unit="500 ml", price="0", mrp="100", inventory="0", brand="Fortune"),
    dict(location_id="900004", product_id="1", name="Saffola Gold 1 L", unit="1 L", price="200", mrp="200", inventory="3", brand="Saffola"),
]


class Analysis(unittest.TestCase):
    def setUp(self):
        self.p = os.path.join(TMP, "a.csv"); write_csv(self.p, DATA)

    def test_filters(self):
        k = lambda f: analysis.filter_csv(self.p, self.p + ".o", f)
        self.assertEqual(k({}), (4, 4))
        self.assertEqual(k({"brand": "saffola"}), (3, 4))
        self.assertEqual(k({"pack": "500ml"}), (1, 4))
        self.assertEqual(k({"instock": True}), (3, 4))
        self.assertEqual(k({"discount": 10}), (1, 4))  # only 170 vs 200 (15% off) qualifies

    def test_summary(self):
        s = analysis.summary(self.p, {"900001": "mumbai", "900002": "mumbai", "900004": "pune"})
        self.assertIn("3 stores, 4 listings", s); self.assertIn("In stock: 75%", s); self.assertIn("Avg price: ₹187", s)

    def test_xlsx_optional(self):
        try:
            import openpyxl
        except ImportError:
            self.assertFalse(analysis.make_xlsx(self.p, self.p + ".xlsx", {})); return
        x = self.p + ".xlsx"
        self.assertTrue(analysis.make_xlsx(self.p, x, {"900001": "mumbai", "900002": "mumbai", "900004": "pune"}))
        wb = openpyxl.load_workbook(x)
        self.assertEqual(sorted(wb.sheetnames), ["mumbai", "pune"])
        self.assertEqual(wb["mumbai"].max_row, 4)


class Store(unittest.TestCase):
    def test_roundtrip(self):
        p = os.path.join(TMP, "s", "st.json"); s = store.Store(p)
        i = s.add("schedules", {"time": "09:00"}); s.d["groups"]["n"] = "x"; s.save()
        s2 = store.Store(p)
        self.assertEqual(s2.d["schedules"][0]["id"], i); self.assertEqual(s2.d["groups"], {"n": "x"})
        self.assertTrue(s2.remove("schedules", i)); self.assertFalse(s2.remove("schedules", i))


class Bot(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.posts = []
        bot.send = lambda to, text: self.sent.append(text)
        bot.post = lambda payload: (self.posts.append(payload), "wamid.%d" % len(self.posts))[1]
        bot.plans.clear(); bot.fixes.clear(); bot.CONFIRM = False
        bot.GEO = lambda n, h="": None; bot.SEARCH = lambda q, la=None, lo=None: []  # offline by default
        bot.refresh_map = lambda: None
        os.makedirs(os.path.dirname(bot.MAP), exist_ok=True)
        with open(bot.MAP, "w", newline="") as f:
            w = csv.DictWriter(f, ["id", "plus_code", "city", "lat", "lon"]); w.writeheader(); w.writerows(ROWS)
        bot.DB.d["groups"].clear(); bot.DB.d["schedules"].clear()
        for k in ("last", "favs", "msgspec"): bot.DB.d[k].clear()
        while not bot.jobs.empty(): bot.jobs.get()

    def test_help_is_progressive(self):
        bot.handle_text("1", "help")
        card = self.posts[-1]; self.assertEqual(btn_ids(card), ["h:loc", "h:filt", "h:sched"])
        self.assertLess(len(card["interactive"]["body"]["text"]), 600)  # short quick start, not a wall of text
        allsheets = ""
        for i in btn_ids(card):
            bot.handle_action("1", i); allsheets += self.sent[-1]
        for w in ("1 per city", "prid", "brand", "discount", "xlsx", "save", "every day", "progress", "cancel", "nearest"):
            self.assertIn(w, allsheets)

    def test_queue_job_with_filters(self):
        bot.handle_text("1", "pune prid 111 222 in stock xlsx")
        job = bot.jobs.get_nowait()
        self.assertEqual(job["n"], 2); self.assertTrue(job["xlsx"])
        self.assertEqual(open(os.path.join(job["dir"], "prids.custom")).read().split(), ["111", "222"])
        self.assertEqual(json.load(open(os.path.join(job["dir"], "rowfilter.json"))), {"instock": True})
        self.assertIn("Queued", self.sent[-1])

    def test_group_save_and_crawl(self):
        bot.handle_text("1", "save west = mumbai, pune")
        self.assertIn("Saved", self.sent[-1])
        bot.handle_text("1", "crawl west")
        self.assertEqual(bot.jobs.get_nowait()["n"], 5)
        bot.handle_text("1", "save pune = mumbai")  # clashes with a city
        self.assertIn("already a city", self.sent[-1])
        bot.handle_text("1", "delete west"); self.assertNotIn("west", bot.DB.d["groups"])

    def test_schedule(self):
        bot.handle_text("1", "every day 9am delhi")
        self.assertEqual(bot.DB.d["schedules"][0]["time"], "09:00")
        bot.handle_text("1", "schedules"); self.assertIn("delhi", self.sent[-1])
        bot.handle_text("1", "unschedule %d" % bot.DB.d["schedules"][0]["id"]); self.assertEqual(bot.DB.d["schedules"], [])

    def test_too_many_and_no_match(self):
        bot.MAX_STORES = 3
        bot.handle_text("1", "1 per city 1 per city mumbai pune delhi bangalore")
        self.assertIn("Too many", self.sent[-1]); bot.MAX_STORES = 400
        bot.handle_text("1", "xyz"); self.assertIn("couldn't find any Blinkit products matching 'xyz'", self.sent[-1])  # never a location error
        bot.handle_text("1", "6JWRCWRV+HR4"); self.assertIn("No known locations", self.sent[-1])
        self.assertEqual(self.posts[-1]["interactive"]["type"], "list")  # quick picks offered

    def test_progress_and_idle(self):
        bot.state["running"] = None
        bot.handle_text("1", "progress"); self.assertIn("Idle", self.sent[-1])
        import time
        bot.state["running"] = {"jid": "T1", "n": 4, "t0": time.time() - 120}
        d = os.path.join(TMP, "out", "adhoc-T1"); os.makedirs(d, exist_ok=True)
        write_csv(os.path.join(d, "rows-1.csv"), DATA[:3])  # stores 900001 and 900002 done
        bot.handle_text("1", "progress"); self.assertIn("2/4", self.sent[-1]); self.assertIn("left", self.sent[-1])
        bot.state["running"] = None

    def test_cancel_nothing(self):
        bot.handle_text("1", "cancel"); self.assertIn("Nothing to cancel", self.sent[-1])


def btn_ids(p): return [b["reply"]["id"] for b in p["interactive"]["action"]["buttons"]]
def row_ids(p): return [r["id"] for s in p["interactive"]["action"]["sections"] for r in s["rows"]]
def last_plan(sender): return list(bot.plans[sender].values())[-1]
def go(sender="1"): bot.handle_action(sender, "go:" + list(bot.plans[sender])[-1])


class Voice(unittest.TestCase):
    def test_users_and_greeting(self):
        u = voice.parse_users("+91 98111:Asha Rao, 919222:Ravi,919333")
        self.assertEqual(u, {"9198111": "Asha Rao", "919222": "Ravi", "919333": ""})
        self.assertEqual(voice.greeting("Asha", 9), "Hi Asha"); self.assertEqual(voice.greeting("", 3), "Hi")  # never "Good morning" at 3 a.m.

    def test_brands_field(self):
        self.assertEqual(voice.parse_brands("919111:Asha:Saffola, 919222:Ravi,919333::X Y,919444:Z:"), {"919111": "Saffola", "919333": "X Y"})
        self.assertEqual(voice.parse_users("919111:Asha:Saffola"), {"919111": "Asha"})

    def test_bar_and_dur(self):
        self.assertEqual(voice.bar(50), "▓▓▓▓▓░░░░░"); self.assertEqual(voice.bar(0), "░" * 10); self.assertEqual(voice.bar(100), "▓" * 10)
        self.assertEqual(voice.fmt_dur(340), "5m 40s"); self.assertEqual(voice.fmt_dur(4000), "1h 6m")

    def test_eta_scales_with_products(self):
        self.assertGreater(voice.eta_seconds(10, 0), voice.eta_seconds(10, 5))
        self.assertAlmostEqual(voice.eta_seconds(1, 116), 129, delta=5)  # 1 store x 116 products is about 2 minutes
        self.assertAlmostEqual(voice.eta_seconds(1, 3), 5, delta=1)  # 1 store x 3 products is about 5 seconds
        self.assertAlmostEqual(voice.eta_seconds(2, 10, 1.0) - voice.ETA_OVERHEAD, 20, delta=1)

    def test_payload_limits(self):
        p = voice.buttons("1", "x", [("a", "A very long button title indeed"), ("b", "B"), ("c", "C"), ("d", "D")])
        self.assertEqual(len(p["interactive"]["action"]["buttons"]), 3)
        self.assertLessEqual(len(p["interactive"]["action"]["buttons"][0]["reply"]["title"]), 20)
        m = voice.menu("1", "Asha", 9)
        self.assertLessEqual(len(row_ids(m)), 10); self.assertIn("Hi Asha, *Yellow Spider* here", m["interactive"]["body"]["text"])

    def test_did_you_mean(self):
        self.assertEqual(voice.suggest("bandar and mumbi 1 per city", ["bandra", "mumbai"]), [("bandar", "bandra"), ("mumbi", "mumbai")])
        self.assertEqual(voice.suggest("region south prid 476608 in stock", ["mumbai", "south west"]), [])
        self.assertEqual(voice.suggest("6JWRCWRV+HR4 pune", ["pune"]), [])
        self.assertEqual(voice.apply_fixes("Mumbi pune", [("mumbi", "mumbai")]), "mumbai pune")

    def test_progress_every_ten_percent(self):
        sent = set()
        self.assertIsNone(bot.next_mark(9, sent)); self.assertEqual(bot.next_mark(10, sent), 10); self.assertIsNone(bot.next_mark(19, sent))
        self.assertEqual(bot.next_mark(34, sent), 30); self.assertIsNone(bot.next_mark(34, sent))  # jumped 20 and 30: only the latest is posted
        self.assertEqual(bot.next_mark(99, sent), 90); self.assertIsNone(bot.next_mark(100, sent))  # 100% is the Done message

    def test_cmds_shortcuts(self):
        for t, n in (("hi", "menu"), ("Again", "again"), ("⭐", "fav"), ("favs", "favs"), ("last results", "last")):
            self.assertEqual(cmds.command(t)[0], n)
        self.assertEqual(cmds.command("fav 2"), ("runfav", {"n": 2}))


AUD = [  # one product at 5 stores: 3 at 180, 1 at 165, 1 at 185 (+ OOS at a sixth); second product only at one store
    *[dict(location_id=str(900000 + i), product_id="1", name="Saffola Gold 1 L", unit="1 L", price=pr, mrp="200", inventory="5", brand="Saffola")
      for i, pr in ((1, "180"), (2, "180"), (3, "180"), (4, "165"), (5, "185"))],
    dict(location_id="900006", product_id="1", name="Saffola Gold 1 L", unit="1 L", price="0", mrp="200", inventory="0", brand="Saffola"),
    dict(location_id="900001", product_id="2", name="Fortune Oil 500 ml", unit="500 ml", price="95", mrp="100", inventory="3", brand="Fortune")]
LAB = {"900001": "Andheri W", "900002": "Powai", "900003": "Bandra", "900004": "Kurla", "900005": "Thane", "900006": "Vashi"}
STORES = [str(900000 + i) for i in range(1, 7)]


class Audit(unittest.TestCase):
    def setUp(self):
        self.p = os.path.join(TMP, "au.csv"); write_csv(self.p, AUD)
        self.res = analysis.audit(self.p, LAB, STORES)

    def test_product_stats(self):
        p = self.res["products"][0]  # least consistent product first
        self.assertEqual((p["name"], p["common"], round(p["share"]), p["min"], p["max"], p["mrp"]), ("Saffola Gold 1 L", 180, 60, 165, 185, 200))
        self.assertEqual((p["oos"], p["not_listed"], p["differing"]), (1, 0, 2)); self.assertEqual(round(p["below_mrp"]), 100)
        q = self.res["products"][1]; self.assertEqual((q["share"], q["not_listed"]), (100, 5))

    def test_rows_differing_stores_first(self):
        r = [x for x in self.res["rows"] if x["product_id"] == "1"]
        self.assertEqual([x["status"] for x in r], ["DIFFERS", "DIFFERS", "SAME", "SAME", "SAME", "OOS"])
        self.assertEqual((r[0]["store"], r[0]["diff"], r[0]["diff_pct"], r[0]["discount_pct"]), ("Kurla", "-15.00", "-8.3", "17.5"))
        self.assertEqual(self.res["rows"][0]["product_id"], "1")  # worst product first
        self.assertEqual(sum(x["status"] == "NOT LISTED" for x in self.res["rows"]), 5)

    def test_headline_default(self):
        l = analysis.audit_lines(self.res)
        self.assertEqual(l[0], "📍 6 stores · 2 products · 67% of listings at their most common price")  # (5*60%+1*100%)/6
        self.assertEqual(l[1], "• Saffola Gold 1 L · ₹180 at 60% · range ₹165–185 · 1 OOS")
        self.assertEqual(l[2], "   ↳ differs: Kurla ₹165, Thane ₹185")
        self.assertEqual(l[3], "• Fortune Oil 500 ml · ₹95 at 100% · 5 not listed")

    def test_headline_configurable(self):
        l = analysis.audit_lines(self.res, "mrp,below_mrp,differs,discount", top=1)
        self.assertEqual(l[0], "• Saffola Gold 1 L · MRP ₹200 · 100% below MRP · 2 differ · avg 11% off"); self.assertIn("1 more", l[-1])
        self.assertEqual(analysis.audit_lines(analysis.audit(write_csv(self.p, []) or self.p, {}, [])), ["No listings found in this run."])

    def test_files(self):
        d, s = self.p + ".d", self.p + ".s"; analysis.audit(self.p, LAB, STORES); analysis.write_audit(self.res, d, s)
        rows = list(csv.DictReader(open(d, encoding="utf-8")))
        self.assertEqual(len(rows), 12); self.assertEqual(rows[0]["status"], "DIFFERS"); self.assertEqual(rows[0]["common_price"], "180")
        sm = list(csv.DictReader(open(s, encoding="utf-8")))
        self.assertEqual((sm[0]["common_price"], sm[0]["at_common_pct"], sm[0]["min_price"], sm[0]["max_price"], sm[0]["out_of_stock"]), ("180", "60", "165", "185", "1"))


class Flows(unittest.TestCase):
    """Conversation flows: menu, confirm, fuzzy, shortcuts, done message."""
    def setUp(self):
        Bot.setUp(self); bot.CONFIRM = True; bot.USERS.clear(); bot.USERS["1"] = "Asha Rao"

    def test_menu_greets_by_name(self):
        bot.handle_text("1", "hi")
        self.assertIn("Asha", self.posts[-1]["interactive"]["body"]["text"]); self.assertIn("m:new", row_ids(self.posts[-1]))

    def test_confirm_then_start(self):
        bot.handle_text("1", "pune prid 111 222")
        p = self.posts[-1]; self.assertEqual([b.split(":")[0] for b in btn_ids(p)], ["go", "edit", "x"])
        txt = p["interactive"]["body"]["text"]; self.assertIn("2 stores", txt); self.assertIn("2 products", txt); self.assertTrue(bot.jobs.empty())
        go(); job = bot.jobs.get_nowait(); self.assertEqual(job["n"], 2)
        self.assertEqual(job["title"], "Pune"); self.assertEqual(bot.DB.d["last"]["1"]["spec"], "pune prid 111 222")

    def test_cancel_and_expiry(self):
        bot.handle_text("1", "pune"); pid = list(bot.plans["1"])[-1]; bot.handle_action("1", "x:" + pid)
        self.assertTrue(bot.jobs.empty()); self.assertIn("Nothing started", self.sent[-1])
        bot.handle_action("1", "go:" + pid); self.assertIn("older than 15 minutes", self.sent[-1])  # cancelled plans are gone
        bot.handle_text("1", "pune"); pid = list(bot.plans["1"])[-1]
        bot.plans["1"][pid]["t"] -= 14 * 60; bot.handle_action("1", "go:" + pid)  # 14 minutes old still works
        self.assertEqual(bot.jobs.get_nowait()["n"], 2)
        bot.handle_text("1", "pune"); pid = list(bot.plans["1"])[-1]
        bot.plans["1"][pid]["t"] -= 16 * 60; bot.handle_action("1", "go:" + pid); self.assertIn("older than 15 minutes", self.sent[-1])
        self.assertTrue(bot.jobs.empty())

    def test_default_brand(self):
        bot.BRANDS["1"] = "Saffola"
        try:
            bot.handle_text("1", "pune"); self.assertIn("brand saffola (your default)", self.posts[-1]["interactive"]["body"]["text"])
            go(); self.assertEqual(json.load(open(os.path.join(bot.jobs.get_nowait()["dir"], "rowfilter.json"))), {"brand": "saffola"})
            self.assertEqual(bot.DB.d["last"]["1"]["spec"], "pune")  # stored without the default, so edits to it apply later
            bot.handle_text("1", "pune brand fortune"); go()
            self.assertEqual(json.load(open(os.path.join(bot.jobs.get_nowait()["dir"], "rowfilter.json"))), {"brand": "fortune"})
            bot.handle_text("1", "pune all brands"); go()
            self.assertFalse(os.path.exists(os.path.join(bot.jobs.get_nowait()["dir"], "rowfilter.json")))
        finally:
            bot.BRANDS.clear()

    def test_scheduled_skips_confirm(self):
        bot.start_job("1", "delhi", scheduled=True); self.assertEqual(bot.jobs.get_nowait()["n"], 1)

    def test_did_you_mean_flow(self):
        bot.handle_text("1", "punee 1 per city"); self.assertTrue(bot.jobs.empty())
        self.assertIn("Pune", self.posts[-1]["interactive"]["body"]["text"]); self.assertEqual(btn_ids(self.posts[-1]), ["fix:y", "fix:n"])
        bot.handle_action("1", "fix:y"); self.assertEqual([b.split(":")[0] for b in btn_ids(self.posts[-1])], ["go", "edit", "x"])
        self.assertEqual(last_plan("1")["spec"], "pune 1 per city")
        bot.handle_text("1", "punee"); bot.handle_action("1", "fix:n"); self.assertIn("spelling", self.sent[-1])

    def test_quick_picks_and_cities(self):
        bot.handle_action("1", "m:new"); self.assertIn("q:1 per city", row_ids(self.posts[-1]))
        bot.handle_action("1", "m:cities"); self.assertEqual(row_ids(self.posts[-1])[0], "q:mumbai")
        bot.handle_action("1", "q:pune"); self.assertEqual([b.split(":")[0] for b in btn_ids(self.posts[-1])], ["go", "edit", "x"])

    def test_again_favourites_and_reply_context(self):
        bot.handle_text("1", "again"); self.assertIn("Nothing to repeat", self.sent[-1])
        bot.DB.d["last"]["1"] = {"spec": "pune", "summary": "SUMMARY"}
        bot.handle_text("1", "last"); self.assertEqual(self.sent[-1], "SUMMARY")
        bot.handle_text("1", "again"); self.assertEqual(last_plan("1")["spec"], "pune")
        bot.handle_text("1", "⭐"); self.assertIn("favourite 1", self.sent[-1]); bot.handle_text("1", "fav"); self.assertEqual(bot.DB.d["favs"]["1"], ["pune"])
        bot.handle_text("1", "favs"); self.assertEqual(row_ids(self.posts[-1]), ["f:1"])
        bot.handle_action("1", "f:1"); self.assertEqual(last_plan("1")["spec"], "pune")
        bot.DB.remember_msg("wamid.OLD", "delhi"); bot.handle_text("1", "again", ctx="wamid.OLD"); self.assertEqual(last_plan("1")["spec"], "delhi")
        bot.handle_text("1", "fav 9"); self.assertIn("No such", self.sent[-1])

    def test_done_message_and_files(self):
        docs = []
        bot.send_document = lambda to, path, name, mime=None: (docs.append((name, mime)), "wamid.DOC%d" % len(docs))[1]
        csvp = os.path.join(TMP, "d.csv"); write_csv(csvp, AUD)
        job = dict(sender="1", jid="J1", n=6, xlsx=False, city={}, ids=STORES, labels=LAB, spec="mumbai", title="Mumbai", n_prids=0)
        bot.finish_ok(job, 340, csvp, "https://x/y.csv")
        t = self.sent[-1]
        self.assertTrue(t.startswith("📋 *Mumbai checked in 5m 40s*, Asha"))
        self.assertIn("• Saffola Gold 1 L · ₹180 at 60% · range ₹165–185 · 1 OOS", t); self.assertIn("↳ differs: Kurla ₹165", t)
        self.assertNotIn("Cheapest", t); self.assertIn("Two files attached", t)
        self.assertEqual([d[0].split("-")[-1] for d in docs], ["stores.csv", "products.csv"]); self.assertEqual(docs[0][1], "text/csv")
        self.assertEqual(bot.DB.d["msgspec"]["wamid.DOC1"], "mumbai"); self.assertEqual(bot.DB.d["last"]["1"]["summary"], t)

    def test_done_falls_back_if_audit_breaks(self):
        bot.send_document = lambda *a, **k: "w"
        job = dict(sender="1", jid="J2", n=3, xlsx=False, city={}, ids=[], labels={}, spec="x", title="3 stores", n_prids=0)
        bot.finish_ok(job, 60, os.path.join(TMP, "missing.csv"), "")
        self.assertIn("3 stores checked", self.sent[-1])



class NarrowByFilters(unittest.TestCase):
    CAT = type("C", (), {"items": {"1": ("Saffola Active Pro Edible Oil", "1 L", "Saffola"), "2": ("Saffola Active Pro Edible Oil", "5 L", "Saffola"),
                                    "3": ("Saffola Gold Oil", "1 L", "Saffola"), "4": ("Fortune Oil", "1 L", "Fortune")}})()

    def test_brand_and_pack_narrow_prids_before_crawl(self):
        r = parse.parse_request("mumbai brand saffola active pack 1l", ROWS, catalog=self.CAT)
        self.assertEqual(r["prids"], ["1"])
        self.assertEqual(voice.eta_seconds(len(r["stores"]), len(r["prids"])), voice.eta_seconds(len(r["stores"]), 1))

    def test_brand_only_and_explicit_prid_wins(self):
        self.assertEqual(parse.parse_request("mumbai brand saffola", ROWS, catalog=self.CAT)["prids"], ["1", "2", "3"])
        self.assertEqual(parse.parse_request("mumbai prid 9 brand saffola", ROWS, catalog=self.CAT)["prids"], ["9"])

    def test_unknown_brand_keeps_full_list(self):
        self.assertEqual(parse.parse_request("mumbai brand nothing", ROWS, catalog=self.CAT)["prids"], [])

if __name__ == "__main__":
    unittest.main()
