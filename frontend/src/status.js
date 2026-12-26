/* For display only. The server decides again, with its own clock. */
export function statusOf(limit, now) {
  if (limit.revoked_at) {
    return "Revoked";
  }
  if (new Date(limit.expires_at).getTime() <= now) {
    return "Ended";
  }
  return "Active";
}
