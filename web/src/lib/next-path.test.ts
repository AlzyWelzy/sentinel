// Run: npm test (node's own test runner).
import assert from "node:assert/strict";
import { test } from "node:test";

import { safeNext } from "./next-path.ts";

test("paths on this site are kept", () => {
  assert.equal(safeNext("/invite?token=abc"), "/invite?token=abc");
  assert.equal(safeNext("/logs?q=disk full"), "/logs?q=disk full");
});

test("anything that leaves the site falls back", () => {
  for (const next of [
    null,
    "",
    "overview",
    "https://evil.example.com",
    "//evil.example.com",
    "/\\evil.example.com",
    "/\t/evil.example.com",
    "/\n/evil.example.com",
    "/\r/evil.example.com",
    "/\u0000x",
  ]) {
    assert.equal(safeNext(next), "/overview", JSON.stringify(next));
  }
  // What a browser makes of them: another site.
  assert.equal(new URL("/\t/evil.example.com", "https://app.example.com").host, "evil.example.com");
  assert.equal(new URL("/\\evil.example.com", "https://app.example.com").host, "evil.example.com");
});
