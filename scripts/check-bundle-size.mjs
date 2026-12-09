#!/usr/bin/env node
// Fails when the largest route's first-load JS exceeds frontend/bundle-budget.json.
// Run after `npm run build` in frontend/:  node ../scripts/check-bundle-size.mjs
import { readFileSync } from "node:fs";

const stats = JSON.parse(readFileSync(".next/diagnostics/route-bundle-stats.json", "utf8"));
const { maxFirstLoadUncompressedJsBytes: budget } = JSON.parse(readFileSync("bundle-budget.json", "utf8"));

const worst = stats.reduce((a, b) => (b.firstLoadUncompressedJsBytes > a.firstLoadUncompressedJsBytes ? b : a));
const kb = (n) => `${(n / 1024).toFixed(0)} KiB`;
console.log(`Largest first-load JS: ${worst.route} ${kb(worst.firstLoadUncompressedJsBytes)} (budget ${kb(budget)})`);
if (worst.firstLoadUncompressedJsBytes > budget) {
  console.error("Bundle budget exceeded. Trim the route or raise frontend/bundle-budget.json on purpose.");
  process.exit(1);
}
