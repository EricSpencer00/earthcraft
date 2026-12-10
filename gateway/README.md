# Contribution gateway

A Cloudflare Worker that takes atlas tiles built in visitors' browsers and proposes
them to the dataset. It holds the Hugging Face token, so browsers never do.

For each upload (`POST /v1/tiles`, multipart: `page`, `tile`, `client` and the five
files of the tile folder) it:

1. accepts only the site's origin (`ALLOWED_ORIGINS`);
2. limits each visitor to `PER_VISITOR_PER_HOUR` uploads and the whole Worker to
   `GLOBAL_PER_HOUR`, which keeps it well under the Hub's commit limit that the
   runners share. Visitors are counted by a salted hash of their IP address, kept
   for the current hour only; nothing about them goes into the dataset;
3. holds each tile while it is checked and for a week after its pull request opens,
   so two visitors never propose the same tile;
4. refuses tiles already published in any shard, tiles already in an open pull
   request, and tiles of pages that have no published plan;
5. checks the files (`src/checks.mjs`): exactly the five files, sizes, valid JSON,
   passing receipts for this tile, a `tile.json` that names this tile and lists
   every file with its sha256, a packed region whose chunk records are in bounds,
   and a tile that the page plan lists as land;
6. opens one pull request on the newest shard with those files.

It never merges: each pull request waits for the owner's review. The browser build
is the same generator as the runners' (CI rebuilds a published tile in Chromium and
compares every chunk), but the gateway checks only the files' shape, not their blocks.

## Areas the runners have not reached

A tile can only be built once its page has a published plan and road index. For a
page that has neither, the site calls `POST /v1/pages` (JSON `{page, lonlat}`). The
gateway answers `known` or `planned` when the ledger or a shard already has the page,
and otherwise starts the **Plan atlas page** workflow (`.github/workflows/plan-page.yml`)
with `GH_TOKEN`, at most `PAGES_PER_VISITOR_PER_HOUR` per visitor and `PAGES_PER_HOUR`
in all, and answers `planning`. The workflow runs `scripts/atlas_page.py prepare` on a
free GitHub runner: it publishes the page's `plan.json` and road index, or `skip.json`
for open sea and deferred pages, and leaves the ledger to the runners. The site checks
again every 30 seconds and builds the tile once the plan is there.

## Deploy (Workers Free plan)

`.github/workflows/gateway-deploy.yml` deploys the Worker on every change to
`gateway/` on main, and on demand from the Actions tab. It needs these repository
secrets:

| Secret | What it is |
| --- | --- |
| `CLOUDFLARE_API_TOKEN` | Cloudflare token made from the "Edit Cloudflare Workers" template |
| `CLOUDFLARE_ACCOUNT_ID` | the Cloudflare account that runs the Worker |
| `GATEWAY_HF_TOKEN` | Hugging Face fine-grained token that can open pull requests on `EricSpencer00/earthcraft` and its shards |
| `GATEWAY_GH_TOKEN` | GitHub fine-grained token for this repository only, with Actions: read and write |
| `ATLAS_HF_TOKEN` | Hugging Face token with write access to the dataset and its shards, used by `plan-page.yml` |

The workflow sets the Worker's `HF_TOKEN`, `GH_TOKEN` and a fresh `IP_SALT`, deploys,
and checks `/v1/health`. The Worker's address is in the run summary. Then set
`GATEWAY_URL` in `dashboard/contribute-tile.mjs` to it.

To deploy by hand instead:

```sh
cd gateway
npx wrangler login
npx wrangler secret put HF_TOKEN   # a fine-grained token that can only open pull requests
npx wrangler secret put GH_TOKEN   # starts the Plan atlas page workflow
npx wrangler secret put IP_SALT    # any long random string
npx wrangler deploy
```

The Durable Object (`Quota`) uses SQLite storage, which the Free plan includes.

## Test

```sh
node tests/gateway.mjs
```
