#!/usr/bin/env node
/**
 * Resolve published Parquet manifests (latest.json) once into EVIDENCE_VAR__*
 * environment variables, then run `evidence sources`.
 */

import { spawnSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const biDir = path.resolve(scriptDir, "..");
const dataRoot = path.resolve(
  process.env.EVE_MARKET_DATA_ROOT?.trim() || path.resolve(biDir, "../.local/data"),
);

function readJson(relPath, label) {
  const fullPath = path.join(dataRoot, relPath);
  if (!existsSync(fullPath)) {
    throw new Error(
      `${label} manifest not found at ${fullPath}. Run ingestion and transformation before building Evidence.`,
    );
  }
  return JSON.parse(readFileSync(fullPath, "utf8"));
}

function resolveParquet(relKey, label) {
  if (typeof relKey !== "string" || !relKey.trim()) {
    throw new Error(`Manifest entry for ${label} is missing or invalid.`);
  }
  const fullPath = path.resolve(dataRoot, relKey);
  if (!existsSync(fullPath)) {
    throw new Error(`Parquet file for ${label} does not exist: ${fullPath}`);
  }
  return fullPath;
}

const marketManifest = readJson("curated/market-marts/latest.json", "Curated market marts");
const analysisManifest = readJson("curated/analysis-marts/latest.json", "Analysis marts");
const referenceManifest = readJson("typed/everef/reference-data/latest.json", "Reference data");

const env = {
  ...process.env,
  EVIDENCE_VAR__CURATED_DAILY_PRICES_PARQUET: resolveParquet(
    marketManifest.marts?.curated_daily_prices,
    "curated_daily_prices",
  ),
  EVIDENCE_VAR__CURATED_TRADE_VOLUME_PARQUET: resolveParquet(
    marketManifest.marts?.curated_trade_volume,
    "curated_trade_volume",
  ),
  EVIDENCE_VAR__DIM_TYPES_PARQUET: resolveParquet(
    analysisManifest.marts?.dim_types,
    "dim_types",
  ),
  EVIDENCE_VAR__REF_REGIONS_PARQUET: resolveParquet(
    referenceManifest.dimensions?.regions,
    "ref_regions",
  ),
  EVIDENCE_VAR__BUILD_ID: String(marketManifest.build_id ?? ""),
  EVIDENCE_VAR__BUILT_AT: String(marketManifest.built_at ?? ""),
  EVIDENCE_VAR__MIN_MARKET_DATE: String(marketManifest.min_market_date ?? ""),
  EVIDENCE_VAR__MAX_MARKET_DATE: String(marketManifest.max_market_date ?? ""),
  EVIDENCE_VAR__ACCEPTED_MARKET_DATES: String(marketManifest.accepted_market_dates ?? 0),
};

console.log(
  `[resolve-sources] data_root=${dataRoot} build_id=${env.EVIDENCE_VAR__BUILD_ID} range=${env.EVIDENCE_VAR__MIN_MARKET_DATE}..${env.EVIDENCE_VAR__MAX_MARKET_DATE}`,
);

const evidenceBin = path.join(biDir, "node_modules", ".bin", "evidence");
const cmd = existsSync(evidenceBin) ? evidenceBin : "npx";
const args = existsSync(evidenceBin)
  ? ["sources", ...process.argv.slice(2)]
  : ["evidence", "sources", ...process.argv.slice(2)];

const result = spawnSync(cmd, args, {
  cwd: biDir,
  env,
  stdio: "inherit",
});

process.exit(result.status ?? 1);
