const API_BASE =
  import.meta.env.VITE_API_BASE ||
  (import.meta.env.DEV ? "http://127.0.0.1:8000" : "/api");

/*
 * The owner's key lives in sessionStorage: a refresh keeps you signed in, and
 * closing the tab signs you out.
 */
const STORE = "agentguard-key";

export const hasKey = () => Boolean(sessionStorage.getItem(STORE));
export const signOut = () => sessionStorage.removeItem(STORE);

export class SignedOut extends Error {}

function explain(detail) {
  if (typeof detail === "string") {
    return detail;
  }
  if (Array.isArray(detail)) {
    return detail
      .map(({ loc, msg }) => `${String(loc.at(-1)).replaceAll("_", " ")}: ${msg}`)
      .join(". ");
  }
  return "The request was not accepted.";
}

export async function api(path, body, method = body ? "POST" : "GET") {
  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers: {
        ...(body && { "Content-Type": "application/json" }),
        Authorization: `Bearer ${sessionStorage.getItem(STORE)}`,
      },
      body: body && JSON.stringify(body),
    });
  } catch {
    throw new Error("AgentGuard could not be reached. Check your connection.");
  }

  const data = await response.json().catch(() => ({}));
  if (response.status === 401) {
    throw new SignedOut(explain(data.detail));
  }
  if (!response.ok) {
    throw new Error(explain(data.detail));
  }
  return data;
}

/* Keeps the key only if it belongs to an owner. */
export async function signIn(key) {
  sessionStorage.setItem(STORE, key.trim());
  try {
    const me = await api("/me");
    if (!me.roles.includes("admin")) {
      throw new Error("That key works, but it is not an owner key.");
    }
    return me;
  } catch (error) {
    signOut();
    throw error;
  }
}
