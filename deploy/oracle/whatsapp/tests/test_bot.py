import csv, json, os, random, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
TMP = tempfile.mkdtemp()
os.environ["CRAWL_DIR"] = TMP
import analysis, bot, cmds, olc, parse, store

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
        bot.send = lambda to, text: self.sent.append(text)
        bot.refresh_map = lambda: None
        os.makedirs(os.path.dirname(bot.MAP), exist_ok=True)
        with open(bot.MAP, "w", newline="") as f:
            w = csv.DictWriter(f, ["id", "plus_code", "city", "lat", "lon"]); w.writeheader(); w.writerows(ROWS)
        bot.DB.d["groups"].clear(); bot.DB.d["schedules"].clear()
        while not bot.jobs.empty(): bot.jobs.get()

    def test_help_mentions_everything(self):
        bot.handle_text("1", "help")
        for w in ("1 per city", "prid", "brand", "discount", "xlsx", "save", "every day", "progress", "cancel", "nearest"):
            self.assertIn(w, self.sent[-1])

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
        bot.handle_text("1", "xyz"); self.assertIn("No known locations", self.sent[-1])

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


if __name__ == "__main__":
    unittest.main()
