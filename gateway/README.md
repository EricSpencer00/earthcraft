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

## Deploy (Workers Free plan)

```sh
cd gateway
npx wrangler login
npx wrangler secret put HF_TOKEN   # a fine-grained token that can only open pull requests
npx wrangler secret put IP_SALT    # any long random string
npx wrangler deploy
```

Then set `GATEWAY_URL` in `dashboard/contribute-tile.mjs` to the Worker's URL.

The Durable Object (`Quota`) uses SQLite storage, which the Free plan includes.

## Test

```sh
node tests/gateway.mjs
```
