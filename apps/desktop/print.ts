/** UI-only status precedence. The server still checks the device, grant and content digest. */
export type PrintResult =
  | "driver_accepted"
  | "printed_verified"
  | "failed_before_send"
  | "unknown";

export function mergePrintResult(
  previous: PrintResult | undefined,
  incoming: PrintResult,
): PrintResult {
  if (previous === "printed_verified") return previous;
  if (previous === "failed_before_send" && incoming !== previous) return "unknown";
  if (incoming === "printed_verified") return incoming;
  if (previous === "unknown" || (previous === "driver_accepted" && incoming === "failed_before_send")) {
    return "unknown";
  }
  return incoming;
}
