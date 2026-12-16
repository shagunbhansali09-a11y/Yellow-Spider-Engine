"""The broken WhatsApp chat, replayed offline. Photon and Blinkit search answers are recorded fixtures (this sandbox can't reach either)."""
import ast, csv, json, os, shutil, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
TMP = tempfile.mkdtemp()
os.environ["CRAWL_DIR"] = TMP
import bot, geo, nlu, parse, places, prindex, psearch, voice

FX = os.path.join(os.path.dirname(__file__), "fixtures")
def fx(name):
    with open(os.path.join(FX, name), encoding="utf-8") as f: return f.read()


class Net:
    """Replaces the network: Photon, Nominatim and Blinkit search all answer from fixtures. Counts the calls."""
    def __init__(self): self.calls, self.photon_down, self.blocked = [], False, False

    def http_json(self, url, timeout):
        self.calls.append(url)
        if "photon" in url:
            if self.photon_down: raise OSError("photon down")
            q = url.lower()
            return json.loads(fx("photon_kalina.json" if "kalina" in q and "university" not in q else
                                 "photon_mumbai_university.json" if "university" in q else "photon_nothing.json"))
        return [{"lat": "19.0759", "lon": "72.8656", "display_name": "Kalina, Mumbai, Maharashtra, India"}] if "kalina" in url.lower() else []

    def fetch(self, url, timeout=20, raw=False):
        """Blinkit robots.txt + sitemap and DuckDuckGo, all from fixtures. `blocked` = nothing reachable."""
        self.calls.append(url)
        if self.blocked: return None
        if url.endswith("/robots.txt"): return "User-agent: *\nAllow: /\nSitemap: https://blinkit.com/sitemap.xml\n"
        if url.endswith("sitemap.xml"): return fx("blinkit_sitemap_sample.xml")
        if "duckduckgo" in url: return fx("ddg_snackible.html") if "snackible" in url.lower() else "<html></html>"
        return None


class ChatBase(unittest.TestCase):
    def setUp(self):
        self.net = Net()
        geo._http_json, prindex.fetch = self.net.http_json, self.net.fetch
        prindex._robots.clear()
        for f in ("lm.json", "ps.json", "pi.json"):
            try: os.remove(os.path.join(TMP, f))
            except OSError: pass
        bot.GEO, bot.SEARCH = geo.Geocoder(os.path.join(TMP, "lm.json")), psearch.Search(os.path.join(TMP, "ps.json"), os.path.join(TMP, "pi.json"))
        if not getattr(self, "empty_index", False): bot.SEARCH.index.build()  # weekly sitemap build, from the fixture
        self.sent, self.posts = [], []
        bot.send = lambda to, text: self.sent.append(text)
        bot.post = lambda payload: (self.posts.append(payload), "wamid.%d" % len(self.posts))[1]
        bot.refresh_map = lambda: None
        os.makedirs(os.path.dirname(bot.MAP), exist_ok=True)
        shutil.copy(os.path.join(FX, "location_map_sample.csv"), bot.MAP)
        bot.plans.clear(); bot.fixes.clear(); bot.CONFIRM = True; bot.USERS.clear(); bot.USERS["1"] = "Asha Rao"; bot.BRANDS.clear()
        for k in ("last", "favs", "msgspec"): bot.DB.d[k].clear()
        while not bot.jobs.empty(): bot.jobs.get()

    def card(self):
        p = self.posts[-1]; self.assertEqual(p["interactive"]["type"], "button", self.sent[-1:] or p)
        return p["interactive"]["body"]["text"], [b["reply"]["id"] for b in p["interactive"]["action"]["buttons"]]

    def start(self, ids):
        bot.handle_action("1", [i for i in ids if i.startswith("go")][0]); return bot.jobs.get_nowait()

    def prids(self, job):
        with open(os.path.join(job["dir"], "prids.custom")) as f: return f.read().split()


