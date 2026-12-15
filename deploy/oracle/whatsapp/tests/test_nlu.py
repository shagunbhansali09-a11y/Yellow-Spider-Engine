"""One test per client message style (see nlu.py). Rules only, so every test is offline and deterministic."""
import csv, io, json, os, random, sys, tempfile, unittest, zipfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("CRAWL_DIR", tempfile.mkdtemp())
import analysis, bot, nlu, parse, voice

CITIES = "mumbai delhi noida gurugram ghaziabad faridabad bangalore hyderabad chennai kolkata pune lucknow ahmedabad jaipur".split()
ROWS = []
for i, c in enumerate(CITIES):
    for j in range(3):
        r = dict(id=str(900001 + len(ROWS)), plus_code="7JFJ%04d+%02d" % (len(ROWS), j), city=c, lat=str(19 + i * .1 + j * .01), lon=str(72 + i * .1 + j * .01))
        r["locality"] = ["Bandra", "Andheri", "Powai"][j] if c == "mumbai" else ""
        r["neighbourhood"] = ""
        ROWS.append(r)
CAT = nlu.Catalog()
CAT.items = {"476608": ("Saffola Gold Pro Healthy Lifestyle Edible Oil", "1 L", "Saffola"),
             "391003": ("Parachute Coconut Oil", "600 ml", "Parachute"),
             "108920": ("Saffola Masala Oats", "500 g", "Saffola")}


def plan(text):
    spec = nlu.rewrite(text, ROWS, CAT)["spec"]
    return spec, parse.parse_request(spec, ROWS, rng=random.Random(1))


def cities_of(req): return {r["city"] for r in req["stores"]}


