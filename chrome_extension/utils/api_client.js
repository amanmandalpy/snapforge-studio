/**
 * SnapForge Studio API client for the Chrome Extension.
 */

export function normalizeServerUrl(url) {
  const cleaned = String(url || "http://127.0.0.1:8000").trim().replace(/\/+$/, "");
  return cleaned || "http://127.0.0.1:8000";
}

export async function pingServer(serverUrl, token) {
  const base = normalizeServerUrl(serverUrl);
  if (!token) {
    throw new Error("Extension API token is required.");
  }
  const resp = await fetch(`${base}/api/extension/ping/`, {
    method: "GET",
    headers: {
      Authorization: `Token ${token.trim()}`,
      Accept: "application/json",
    },
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.error || data.detail || `Server responded with HTTP ${resp.status}`);
  }
  return data;
}

export async function uploadScreenshot(serverUrl, token, payload) {
  const base = normalizeServerUrl(serverUrl);
  if (!token) {
    throw new Error("Extension API token is not configured in Settings.");
  }
  const resp = await fetch(`${base}/api/extension/upload/`, {
    method: "POST",
    headers: {
      Authorization: `Token ${token.trim()}`,
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify(payload),
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.error || data.detail || `Upload failed (HTTP ${resp.status})`);
  }
  return data;
}