class T1_Kalina_Snackible(ChatBase):
    def test_targeted_plan(self):
        bot.handle_text("1", "What is snackible ragi chips price in Kalina?")
        text, ids = self.card()
        self.assertIn("Near Kalina, Mumbai (nearest", text); self.assertIn("matching products", text)
        self.assertIn("3 matching products", text); self.assertNotIn("All 116", text); self.assertNotIn("brand", text)
        self.assertIn("Snackible Ragi Chips", text)
        job = self.start(ids)
        self.assertEqual(self.prids(job), ["512340", "512341", "512399"])  # lays and ragi flour are not Snackible
        self.assertTrue(1 <= job["n"] <= 3)
        self.assertEqual(job["title"], "Kalina, Mumbai")

    def test_cached_second_time(self):
        bot.handle_text("1", "snackible ragi chips in Kalina"); n = len(self.net.calls)
        bot.handle_text("1", "What is snackible ragi chips price in Kalina?")
        self.assertEqual(len(self.net.calls), n)  # geocode + product search both cached: zero requests

    def test_photon_down_falls_back_to_nominatim(self):
        self.net.photon_down = True
        bot.handle_text("1", "snackible ragi chips in Kalina")
        self.assertIn("Near Kalina", self.card()[0]); self.assertTrue(any("nominatim" in c for c in self.net.calls))

    def test_no_match_says_so(self):
        bot.handle_text("1", "Product - zzzz qqqq in Kalina")
        self.assertIn("I couldn't find any Blinkit products matching 'zzzz qqqq' in my index. Try a shorter name, or paste the Blinkit product link or a PRID.", self.sent[-1])

    def test_search_blocked_is_reported_not_bypassed(self):
        self.net.blocked = True; bot.SEARCH.index.d.clear()
        bot.handle_text("1", "snackible ragi chips in Kalina")
        self.assertIn("product index is empty", self.sent[-1]); self.assertNotIn("location", self.sent[-1].lower())

    def test_no_blinkit_search_url_is_ever_fetched(self):
        bot.handle_text("1", "snackible ragi chips in Kalina")
        self.assertFalse(any("blinkit.com/s/" in c for c in self.net.calls))
        self.assertEqual([c for c in self.net.calls if "blinkit" in c and "robots" not in c], ["https://blinkit.com/sitemap.xml"])

    def test_web_fallback_when_index_misses_and_grows_index(self):
        bot.SEARCH.index.d.clear()
        bot.handle_text("1", "snackible ragi chips in Kalina")
        text, ids = self.card(); self.assertIn("matching product", text)
        self.assertEqual(self.prids(self.start(ids)), ["512340", "512399"]); self.assertIn("512399", bot.SEARCH.index.d)
        self.assertTrue(any("duckduckgo" in c and "site%3Ablinkit.com%2Fprn" in c for c in self.net.calls))

    def test_catalog_from_crawled_pages_feeds_index(self):
        bot.SEARCH.index.d.clear()
        bot.SEARCH.index.add_catalog("512340\tSnackible Ragi Chips\t50 g\tSnackible\n100200\tLays Classic\t52 g\tLays\nbad line")
        r = bot.SEARCH("snackible ragi")
        self.assertEqual([(x["prid"], x["pack"]) for x in r], [("512340", "50 g")])

    def test_empty_result_is_not_cached(self):
        bot.SEARCH.index.d.clear(); bot.SEARCH.index.save()
        self.assertEqual(bot.SEARCH("saffola oil"), [])
        bot.SEARCH.index.add_catalog("360090\tSaffola Gold Blended Cooking Oil\t1 Ltr\tSaffola")
        self.assertEqual([x["prid"] for x in bot.SEARCH("saffola oil")], ["360090"])

    def test_pasted_link_needs_no_lookup(self):
        n = len(self.net.calls)
        bot.handle_text("1", "https://blinkit.com/prn/snackible-ragi-chips-50-g/prid/512340 Kalina")
        text, ids = self.card(); self.assertEqual(self.prids(self.start(ids)), ["512340"])
        self.assertFalse(any("duckduckgo" in c for c in self.net.calls[n:]))

    def test_product_only_waits_for_a_place(self):
        bot.handle_text("1", "Search for snackible")
        self.assertIn("Which city, area or landmark", self.sent[-1]); self.assertTrue(bot.jobs.empty())
        bot.handle_text("1", "Kalina")  # completes the draft instead of starting over
        text, ids = self.card(); self.assertIn("Near Kalina", text); self.assertIn("matching products", text)

    def test_default_without_product_stays_marico(self):
        bot.handle_text("1", "Santacruz West")
        text, ids = self.card(); self.assertIn("All 116 products", text)
        job = self.start(ids); self.assertFalse(os.path.exists(os.path.join(job["dir"], "prids.custom")))


