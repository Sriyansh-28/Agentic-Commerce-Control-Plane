const API_BASE =
  import.meta.env.VITE_API_BASE ||
  (import.meta.env.DEV ? "http://127.0.0.1:8000" : "/api");

/*
 * Each visitor gets a private sandbox and a short-lived key that only works
 * inside it. The key stays in memory, so a refresh starts a new sandbox.
 */
let apiKey = null;

export async function api(path, { method = "POST", body } = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    method,
    headers: {
      ...(body && { "Content-Type": "application/json" }),
      ...(apiKey && { Authorization: `Bearer ${apiKey}` }),
    },
    body: body && JSON.stringify(body),
  });

  const data = await response.json().catch(() => ({}));

  if (!response.ok) {
    const message =
      typeof data.detail === "string"
        ? data.detail
        : "The request was not accepted.";
    throw new Error(
      response.status === 401 ? "This demo session has ended. Refresh the page." : message
    );
  }

  return data;
}

export async function startSession() {
  const session = await api("/demo/session");
  apiKey = session.api_key;
  return session;
}
