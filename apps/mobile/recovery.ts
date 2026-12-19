/** Safe display actions for the mobile order page. No local command queue. */
export type Result =
  | { state: "draft_created"; receipt: { saleRef: string } }
  | { state: "accepted"; objectRef: string }
  | { state: "unknown" }
  | { state: "reconciliation_required" };

export function afterDisconnect(
  response: Result | undefined,
  currentAccess: boolean,
  sameEpoch: boolean,
): "authenticate" | "query" | "show-draft" | "show-object" | "reconcile" {
  if (!currentAccess) return "authenticate";
  if (!sameEpoch) return "reconcile";
  switch (response?.state) {
    case "draft_created": return "show-draft";
    case "accepted": return "show-object";
    case "reconciliation_required": return "reconcile";
    default: return "query";
  }
}
