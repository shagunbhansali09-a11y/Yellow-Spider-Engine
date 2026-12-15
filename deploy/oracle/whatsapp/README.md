# Start a crawl from WhatsApp

Message the bot number from your phone: location IDs (`900001`), plus codes (`6JWRCWRV+HR4`) and/or city names
(`thiruvananthapuram` = all its stores). The bot replies "Started", then "Finished" with a link to the CSV (a private
release in Yellow-Spider-Private). `status` and `help` also work. Only numbers in `WA_ALLOWED` are answered;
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
