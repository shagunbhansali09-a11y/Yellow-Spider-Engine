# Start a crawl from WhatsApp

Message the bot number from your phone: location IDs (`900001`), plus codes (`6JWRCWRV+HR4`) and/or city names
(`thiruvananthapuram` = all its stores). The bot replies "Started", then "Finished" with a link to the CSV (a private
release in Yellow-Spider-Private). `help` lists everything. Only numbers in `WA_ALLOWED` are answered;
every webhook call is checked with the Meta app secret signature.

Does not clash with the daily run: own output folder, own lock (one ad-hoc job at a time, others queue), only
`ADHOC_WORKERS` (6, about 5 requests/s with ADHOC_DELAY=1.2; each worker uses about 66 MB) extra workers on the same exit node. Replies are free-form service messages inside
Meta's 24 h window, which are free. Uses the official Cloud API only.

## One-time Meta setup (about 15 min, you do this)
1. developers.facebook.com > My Apps > Create App > type **Business** > add product **WhatsApp**.
2. WhatsApp > API Setup: Meta gives a free **test number** and a **Phone number ID**. Add your own phone under
   "To" and verify the code (this is the number that messages the bot; no new SIM needed).
   Optional later: add a real number under Phone numbers.
3. Token: business.facebook.com > Settings > Users > **System users** > Add (Admin) > Add assets (your app, full control)
   > Generate token, permissions `whatsapp_business_messaging`, never expires. Put in `WA_TOKEN`.
4. App Settings > Basic > **App secret** > `WA_APP_SECRET`. Invent a random `WA_VERIFY_TOKEN`.
5. `WA_ALLOWED` = your number, digits only with country code (e.g. 919876543210).
6. Tailscale admin: DNS > enable **HTTPS certificates**; Access controls: allow Funnel for the VM
   (`"nodeAttrs": [{"target": ["tag:ci"], "attr": ["funnel"]}]`).
7. On the VM: edit `/etc/blinkit-crawl.env`, then `sudo bash /opt/blinkit-crawl/engine/deploy/oracle/whatsapp/setup_whatsapp.sh`
   (prints the public https URL).
8. Meta > WhatsApp > Configuration > Webhook: Callback URL = that URL, Verify token = `WA_VERIFY_TOKEN`, Verify and save,
   then subscribe to field **messages**.
9. From your phone, message the test number: `help`.

Note: with the test number, messaging works only to numbers you added in step 2.


## Client experience (all plain rules, no AI at runtime)
- `hi` opens a tap menu (new crawl, pick a city, run last again, favourites, last results, schedules). Cities and quick picks are WhatsApp lists, so nothing to remember.
- Every typed or tapped crawl gets a confirm card: stores, products, ETA, [Start] [Edit] [Cancel]. Scheduled runs skip it (`WA_CONFIRM=0` turns it off).
- Typos get a did-you-mean (`difflib`): "Did you mean *Pune*?" [Yes] [No].
- Progress: WhatsApp can't edit sent messages, so runs of 8+ stores post a bar every 10% (`▓▓▓▓▓░░░░░ 50%`, `WA_PROGRESS_STEP` to change); `progress` shows it any time.
- Built for brands auditing their own price presence on Blinkit. Done is a per-product price-consistency snapshot: most common price and its share of listings, range, plus OOS / not-listed counts, and the stores that differ. `WA_METRICS` picks and orders the segments (`overall,price,range,mrp,below_mrp,discount,differs,oos,notlisted`); `WA_TOP_PRODUCTS` (3) sets how many products show (least consistent first).
- Two CSVs arrive as WhatsApp documents: `...-stores.csv` (one row per store x product: live price, MRP, discount %, stock, most common price, difference; stores that differ first) and `...-products.csv` (one row per product). Add `xlsx` for Excel.
- `again` repeats your last crawl, `⭐` saves it, `favs` lists favourites, `fav 2` runs one. Replying *again* to any old result re-runs that result.
- Clients: `WA_ALLOWED=919111111111:Asha:Saffola,919222222222:Ravi`. Names are used in greetings (falls back to the WhatsApp profile name). The optional third field is a default brand: it is added to every crawl that same client starts (`again`, favourites and schedules too) unless they type `brand X` or `all brands`.

## Commands
Price crawler only. Combine freely, e.g. `region south 1 per city prid 476608 in stock xlsx`.

| Kind | Examples |
|---|---|
| Sampling | `1 per city`, `3 per city`, `random 50`, `state maharashtra`, `region south`, `pin 560`, `nearest 5 <pluscode>`, `within 10 km <pluscode>` |
| Areas | `area Bandra`, `area Koramangala, Indiranagar`, `pin 560`, `top 5 dense`, `top 2 dense per city` (needs the enriched map; `top N dense` falls back to ~2 km grid cells without it) |
| Landmark | `near Phoenix Mall mumbai 3 km`, `2 km of Phoenix Mall pune` (looked up once on OpenStreetMap, cached in `state/landmarks.json`; adding the city avoids the wrong mall) |
| Products | `prid 12345, 67890` crawls only those (minutes, not a full pass) |
| Row filters | `brand saffola`, `pack 1l`, `in stock`, `discount > 10%` (applied to the CSV before upload) |
| Output | CSV link + text summary (in-stock %, average price, cheapest/costliest store); add `xlsx` for an Excel file, one sheet per city (needs `python3-openpyxl`, installed by setup_whatsapp.sh) |
| Groups | `save north = delhi, noida, gurugram`, `crawl north`, `groups`, `delete north` |
| Schedules | `every day 9am north`, `schedules`, `unschedule 2` (IST; a slot missed by over an hour is skipped) |
| Runs | `status`, `progress` (stores done, ETA), `cancel`, `cancel all` |