class T2_Landmark_Not_Brand(ChatBase):
    def test_mumbai_university(self):
        bot.handle_text("1", "Mumbai University")
        text, ids = self.card()
        self.assertIn("Near Mumbai University", text); self.assertNotIn("171", text); self.assertNotIn("university", text.lower().replace("mumbai university", ""))
        job = self.start(ids)
        self.assertTrue(1 <= job["n"] <= 3)
        self.assertFalse(os.path.exists(os.path.join(job["dir"], "rowfilter.json")))  # no brand filter

    def test_kalina_near_mumbai_university(self):
        bot.handle_text("1", "Kalina near Mumbai University")
        text, _ = self.card(); self.assertIn("Near", text); self.assertNotIn("brand", text)

    def test_unknown_word_is_never_a_brand(self):
        r = parse.parse_request(nlu.rewrite("mumbai university", [], None)["spec"], bot.load_map(bot.MAP), geocode=bot.GEO, psearch=bot.SEARCH)
        self.assertNotIn("brand", r["rowfilter"])
        spec = nlu.rewrite("pune fortune", bot.load_map(bot.MAP))["spec"]
        self.assertNotIn("brand", spec)  # unknown word: a search or a place, never a guessed brand
        self.assertIn("brand saffola", nlu.rewrite("saffola gold 1l mumbai", bot.load_map(bot.MAP))["spec"])  # known brand still is one
        self.assertIn("brand fortune", nlu.rewrite("pune brand fortune", bot.load_map(bot.MAP))["spec"])  # explicit brand still is one


class T3_SpaceInsensitive(ChatBase):
    def test_santa_cruz_west(self):
        for q in ("No only santa cruz west", "santa cruz west", "Santa-Cruz West", "santacruz west"):
            self.posts.clear(); bot.fixes.clear()
            bot.handle_text("1", q)
            text, ids = self.card(); self.assertNotIn("Satna", json.dumps(self.posts)); self.assertIn("1 store", text)
            self.assertNotIn("fix:y", ids)
            self.assertEqual([r["id"] for r in bot.load_map(bot.MAP) if r["locality"] == "Santacruz West"], ["900643"])
            self.assertEqual(self.start(ids)["ids"], ["900643"])

    def test_find_names(self):
        self.assertEqual(places.find_names("check santa cruz west pls", ["Santacruz West", "Satna"]), (["Santacruz West"], "check pls"))
        self.assertEqual(places.find_names("satna", ["Santacruz West", "Satna"])[0], ["Satna"])

    def test_no_did_you_mean_satna(self):
        rows = bot.load_map(bot.MAP)
        self.assertEqual(bot.typos("area santacruz west", rows), [])
        self.assertEqual(bot.typos(nlu.rewrite("santa cruz west", rows)["spec"], rows), [])


