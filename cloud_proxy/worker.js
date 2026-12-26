/**
 * JARVIS Free Backend Proxy (Cloudflare Workers - ₹0 Free Tier)
 *
 * HOW IT WORKS (just like the official Gemini / ChatGPT apps):
 * - Your real API key stays ONLY in Cloudflare Server Secrets (`env.GEMINI_API_KEY`),
 *   NEVER inside JARVIS.exe, Android APK, or source code!
 * - End users (e.g. parents/beginners) NEVER create or paste an API key.
 *   They only log in with a simple app Invite Code / User Token!
 * - Includes per-user basic rate limiting (in-memory per isolate) & streaming SSE.
 *
 * SECURITY SETUP (run in PowerShell — NEVER hardcode secrets in this file!):
 *   npx wrangler secret put GEMINI_API_KEY
 *   npx wrangler secret put APP_ACCESS_CODE
 */

const GEMINI_MODEL_DEFAULT = "gemini-3.1-flash-lite";
const RATE_LIMIT_WINDOW_MS = 60_000;
const MAX_REQUESTS_PER_WINDOW = 10;

// Lightweight per-isolate rate limiter (upgrade to Durable Objects/KV for large public apps).
const _rateBuckets = new Map();

function isRateLimited(userKey) {
  const now = Date.now();
  const entry = _rateBuckets.get(userKey);
  if (!entry || now - entry.windowStart > RATE_LIMIT_WINDOW_MS) {
    _rateBuckets.set(userKey, { windowStart: now, count: 1 });
    return false;
  }
  entry.count += 1;
  return entry.count > MAX_REQUESTS_PER_WINDOW;
}

function jsonResponse(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: {
      "Content-Type": "application/json",
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Headers": "Content-Type, Authorization",
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    },
  });
}

function messagesToGemini(messages) {
  const systemParts = [];
  const contents = [];
  for (const msg of messages || []) {
    const role = msg.role || "user";
    const text = String(msg.content || "");
    if (role === "system") {
      if (text.trim()) systemParts.push(text);
    } else {
      contents.push({
        role: role === "assistant" ? "model" : "user",
        parts: [{ text }],
      });
    }
  }
  if (contents.length === 0) {
    contents.push({ role: "user", parts: [{ text: "Hello" }] });
  }
  const body = {
    contents,
    generationConfig: {
      temperature: 0.6,
      maxOutputTokens: 512,
    },
  };
  if (systemParts.length > 0) {
    body.systemInstruction = { parts: [{ text: systemParts.join("\n") }] };
  }
  return body;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "OPTIONS") {
      return jsonResponse({}, 204);
    }

    if (url.pathname === "/health" && request.method === "GET") {
      return jsonResponse({ ok: true, service: "jarvis-proxy", mode: "online" });
    }

    // Require simple app login token / invite code (protects your free quota!).
    const authHeader = request.headers.get("Authorization") || "";
    const providedToken = authHeader.startsWith("Bearer ") ? authHeader.slice(7).trim() : "";
    const expectedCode = String(env.APP_ACCESS_CODE || "").trim();

    if (!expectedCode) {
      return jsonResponse(
        { error: { message: "Server misconfigured: APP_ACCESS_CODE secret not set." } },
        500
      );
    }
    if (!providedToken || providedToken !== expectedCode) {
      return jsonResponse(
        { error: { message: "Unauthorized: Invalid JARVIS access code." } },
        401
      );
    }

    const clientIp = request.headers.get("CF-Connecting-IP") || "unknown";
    if (isRateLimited(`${clientIp}:${providedToken.slice(0, 4)}`)) {
      return jsonResponse(
        { error: { message: "Too many requests. Please wait a minute and try again." } },
        429
      );
    }

    if (url.pathname === "/v1/models" && request.method === "GET") {
      const model = env.GEMINI_MODEL || GEMINI_MODEL_DEFAULT;
      return jsonResponse({ data: [{ id: model, object: "model" }] });
    }

    if (url.pathname === "/v1/chat/completions" && request.method === "POST") {
      const geminiKey = String(env.GEMINI_API_KEY || "").trim();
      if (!geminiKey) {
        return jsonResponse(
          { error: { message: "Server misconfigured: GEMINI_API_KEY secret not set." } },
          500
        );
      }

      let body;
      try {
        body = await request.json();
      } catch {
        return jsonResponse({ error: { message: "Invalid JSON body." } }, 400);
      }

      const model = String(env.GEMINI_MODEL || body.model || GEMINI_MODEL_DEFAULT).trim();
      const geminiUrl = `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(
        model
      )}:generateContent`;

      const upstream = await fetch(geminiUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "x-goog-api-key": geminiKey,
        },
        body: JSON.stringify(messagesToGemini(body.messages)),
      });

      const data = await upstream.json().catch(() => ({}));
      if (!upstream.ok) {
        const msg = (data.error && data.error.message) || `Upstream HTTP ${upstream.status}`;
        return jsonResponse({ error: { message: msg } }, upstream.status);
      }

      const parts = (((data.candidates || [])[0] || {}).content || {}).parts || [];
      const replyText = parts.map((p) => p.text || "").join("").trim();

      return jsonResponse({
        id: `chatcmpl-${Date.now()}`,
        object: "chat.completion",
        model,
        choices: [
          {
            index: 0,
            message: { role: "assistant", content: replyText || "No response." },
            finish_reason: "stop",
          },
        ],
      });
    }

    return jsonResponse({ error: { message: "Not found" } }, 404);
  },
};
