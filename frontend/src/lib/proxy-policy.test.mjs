import assert from "node:assert/strict";
import { test } from "node:test";

import {
  BodyTooLargeError,
  agentKeyAllowed,
  bodyCapFor,
  capStream,
  clientAddressHeaders,
  declaredLengthTooLarge,
  FORWARD_REQUEST_HEADERS,
  isInternalAddress,
} from "./proxy-policy.ts";

test("the idempotency key reaches the backend, hop-by-hop headers do not", () => {
  assert.ok(FORWARD_REQUEST_HEADERS.includes("idempotency-key"));
  assert.ok(FORWARD_REQUEST_HEADERS.includes("cookie"));
  for (const hop of ["host", "connection", "transfer-encoding", "upgrade", "x-api-key", "x-forwarded-for"]) {
    assert.ok(!FORWARD_REQUEST_HEADERS.includes(hop), hop);
  }
});

test("agent keys are refused everywhere except /api/ingest/", () => {
  assert.equal(agentKeyAllowed("/api/agent/summary", true), false);
  assert.equal(agentKeyAllowed("/api/auth/login", true), false);
  assert.equal(agentKeyAllowed("/api/agent/summary", false), true);
  assert.equal(agentKeyAllowed("/api/ingest/notifications", true), true);
});

test("body caps per path", () => {
  assert.equal(bodyCapFor("/api/auth/login"), 64 * 1024);
  assert.equal(bodyCapFor("/api/ingest/notifications"), 8 * 1024);
  assert.ok(bodyCapFor("/api/imports/preview") > 20 * 1024 * 1024);
  assert.ok(bodyCapFor("/api/import/csv") > 20 * 1024 * 1024);
  assert.ok(bodyCapFor("/api/dashboard/portfolio/imports/commit") > 10 * 1024 * 1024);
  assert.ok(bodyCapFor("/api/dashboard/portfolio/imports/commit") < 11 * 1024 * 1024);
  assert.equal(bodyCapFor("/api/import/csv/other"), 64 * 1024);
  assert.ok(bodyCapFor("/api/dashboard/qr-bills/scan") > 8 * 1024 * 1024);
  assert.ok(bodyCapFor("/api/dashboard/qr-bills/scan") < 9 * 1024 * 1024);
  assert.equal(bodyCapFor("/api/dashboard/qr-bills/parse"), 64 * 1024);
});

test("declared length", () => {
  assert.equal(declaredLengthTooLarge(null, 10), false);
  assert.equal(declaredLengthTooLarge("10", 10), false);
  assert.equal(declaredLengthTooLarge("11", 10), true);
  assert.equal(declaredLengthTooLarge("-1", 10), true);
  assert.equal(declaredLengthTooLarge("104857600", 65536), true);
});

test("internal addresses", () => {
  for (const ip of ["127.0.0.1", "10.1.2.3", "172.18.0.5", "192.168.1.9", "::1", "::ffff:172.18.0.5", "fd00::1", "fe80::1"]) {
    assert.equal(isInternalAddress(ip), true, ip);
  }
  for (const ip of ["8.8.8.8", "172.32.0.1", "2001:db8::1", "", "garbage", null]) {
    assert.equal(isInternalAddress(ip), false, String(ip));
  }
});

test("client address comes from the tunnel only when the peer is internal and trust is on", () => {
  const base = { cfConnectingIp: "203.0.113.9", xForwardedFor: "203.0.113.9, 172.18.0.2" };
  assert.deepEqual(clientAddressHeaders({ ...base, trustProxyHeaders: true, peer: "172.18.0.2" }), {
    "cf-connecting-ip": "203.0.113.9",
    "x-forwarded-for": "203.0.113.9, 172.18.0.2",
  });
  // Public peer: client-supplied values are discarded.
  assert.deepEqual(clientAddressHeaders({ ...base, trustProxyHeaders: true, peer: "198.51.100.4" }), {});
  // Unknown peer, or trust off: nothing is passed on.
  assert.deepEqual(clientAddressHeaders({ ...base, trustProxyHeaders: true, peer: null }), {});
  assert.deepEqual(clientAddressHeaders({ ...base, trustProxyHeaders: true, peer: "" }), {});
  assert.deepEqual(clientAddressHeaders({ ...base, trustProxyHeaders: false, peer: "172.18.0.2" }), {});
});

test("garbage in the forwarded headers is dropped, never passed on", () => {
  const out = clientAddressHeaders({
    trustProxyHeaders: true,
    peer: "127.0.0.1",
    cfConnectingIp: "not-an-ip\r\nx-evil: 1",
    xForwardedFor: "1.2.3.4, junk, 5.6.7.8",
  });
  assert.deepEqual(out, { "x-forwarded-for": "1.2.3.4, 5.6.7.8" });
});

test("capStream passes small bodies and errors past the cap", async () => {
  const chunk = new Uint8Array(10);
  const run = async (chunks, cap) => {
    const source = new ReadableStream({
      start(c) {
        for (let i = 0; i < chunks; i++) c.enqueue(chunk);
        c.close();
      },
    });
    let total = 0;
    for await (const part of source.pipeThrough(capStream(cap))) total += part.byteLength;
    return total;
  };
  assert.equal(await run(3, 30), 30);
  await assert.rejects(() => run(4, 30), BodyTooLargeError);
});