class T4_EditMerges(ChatBase):
    def test_edit_keeps_location_adds_product(self):
        bot.handle_text("1", "Santacruz West")
        _, ids = self.card(); old = ids[0].split(":")[1]
        bot.handle_action("1", [i for i in ids if i.startswith("edit")][0])
        self.assertIn("What should I change", self.sent[-1])
        bot.handle_text("1", "Product - Snackible ragi chips")
        text, ids2 = self.card()
        self.assertIn("1 store", text); self.assertIn("3 matching products", text)
        self.assertNotIn("No known locations", " ".join(self.sent))
        job = self.start(ids2)
        self.assertEqual(job["ids"], ["900643"]); self.assertEqual(self.prids(job), ["512340", "512341", "512399"])
        self.assertIn("area santacruz west", job["spec"])

    def test_old_plan_survives_until_new_one_is_confirmed(self):
        bot.handle_text("1", "Santacruz West")
        _, ids = self.card(); bot.handle_action("1", [i for i in ids if i.startswith("edit")][0])
        bot.handle_text("1", "Product - zzzz qqqq")  # fails: old plan must still be there and still editable
        self.assertIn("couldn't find any Blinkit products", self.sent[-1])
        self.assertEqual(self.start(ids)["ids"], ["900643"])

    def test_edit_replaces_location(self):
        bot.handle_text("1", "snackible ragi chips in Kalina")
        _, ids = self.card(); bot.handle_action("1", [i for i in ids if i.startswith("edit")][0])
        bot.handle_text("1", "No only santa cruz west")
        text, ids2 = self.card(); self.assertNotIn("Kalina", text); self.assertIn("3 matching products", text)  # product kept, place replaced
        self.assertEqual(self.start(ids2)["ids"], ["900643"])

    def test_start_a_few_minutes_later(self):
        bot.handle_text("1", "Santacruz West"); _, ids = self.card()
        for p in bot.plans["1"].values(): p["t"] -= 600  # 10 minutes old
        self.assertEqual(self.start(ids)["n"], 1)  # no "That one expired"

    def test_expired_after_fifteen(self):
        bot.handle_text("1", "Santacruz West"); _, ids = self.card()
        for p in bot.plans["1"].values(): p["t"] -= 901
        bot.handle_action("1", ids[0]); self.assertIn("older than 15 minutes", self.sent[-1])


class T5_NoBackticks(ChatBase):
    def test_source_strings(self):
        bad = []
        for fn in ("bot.py", "voice.py", "parse.py", "nlu.py", "analysis.py", "cmds.py"):
            with open(os.path.join(os.path.dirname(__file__), "..", fn), encoding="utf-8") as f: tree = ast.parse(f.read())
            doc = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body
                   and isinstance(n.body[0], ast.Expr) and isinstance(getattr(n.body[0], "value", None), ast.Constant)}
            for n in ast.walk(tree):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and "`" in n.value and id(n) not in doc and n.value != "`":
                    bad.append((fn, n.lineno, n.value[:40]))
        self.assertEqual(bad, [])

    def test_rendered_messages(self):
        for t in ("hi", "help", "menu", "again", "last", "favs", "schedules", "groups", "status", "progress", "cancel", "fav", "fav 3", "delete x", "xyz",
                  "every day 9am pune", "save n = pune", "Santacruz West", "zzzz qqqq in Kalina", "1 per city 1 per city pune"):
            bot.handle_text("1", t)
        for a in ("h:loc", "h:filt", "h:sched", "m:new", "m:cities", "m:help", "m:last", "m:again", "q:custom", "go", "edit", "x", "fix:y"):
            bot.handle_action("1", a)
        bot.handle_text("1", "Santacruz West"); bot.handle_action("1", "go:" + list(bot.plans["1"])[-1])
        bot.handle_unsupported("1")
        out = json.dumps(self.sent + self.posts, ensure_ascii=False)
        self.assertGreater(len(self.sent) + len(self.posts), 20); self.assertNotIn("`", out)
        bot.handle_text("1", "Santacruz West"); bot.handle_action("1", "go:" + list(bot.plans["1"])[-1])
        self.assertNotIn("`", bot.jobs.get_nowait()["jid"] + " ".join(self.sent))

    def test_failure_and_queue_messages(self):
        bot.CONFIRM = False; bot.handle_text("1", "pune"); self.assertNotIn("`", self.sent[-1]); self.assertIn("Queued", self.sent[-1])

    def test_wire_strip_is_a_safety_net(self):
        import urllib.request
        seen = []
        orig = urllib.request.urlopen
        urllib.request.urlopen = lambda req, timeout=0: (seen.append(req.data), type("R", (), {"read": lambda s: b"", "__enter__": lambda s: s, "__exit__": lambda s, *a: None})())[1]
        try:
            os.environ  # post() uses the real function, not the fake
            import importlib; real_post = importlib.reload(bot).post
            try: real_post({"text": {"body": "run `menu` now"}})
            except Exception: pass
        finally:
            urllib.request.urlopen = orig
        self.assertTrue(seen and b"`" not in seen[0] and b"run menu now" in seen[0])


