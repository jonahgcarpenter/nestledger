/* NestLedger shared API client. Web UI calls the same /api endpoints as agents. */
(function () {
  "use strict";

  const TOKEN_KEY = "nestledger.token";

  function getToken() {
    try {
      return (localStorage.getItem(TOKEN_KEY) || "").trim();
    } catch {
      return "";
    }
  }

  function setToken(value) {
    try {
      if (value) localStorage.setItem(TOKEN_KEY, value);
      else localStorage.removeItem(TOKEN_KEY);
    } catch {
      /* storage unavailable */
    }
    updateTokenBadge();
  }

  function authHeaders(extra) {
    const headers = Object.assign({}, extra || {});
    const token = getToken();
    if (token) headers["Authorization"] = "Bearer " + token;
    return headers;
  }

  async function apiFetch(path, options) {
    const opts = Object.assign({}, options || {});
    opts.headers = authHeaders(opts.headers);
    // Default to JSON unless body is FormData
    const isForm = typeof FormData !== "undefined" && opts.body instanceof FormData;
    if (opts.body !== undefined && !isForm && !opts.headers["Content-Type"]) {
      opts.headers["Content-Type"] = "application/json";
    }
    const response = await fetch(path, Object.assign({ credentials: "same-origin" }, opts));
    const contentType = response.headers.get("content-type") || "";
    let data = null;
    if (contentType.includes("application/json")) {
      try {
        data = await response.json();
      } catch {
        data = null;
      }
    } else if (response.status !== 204) {
      try {
        data = await response.text();
      } catch {
        data = null;
      }
    }
    if (!response.ok) {
      const message =
        (data && data.error && data.error.message) ||
        (typeof data === "string" && data.slice(0, 200)) ||
        ("Request failed: " + response.status);
      const error = new Error(message);
      error.status = response.status;
      error.details = data && data.error ? data.error.details : null;
      error.code = data && data.error ? data.error.code : null;
      if (response.status === 401) promptForToken();
      throw error;
    }
    return data;
  }

  function apiGet(path) {
    return apiFetch(path, { method: "GET" });
  }

  function apiJson(method, path, payload) {
    return apiFetch(path, {
      method,
      body: payload === undefined ? undefined : JSON.stringify(payload === undefined ? {} : payload),
    });
  }

  function flash(message, category) {
    const main = document.querySelector("main.shell");
    if (!main) {
      alert(message);
      return;
    }
    const div = document.createElement("div");
    div.className = "flash " + (category || "info");
    div.setAttribute("role", "status");
    div.textContent = message;
    // Insert after nav, before content
    const nav = main.querySelector("nav.nav");
    if (nav && nav.nextSibling) main.insertBefore(div, nav.nextSibling);
    else main.prepend(div);
    div.scrollIntoView({ block: "nearest" });
  }

  function promptForToken() {
    // Only prompt once per page load
    if (promptForToken._prompted) return;
    promptForToken._prompted = true;
    const existing = getToken();
    const value = window.prompt(
      "NestLedger API token required (NESTLEDGER_API_TOKEN). Leave blank for open local use:",
      existing || ""
    );
    if (value === null) return; // cancelled
    setToken(value.trim());
  }

  function updateTokenBadge() {
    const badge = document.getElementById("apiTokenBadge");
    if (!badge) return;
    const has = !!getToken();
    badge.textContent = has ? "API token set" : "API open";
    badge.dataset.state = has ? "set" : "open";
  }

  function wireTokenBadge() {
    const badge = document.getElementById("apiTokenBadge");
    if (!badge) return;
    badge.addEventListener("click", () => {
      const existing = getToken();
      const value = window.prompt(
        "NestLedger API token (stored in this browser only). Leave blank to clear:",
        existing || ""
      );
      if (value === null) return;
      setToken(value.trim());
      flash(value.trim() ? "API token saved in this browser." : "API token cleared.", "success");
    });
    updateTokenBadge();
  }

  document.addEventListener("DOMContentLoaded", wireTokenBadge);

  window.NestLedgerApi = {
    getToken,
    setToken,
    apiFetch,
    apiGet,
    apiJson,
    flash,
    promptForToken,
  };
})();
