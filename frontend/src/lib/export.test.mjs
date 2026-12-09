import assert from "node:assert/strict";
import test from "node:test";

import { exportErrorMessage, filenameFrom, formatBytes, transactionsCsvUrl } from "./export.ts";

test("the CSV url carries the list filter and asks for a byte order mark", () => {
  assert.equal(transactionsCsvUrl({}), "/api/export/transactions.csv?bom=true");
  assert.equal(
    transactionsCsvUrl({ account_id: "a1", from_date: "2026-01-01", to_date: "2026-01-31", transfers: false }),
    "/api/export/transactions.csv?account_id=a1&from_date=2026-01-01&to_date=2026-01-31&transfers=false&bom=true",
  );
  assert.equal(transactionsCsvUrl({ search: "café & bar" }, false), "/api/export/transactions.csv?search=caf%C3%A9+%26+bar");
});

test("the file name comes from the header, only when it is a plain name", () => {
  assert.equal(filenameFrom('attachment; filename="finpilot-export-2026-12-09.zip"', "x.zip"), "finpilot-export-2026-12-09.zip");
  assert.equal(filenameFrom(null, "x.zip"), "x.zip");
  assert.equal(filenameFrom('attachment; filename="../evil.zip"', "x.zip"), "x.zip");
});

test("byte sizes read naturally", () => {
  assert.equal(formatBytes(12), "12 B");
  assert.equal(formatBytes(2048), "2 KB");
  assert.equal(formatBytes(3.5 * 1024 * 1024), "3.5 MB");
});

test("errors say what to do", () => {
  assert.match(exportErrorMessage(429), /later/);
  assert.match(exportErrorMessage(401), /Sign in/);
  assert.match(exportErrorMessage(500), /Try again/);
});
