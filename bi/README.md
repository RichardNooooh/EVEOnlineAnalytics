# Evidence App

Evidence presents daily market prices and trade volume from published Parquet marts as a static BI site. It is a read-only presentation layer, not a publisher or a reader of dbt scratch databases.

## Inputs

`scripts/resolve-sources.mjs` reads three `latest.json` manifests once from `EVE_MARKET_DATA_ROOT` (defaulting to `../.local/data` locally or `/data` in Docker Compose):

- `curated/market-marts/latest.json` (`curated_daily_prices`, `curated_trade_volume`)
- `curated/analysis-marts/latest.json` (`dim_types`)
- `typed/everef/reference-data/latest.json` (`regions`)

The DuckDB source queries under `sources/eve_market/` aggregate and filter those Parquet inputs into compact, browser-sized tables for DuckDB-WASM.

## Local Preview & Static Build

Using the Docker Compose `bi` profile (no host `npm` required):

```bash
# Start live dev server at http://localhost:3000
mise run bi:up

# Build the static site into bi/build/
mise run bi:build

# Stop the local dev server
mise run bi:down
```

## Deploying to Cloudflare R2 (`eve-market.answerisnoh.dev`)

Evidence 40 bundles DuckDB-WASM binaries (`33–38 MB`) that exceed Cloudflare Pages' 25 MiB per-file cap. Deploy the static `bi/build/` output (plus optional static Marimo HTML exports) to a dedicated **public Cloudflare R2 bucket** separate from your private S3 data lake:

1. Create a public Cloudflare R2 bucket (e.g. `eve-market-bi`) and connect custom domain `eve-market.answerisnoh.dev` in the R2 bucket settings.
2. Add two Cloudflare **URL Rewrite Transform Rules** (Free-plan compatible) on `eve-market.answerisnoh.dev` so clean SvelteKit routes resolve to their static `index.html` files:
   - **Rule 1 (trailing slash, e.g. `/`):**
     - Match: `http.host eq "eve-market.answerisnoh.dev" and ends_with(http.request.uri.path, "/")`
     - Rewrite path (dynamic): `concat(http.request.uri.path, "index.html")`
   - **Rule 2 (no trailing slash, no extension, e.g. `/prices`):**
     - Match: `http.host eq "eve-market.answerisnoh.dev" and not ends_with(http.request.uri.path, "/") and not (http.request.uri.path contains ".")`
     - Rewrite path (dynamic): `concat(http.request.uri.path, "/index.html")`
3. Copy `bi/.env.example` to `bi/.env` (gitignored, `chmod 600 bi/.env`) and fill in `EVE_MARKET_R2_BUCKET`, `EVE_MARKET_R2_ENDPOINT_URL`, `EVE_MARKET_R2_ACCESS_KEY_ID`, and `EVE_MARKET_R2_SECRET_ACCESS_KEY`.
4. Build, optionally export static Marimo HTML notebooks, and sync to R2:

```bash
mise run bi:build
mise run marimo:export   # optional: writes bi/build/notebooks/{01-eda,03-peer-network}.html
mise run bi:deploy
```