Notes: `1 per city` picks the store closest to the city's centre. Regions and states come from a fixed table in
`regions.py` (a `state` column in location_map.csv overrides it). `pin` and `area` need the enriched map: run `python3 enrich_map.py location_map.csv location_map_enriched.csv cache.jsonl` once
(free OpenStreetMap Nominatim, 1 request/s, about 50 min for 2,633 stores, resumable), then replace `pids/http/location_map.csv` in the private repo with the result. The bot never calls Nominatim. Groups and schedules live in `state/bot_state.json`. Ad-hoc output older than 30 days is removed
(`ADHOC_KEEP_DAYS`). Max stores per request: `ADHOC_MAX_STORES` (default 400).
Tests: `python3 -m unittest discover -s deploy/oracle/whatsapp/tests`.

## Plain-language requests (no AI, rules only)
`nlu.py` rewrites free text into the grammar above before the usual did-you-mean and confirm card, so nothing starts unconfirmed.
City aliases (blr, hyd, bombay, ncr...), groups (`metros`, `top 10 cities`, `all cities`/`everywhere` = 1 store per city), pack sizes
(`1l`, `600ml`, `500g`), Hinglish/filler words, `marico` = all its brands, `at 199` (reported in Done as the share of listings at ₹199),
`same as yesterday` / `run again` (re-runs your last request). Images, voice notes and videos get a polite "type it instead" + the menu.
An uploaded Excel/CSV of product names is matched to PRIDs through `state/catalog.csv` (learned from finished crawls); names not in it
are listed as skipped, and if none match the names become a name filter. Run tests: `python3 -m unittest discover -s tests`.

## Chat-failure fixes (places, products, Edit)
- Places: area names match with any spacing (`santa cruz west` = Santacruz West). Anything else (Kalina, Mumbai University) is looked up with free Photon, then Nominatim as backup, cached in `state/landmarks.json`; the bot picks the nearest 1-3 stores within 5 km.
- Products: with no product named the 116 Marico products are checked. A product or brand not in that catalog (`snackible ragi chips`, `product - ragi chips`, `search for snackible`) is looked up on Blinkit search (`psearch.py`, plain requests through the crawler's exit node, `WA_SEARCH_PROXY` to change or empty to disable), cached 24 h in `state/product_search.json`, and only the matched PRIDs are crawled. If Blinkit refuses the search the bot says so; it does not work around it. The search page parser (`/prn/<slug>/prid/<id>` links) is untested against live Blinkit.
- Edit: tapping Edit then replying merges the reply into the plan (new place replaces the place, new product replaces the product). Plans live 15 minutes (`WA_PLAN_TTL`); an old plan stays valid until used, cancelled or expired.
- ETA = stores x products x seconds per item (1.1 default, `ADHOC_SEC_PER_ITEM`, refined from finished runs). Job IDs are IST. No backticks are ever sent.
- Tests: `python3 -m unittest discover -s tests` (offline; Photon and Blinkit answers are fixtures in `tests/fixtures`).

## Finding PRIDs (no Blinkit search)
Blinkit's `/s/` search is blocked for us and is never called. Product text -> PRID goes through `prindex.py`:
1. **Local index** `state/prindex.json` (slug from `/prn/<slug>/prid/<id>`), 0 requests per query. Build/refresh weekly on the VM:
   `python3 prindex.py build [pages.txt]` (robots.txt sitemaps, nested indexes, 2.5 s gap, max 400 files; `pages.txt` = optional brand/category URLs).
2. **Link harvest**: set `PRINDEX_HARVEST=/path/harvest.txt` for `http_crawl.py`; product links on pages it already fetches are appended there and merged into the index (`Search.merge_harvest`, or `prindex.py harvest FILE`).
3. **Web fallback** when the index misses: Brave Search API (`BRAVE_API_KEY`, free tier) else DuckDuckGo HTML, query `site:blinkit.com/prn <text>`; cached 24 h; hits join the index. `PRINDEX_WEB=0` turns it off.
4. **Paste a Blinkit product link or a PRID**: always accepted.
Weekly cron: `0 3 * * 0 cd /opt/blinkit-crawl/engine/deploy/oracle/whatsapp && python3 prindex.py build`.
Blinkit returns 403 for robots.txt/sitemap from the VM and via the home exit node, so `build` finds nothing there. The index then grows from
**crawl catalog**: set `PRINDEX_CATALOG=/path/catalog.tsv` for `http_crawl.py` (every product name/unit seen on pages it already fetches),
then `python3 prindex.py catalog /path/catalog.tsv` (daily, after the crawl) merges it. Plus the web fallback and pasted links.
