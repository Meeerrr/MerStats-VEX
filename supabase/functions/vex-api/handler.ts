// Forwards the desktop app's requests to the VEX Events API, adding the API key
// here so that it never ships inside the app.

const VEX_API_URL = "https://events.vex.com/api/v2";

const ALLOWED_PATHS = [
  /^\/teams$/,
  /^\/teams\/\d+\/skills$/,
  /^\/events$/,
  /^\/events\/\d+\/divisions\/\d+\/(rankings|matches)$/,
];

const ALLOWED_PARAMS: Record<string, RegExp> = {
  "number[]": /^[\w -]{1,20}$/,
  "sku[]": /^[\w-]{1,40}$/,
  "page": /^\d{1,5}$/,
  "per_page": /^\d{1,3}$/,
};

// Repeated searches are answered from memory to save API quota
const CACHE_MS = 60_000;
const CACHE_MAX_ENTRIES = 500;

function json(status: number, body: string, headers: Record<string, string> = {}): Response {
  return new Response(body, { status, headers: { "Content-Type": "application/json", ...headers } });
}

function error(status: number, message: string, headers: Record<string, string> = {}): Response {
  return json(status, JSON.stringify({ message }), headers);
}

export function createHandler(apiKey: string, vexApiUrl = VEX_API_URL) {
  const cache = new Map<string, { body: string; expires: number }>();

  return async (req: Request): Promise<Response> => {
    if (req.method !== "GET") return error(405, "Only GET is supported");
    if (!apiKey) return error(500, "ROBOT_EVENTS_KEY is not set in the function's secrets");

    const url = new URL(req.url);
    const path = url.pathname.replace(/^.*?\/vex-api(?=\/|$)/, "");
    if (!ALLOWED_PATHS.some((allowed) => allowed.test(path))) return error(404, "Unknown endpoint");

    for (const [name, value] of url.searchParams) {
      if (!Object.hasOwn(ALLOWED_PARAMS, name) || !ALLOWED_PARAMS[name].test(value)) {
        return error(400, `Invalid parameter: ${name}`);
      }
    }

    const target = `${path}?${url.searchParams}`;
    const cached = cache.get(target);
    if (cached && cached.expires > Date.now()) return json(200, cached.body);

    try {
      const res = await fetch(vexApiUrl + target, {
        headers: { Authorization: `Bearer ${apiKey}`, Accept: "application/json" },
        signal: AbortSignal.timeout(15_000),
      });
      const body = await res.text();

      if (res.status === 200) {
        if (cache.size >= CACHE_MAX_ENTRIES) cache.clear();
        cache.set(target, { body, expires: Date.now() + CACHE_MS });
        return json(200, body);
      }
      if (res.status === 401 || res.status === 403) return error(502, "The VEX API rejected the proxy's key");

      const retryAfter = res.headers.get("Retry-After");
      return error(res.status >= 400 ? res.status : 502, `VEX API answered HTTP ${res.status}`,
        retryAfter ? { "Retry-After": retryAfter } : {});
    } catch (e) {
      console.error(e);
      return error(504, "The VEX API could not be reached");
    }
  };
}
