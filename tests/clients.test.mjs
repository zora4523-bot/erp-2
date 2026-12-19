import { test } from "node:test";
import assert from "node:assert/strict";
import { mergePrintResult } from "../apps/desktop/print.ts";
import { afterDisconnect } from "../apps/mobile/recovery.ts";

test("lost reply stays a lookup and never re-submits", () => {
  assert.equal(afterDisconnect(undefined, true, true), "query");
  assert.equal(afterDisconnect({ state: "unknown" }, true, true), "query");
  assert.equal(afterDisconnect({ state: "accepted", objectRef: "ref_0001" }, true, true), "show-object");
});
test("current access and epoch precede displaying a receipt", () => {
  const response = { state: "draft_created", receipt: { saleRef: "sale_001" } };
  assert.equal(afterDisconnect(response, true, true), "show-draft");
  assert.equal(afterDisconnect(response, false, true), "authenticate");
  assert.equal(afterDisconnect(response, true, false), "reconcile");
  assert.equal(afterDisconnect({ state: "reconciliation_required" }, true, true), "reconcile");
});
test("a late driver event cannot undo physical confirmation", () => {
  for (const result of ["failed_before_send", "unknown", "driver_accepted", "printed_verified"]) {
    assert.equal(mergePrintResult("printed_verified", result), "printed_verified");
  }
});
test("conflicts are held for reconciliation", () => {
  assert.equal(mergePrintResult("driver_accepted", "failed_before_send"), "unknown");
  assert.equal(mergePrintResult("unknown", "driver_accepted"), "unknown");
  assert.equal(mergePrintResult("unknown", "printed_verified"), "printed_verified");
  assert.equal(mergePrintResult("failed_before_send", "printed_verified"), "unknown");
});