class Styles(unittest.TestCase):
    def test_01_marico_1_per_city(self):
        spec, r = plan("marico 1 per city")
        self.assertIn("1 per city", spec); self.assertEqual(len(r["stores"]), len(CITIES))
        self.assertIn("saffola", r["rowfilter"]["brand"]); self.assertIn("parachute", r["rowfilter"]["brand"])

    def test_02_hi_opens_menu(self):
        for t in ("Hi", "Hi!", "hello 🙏", "Namaste"): self.assertEqual(nlu.intent(t), "menu", t)

    def test_03_saffola_gold_mumbai(self):
        spec, r = plan("Check Saffola Gold prices in Mumbai")
        self.assertEqual(cities_of(r), {"mumbai"}); self.assertEqual(r["rowfilter"], {"brand": "saffola gold"})

    def test_04_parachute_600ml_delhi_ncr(self):
        spec, r = plan("what's the price of parachute 600ml in delhi ncr")
        self.assertEqual(cities_of(r), {"delhi", "noida", "gurugram", "ghaziabad", "faridabad"})
        self.assertEqual(r["rowfilter"], {"brand": "parachute", "pack": "600ml"})

    def test_05_marico_all_metros(self):
        spec, r = plan("Need Marico pricing across all metros pls")
        self.assertEqual(cities_of(r), set("mumbai delhi bangalore hyderabad chennai kolkata".split()))
        self.assertEqual(len(r["stores"]), 6); self.assertIn("marico", r["rowfilter"]["brand"])

    def test_06_blr_hyd_chennai(self):
        spec, r = plan("saffola gold 1l blr hyd chennai")
        self.assertEqual(cities_of(r), {"bangalore", "hyderabad", "chennai"})
        self.assertEqual(r["rowfilter"], {"brand": "saffola gold", "pack": "1l"})

    def test_07_oats_at_199_everywhere(self):
        spec, r = plan("can u check if our oats are at 199 everywhere")
        self.assertEqual(r["target"], 199.0); self.assertEqual(r["rowfilter"], {"brand": "oats"})
        self.assertEqual(len(r["stores"]), len(CITIES))  # all-cities scope = one store per city
        csvp = os.path.join(tempfile.mkdtemp(), "o.csv")
        with open(csvp, "w", newline="") as f:
            w = csv.writer(f); w.writerow(["location_id", "price", "inventory"])
            w.writerows([["1", 199, 5], ["2", 199, 5], ["3", 205, 5], ["4", 199, 0]])
        self.assertIn("67% of listings at ₹199 (2/3", analysis.target_line(csvp, 199))

    def test_08_same_as_yesterday(self):
        for t in ("Run the same as yesterday", "run again", "same as yesterday", "again pls", "Run it again!"):
            self.assertEqual(nlu.intent(t), "again", t)
        self.assertIsNone(nlu.intent("saffola again in pune"))  # a real request is not swallowed

    def test_09_bandra_andheri_all_products(self):
        spec, r = plan("Bandra and Andheri, all our products")
        self.assertEqual({x["locality"] for x in r["stores"]}, {"Bandra", "Andheri"})
        self.assertEqual(r["rowfilter"], {}); self.assertIn("all brands", spec)

    def test_10_price_check_pune(self):
        spec, r = plan("price check pune 🙏")
        self.assertEqual(spec, "pune"); self.assertEqual(cities_of(r), {"pune"}); self.assertEqual(r["rowfilter"], {})

    def test_11_image_unsupported(self):
        sent, posts = [], []
        bot.send = lambda to, t: sent.append(t); bot.post = lambda p: posts.append(p)
        bot.handle_unsupported("1")
        self.assertIn("can't read images or voice notes", sent[0]); self.assertEqual(posts[0]["interactive"]["type"], "list")  # the menu

    def test_12_voice_note_unsupported(self):
        sent, posts = [], []
        bot.send = lambda to, t: sent.append(t); bot.post = lambda p: posts.append(p)
        h = bot.H.__new__(bot.H); body = json.dumps({"entry": [{"changes": [{"value": {"messages": [{"id": "wamid.v1", "from": "1", "type": "audio", "audio": {"id": "9"}}]}}]}]}).encode()
        bot.ALLOWED = {"1"}; bot.SECRET = "s"
        import hashlib, hmac, io as _io, threading
        h.headers = {"Content-Length": str(len(body)), "X-Hub-Signature-256": "sha256=" + hmac.new(b"s", body, hashlib.sha256).hexdigest()}
        h.rfile = _io.BytesIO(body); h.wfile = _io.BytesIO(); h.send_response = lambda c: None; h.end_headers = lambda: None
        ts = []; orig = threading.Thread
        threading.Thread = lambda target, args=(), daemon=None: type("T", (), {"start": lambda s: ts.append((target, args))})()
        try: h.do_POST()
        finally: threading.Thread = orig
        self.assertEqual(ts, [(bot.handle_unsupported, ("1",))])

    def test_13_typos_go_through_did_you_mean(self):
        vocab = set(CITIES) | nlu.vocab_words(CAT)
        fixes = voice.suggest("parachut 600ml mumbia", vocab)
        self.assertEqual(fixes, [("parachut", "parachute"), ("mumbia", "mumbai")])
        spec, r = plan(voice.apply_fixes("parachut 600ml mumbia", fixes))
        self.assertEqual(cities_of(r), {"mumbai"}); self.assertEqual(r["rowfilter"], {"brand": "parachute", "pack": "600ml"})

    def test_14_hinglish(self):
        spec, r = plan("Saffola Gold 1 L ka rate Lucknow mein kya hai")
        self.assertEqual(cities_of(r), {"lucknow"}); self.assertEqual(r["rowfilter"], {"brand": "saffola gold", "pack": "1l"})
        self.assertEqual(voice.suggest("ka rate mein kya hai dikhao", set(CITIES)), [])  # Hinglish filler is never "corrected"

    def test_15_excel_of_names_top_10_cities(self):
        csv_bytes = "Product Name,Qty\nSaffola Gold 1 L,3\nparachute coconut oil 600ml,2\nSome Unknown Thing,1\n".encode()
        names = nlu.read_names(csv_bytes, "list.csv")
        self.assertEqual(names, ["Saffola Gold 1 L", "parachute coconut oil 600ml", "Some Unknown Thing"])
        extra, miss = nlu.names_to_spec(names, CAT)
        self.assertEqual(extra, "prid 476608, 391003"); self.assertEqual(miss, ["Some Unknown Thing"])
        cap = nlu.rewrite("check these in top 10 cities", ROWS, CAT)["spec"]
        spec = nlu.rewrite(f"{cap} {extra}", ROWS, CAT)["spec"]
        r = parse.parse_request(spec, ROWS, rng=random.Random(1))
        self.assertEqual(r["prids"], ["476608", "391003"]); self.assertEqual(len(cities_of(r)), 10)

    def test_15b_xlsx_upload(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("xl/sharedStrings.xml", '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>Product</t></si><si><t>Saffola Masala Oats 500g</t></si></sst>')
            z.writestr("xl/worksheets/sheet1.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                       '<row r="1"><c r="A1" t="s"><v>0</v></c></row><row r="2"><c r="A2" t="s"><v>1</v></c></row></sheetData></worksheet>')
        self.assertEqual(nlu.read_names(buf.getvalue(), "x.xlsx"), ["Saffola Masala Oats 500g"])

    def test_no_match_falls_back_to_name_filter(self):
        extra, miss = nlu.names_to_spec(["Quinoa Puffs", "Ragi Mix"], nlu.Catalog())
        self.assertEqual(extra, "brand quinoa puffs|ragi mix"); self.assertEqual(miss, [])
        self.assertTrue(analysis.row_ok({"name": "Ragi Mix 200g"}, {"brand": "quinoa puffs|ragi mix"}))


class Safety(unittest.TestCase):
    def setUp(self):
        bot.refresh_map = lambda: None
        os.makedirs(os.path.dirname(bot.MAP), exist_ok=True)
        with open(bot.MAP, "w", newline="") as f:
            w = csv.DictWriter(f, ["id", "plus_code", "city", "lat", "lon", "locality", "neighbourhood"]); w.writeheader(); w.writerows(ROWS)
        bot.plans.clear(); bot.fixes.clear()

    def test_rewrite_is_idempotent_and_keeps_old_grammar(self):
        for s in ("region south 1 per city prid 476608 in stock", "pune prid 111 222 in stock xlsx", "mumbai brand saffola gold pack 1l",
                  "nearest 5 6JWRCWRV+HR4", "top 2 dense per city discount > 10%", "random 20 state maharashtra"):
            once = nlu.rewrite(s, ROWS)["spec"]
            self.assertEqual(nlu.rewrite(once, ROWS)["spec"], once, s)
            a, b = parse.parse_request(s, ROWS, rng=random.Random(1)), parse.parse_request(once, ROWS, rng=random.Random(1))
            self.assertEqual((a["rowfilter"], a["prids"], len(a["stores"])), (b["rowfilter"], b["prids"], len(b["stores"])), s)
        spec = nlu.rewrite("oats at 199 everywhere", ROWS)["spec"]
        self.assertEqual(nlu.rewrite(spec, ROWS)["spec"], spec)

    def test_bot_end_to_end_confirm_then_queue(self):
        sent, posts = [], []
        bot.send = lambda to, t: sent.append(t); bot.post = lambda p: (posts.append(p), "w")[1]
        bot.CONFIRM = True; bot.BRANDS.clear(); bot.GEO = lambda n, h="": None; bot.SEARCH = lambda *a: []
        while not bot.jobs.empty(): bot.jobs.get()
        bot.handle_text("1", "Need saffola oats at 199 across all metros pls")
        self.assertEqual(posts[-1]["interactive"]["type"], "button")  # confirm card first, nothing queued yet
        self.assertTrue(bot.jobs.empty())
        self.assertIn("target ₹199", json.dumps(posts[-1], ensure_ascii=False))
        bot.handle_action("1", "go:" + list(bot.plans["1"])[-1])
        job = bot.jobs.get_nowait()
        self.assertEqual((job["n"], job["target"]), (6, 199.0)); bot.CONFIRM = False

    def test_again_phrase_reruns_last(self):
        sent, posts = [], []
        bot.send = lambda to, t: sent.append(t); bot.post = lambda p: (posts.append(p), "w")[1]
        bot.CONFIRM = False; bot.DB.d["last"]["1"] = {"spec": "pune", "summary": ""}
        while not bot.jobs.empty(): bot.jobs.get()
        bot.handle_text("1", "Run the same as yesterday")
        self.assertEqual(bot.jobs.get_nowait()["n"], 3)


if __name__ == "__main__":
    unittest.main()
