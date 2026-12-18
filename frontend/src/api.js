// Single place for talking to the backend. No API keys ever live in the frontend:
// the browser only knows the backend URL; Gemini/Groq keys exist only on the server.
export const API_URL = import.meta.env.VITE_API_URL;
export const MAX_UPLOAD_MB = 5;

export async function readError(response, fallback) {
  const err = await response.json().catch(() => ({}));
  return (typeof err.detail === "string" && err.detail) || fallback;
}

export async function postJSON(path, body, fallbackMessage) {
  let response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error("Could not reach the server. It may be waking up - please try again in a moment.");
  }
  if (!response.ok) {
    throw new Error(await readError(response, fallbackMessage));
  }
  return response.json();
}
