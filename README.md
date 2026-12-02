# yellow-spider-engine

Public runner for a private Android crawler. This repo contains only scripts and the
workflow; it holds no data. At run time the workflow fetches its inputs (PRIDs, pincodes) and
the saved emulator from a private repository (`yellow-spider-private`) using the `PRIVATE_REPO_TOKEN`
secret, and writes results to a private destination (a Google Sheet). Nothing sensitive is
committed, logged or uploaded as an artifact here.

Runs: `.github/workflows/crawl.yml` (scheduled daily + manual).

Work is split by pincode: every PRID is crawled at every pincode, and each machine takes a
contiguous share of the pincodes so it rarely has to switch the target app delivery location.
