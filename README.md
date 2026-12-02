# yellow-spider-engine

Public runner for a private Android crawler. This repo contains only scripts and the workflow;
it holds no data. At run time the workflow fetches its inputs (PRIDs, pincodes), the crawler APK
and the saved emulator from the private repository `yellow-spider-private` using the
`PRIVATE_REPO_TOKEN` secret, and writes results to a private destination (a Google Sheet).
Nothing sensitive is committed, logged or uploaded as an artifact here.

Runs: `.github/workflows/crawl.yml` (scheduled daily + manual). Hands-off: the first run builds
the emulator and installs the app by itself, and an "update required" screen is handled
automatically. See the private repo's README for the secrets to add.