class T6_Menu(ChatBase):
    def test_greeting_all_hours_and_welcome(self):
        self.assertEqual(voice.greeting("Asha", 2), "Hi Asha")
        m = voice.menu("1", "Asha", 2)["interactive"]
        self.assertEqual(m["body"]["text"], 'Hi Asha, *Yellow Spider* here. 🕷️\nCheck live Blinkit prices and stock across any city or dark store.\nType what you need (e.g., _"saffola gold 1l mumbai"_) or tap below.')
        secs = m["action"]["sections"]
        self.assertEqual([s["title"] for s in secs], ["Run a Check", "Saved & Automated", "Support"]); self.assertEqual([len(s["rows"]) for s in secs], [3, 3, 1])
        for s in secs:
            for r in s["rows"]: self.assertLessEqual(len(r["title"]), 24, r); self.assertNotIn("…", r["title"]); self.assertNotIn("rawl", r["title"] + r.get("description", ""))
        self.assertIn("❓ Help & examples", [r["title"] for r in secs[2]["rows"]])

    def test_help_buttons(self):
        c = voice.help_card("1")["interactive"]["action"]["buttons"]
        self.assertEqual([b["reply"]["title"] for b in c], ["📍 Locations", "📊 Filters & Excel", "⏰ Schedules"])


class T7_EtaIstPlural(ChatBase):
    def test_eta(self):
        self.assertTrue(voice.fmt_dur(voice.eta_seconds(1, 116)).startswith("2m")); self.assertEqual(voice.fmt_dur(voice.eta_seconds(1, 3)), "5s")
        self.assertGreater(voice.eta_seconds(10, 3), voice.eta_seconds(1, 3)); self.assertGreater(voice.eta_seconds(2, 116), voice.eta_seconds(1, 116))

    def test_rolling_rate(self):
        bot.DB.d.pop("rate", None)
        bot.learn_rate(1, 116, 1.5 + 116 * 0.9); self.assertAlmostEqual(bot.DB.d["rate"], 0.9, 2)
        bot.learn_rate(1, 116, 1.5 + 116 * 1.4); self.assertAlmostEqual(bot.DB.d["rate"], 1.1, 2)  # 0.6 old + 0.4 new
        bot.DB.d.pop("rate")

    def test_job_id_is_ist(self):
        from datetime import datetime, timezone, timedelta
        jid = bot.job_id(); now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
        self.assertEqual(jid[:8], now.strftime("%Y%m%d"))

    def test_plurals(self):
        self.assertEqual(voice.plural(1, "store"), "1 store"); self.assertEqual(voice.plural(2, "store"), "2 stores")
        self.assertEqual(voice.plural(116, "product"), "116 products"); self.assertEqual(voice.plural(1, "product"), "1 product")
        self.assertIn("1/1 store ·", voice.progress_text(1, 1, 5, 0)); self.assertIn("1/2 stores ·", voice.progress_text(1, 2, 5, 0))
        bot.CONFIRM = False; bot.handle_text("1", "santacruz west")
        self.assertIn("📍 1 store\n", self.sent[-1]); self.assertNotIn("1 stores", self.sent[-1])


if __name__ == "__main__":
    unittest.main()
