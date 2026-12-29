# Contribution gateway

A Cloudflare Worker that adds the atlas tiles visitors build on the site. It holds the GitHub
token that starts workflows, so browsers never do.

A visitor's browser builds a tile for a preview that stays on their device. Choosing to add it
sends only its name (`POST /v1/tiles`, JSON `{page, tile, simple}`); no blocks are uploaded, so
none need trusting or review. The gateway:

1. accepts only the site's origin (`ALLOWED_ORIGINS`);
2. limits each visitor to `PER_VISITOR_PER_HOUR` requests and the whole Worker to
   `GLOBAL_PER_HOUR`. Visitors are counted by a salted hash of their IP address, kept for the
   current hour only; nothing about them goes into the dataset;
3. refuses tiles already published in any shard, tiles of pages with no published plan, and
   tiles the plan does not list (open sea);
4. picks random unbuilt tiles from across the same page as decoys (`src/decoys.mjs`): 16, or
   48 for a simple tile (rural, few buildings), never a ring around the asked-for one;
5. starts the **Build contributed tiles** workflow (`.github/workflows/build-tiles.yml`) with the
   sorted set, and holds the tile for three hours so a second request starts nothing.

The workflow rebuilds every tile of the set from public inputs with the browser's generator
(`scripts/contribution_build.py`) and publishes them in one commit, so neither the dataset nor
its history says which tile was asked for.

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
`gateway/`, or to a site module it bundles, on main, and on demand from the Actions tab. It needs these repository
secrets:

| Secret | What it is |
| --- | --- |
| `CLOUDFLARE_API_TOKEN` | Cloudflare token made from the "Edit Cloudflare Workers" template |
| `CLOUDFLARE_ACCOUNT_ID` | the Cloudflare account that runs the Worker |
| `GATEWAY_GH_TOKEN` | GitHub fine-grained token for this repository only, with Actions: read and write |
| `ATLAS_HF_TOKEN` or `GATEWAY_HF_TOKEN` | Hugging Face token with write access to the dataset and its shards, used by `plan-page.yml` and `build-tiles.yml` (never by the Worker) |

The workflow sets the Worker's `GH_TOKEN` and a fresh `IP_SALT`, deploys,
and checks `/v1/health`. The Worker's address is in the run summary. Then set
`GATEWAY_URL` in `dashboard/contribute-tile.mjs` to it.

To deploy by hand instead:

```sh
cd gateway
npx wrangler login
npx wrangler secret put GH_TOKEN   # starts the Plan atlas page and Build contributed tiles workflows
npx wrangler secret put IP_SALT    # any long random string
npx wrangler deploy
```

The Durable Object (`Quota`) uses SQLite storage, which the Free plan includes.

## Test

```sh
node tests/gateway.mjs
```
