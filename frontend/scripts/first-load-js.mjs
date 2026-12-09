#!/usr/bin/env node
// Prints first-load JavaScript per route (gzip bytes) from a finished
// `next build`. Usage: node scripts/first-load-js.mjs [--json] [--max-kb N]
// Exit code 1 when --max-kb is given and a route exceeds it.
import { readFileSync, existsSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const statsPath = join(root, ".next/diagnostics/route-bundle-stats.json");
if (!existsSync(statsPath)) {
  console.error("No build output found. Run `npm run build` first.");
  process.exit(2);
}
const args = process.argv.slice(2);
const asJson = args.includes("--json");
const maxIdx = args.indexOf("--max-kb");
const maxKb = maxIdx >= 0 ? Number(args[maxIdx + 1]) : null;

const cache = new Map();
function gz(path) {
  if (!cache.has(path)) {
    cache.set(path, gzipSync(readFileSync(join(root, path))).length);
  }
  return cache.get(path);
}

const rows = JSON.parse(readFileSync(statsPath, "utf8"))
  .map((r) => ({
    route: r.route,
    chunks: r.firstLoadChunkPaths.filter((p) => p.endsWith(".js")).length,
    gzipKb: r.firstLoadChunkPaths
      .filter((p) => p.endsWith(".js"))
      .reduce((sum, p) => sum + gz(p), 0) / 1024,
  }))
  .sort((a, b) => a.route.localeCompare(b.route));

if (asJson) {
  console.log(JSON.stringify(rows, null, 2));
} else {
  const w = Math.max(...rows.map((r) => r.route.length), 5);
  console.log(`${"route".padEnd(w)}  first-load JS (gzip)  chunks`);
  for (const r of rows) {
    console.log(`${r.route.padEnd(w)}  ${r.gzipKb.toFixed(1).padStart(14)} KB  ${String(r.chunks).padStart(6)}`);
  }
}
if (maxKb !== null) {
  const over = rows.filter((r) => r.gzipKb > maxKb);
  if (over.length) {
    for (const r of over) console.error(`over budget: ${r.route} ${r.gzipKb.toFixed(1)} KB > ${maxKb} KB`);
    process.exit(1);
  }
}
