const ALLOWED_METHODS = new Set(["GET", "POST"]);

function jsonError(status, message) {
  return new Response(JSON.stringify({ error: message }), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8" },
  });
}

export async function onRequest(context) {
  const { request, env, params } = context;

  if (request.method === "OPTIONS") {
    return new Response(null, { status: 204 });
  }

  if (!ALLOWED_METHODS.has(request.method)) {
    return jsonError(405, "Method allowed nahi hai.");
  }

  const backendBase = (env.BACKEND_URL || "").trim().replace(/\/+$/, "");
  const appToken = (env.APP_TOKEN || "").trim();

  if (!backendBase || !appToken) {
    return jsonError(503, "Proxy configured nahi hai (BACKEND_URL / APP_TOKEN missing).");
  }

  const pathParts = Array.isArray(params.path) ? params.path : params.path ? [params.path] : [];
  const subPath = pathParts.join("/");
  const incomingUrl = new URL(request.url);
  const targetUrl = `${backendBase}/api/${subPath}${incomingUrl.search}`;

  const headers = new Headers();
  headers.set("X-App-Token", appToken);

  const contentType = request.headers.get("Content-Type");
  if (contentType) headers.set("Content-Type", contentType);

  const clientIp =
    request.headers.get("CF-Connecting-IP") ||
    request.headers.get("X-Forwarded-For") ||
    "";
  if (clientIp) headers.set("X-Forwarded-For", clientIp);

  const init = {
    method: request.method,
    headers,
  };

  if (request.method === "POST") {
    init.body = await request.text();
  }

  try {
    const upstream = await fetch(targetUrl, init);
    const outHeaders = new Headers();
    const ct = upstream.headers.get("Content-Type");
    if (ct) outHeaders.set("Content-Type", ct);
    outHeaders.set("Cache-Control", "no-store");

    return new Response(upstream.body, {
      status: upstream.status,
      headers: outHeaders,
    });
  } catch {
    return jsonError(502, "Backend server se connection nahi ho paya.");
  }
}
