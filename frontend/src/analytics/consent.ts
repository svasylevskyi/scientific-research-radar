// Shared with Radar's Webflow footer. Never infer analytics consent from login or
// the required legal agreement. No UTM, account, challenge or GA identifier here.
export type Choice = "allow" | "deny";
export type Scope = { live: boolean; domain: string };
const key = "rr_analytics";
const production = "getresearchradar.com";
const flags = "; Path=/; Secure; SameSite=Lax";

export function consentScope(mode: string, site: string, origin: string): Scope | null {
  if (site === "workspace" && origin === "https://workspace." + production) {
    return mode === "live" ? { live: true, domain: production } : null;
  }
  if (mode !== "preview") return null;
  const { hostname, protocol } = new URL(origin);
  if (site === "single" && ["localhost", "127.0.0.1", "[::1]"].includes(hostname)) {
    return { live: false, domain: "" };
  }
  // appHosts has already checked the split workspace against server configuration.
  if (site === "workspace" && protocol === "https:" && hostname.startsWith("workspace.") &&
      !hostname.endsWith("." + production)) {
    return { live: false, domain: hostname.slice("workspace.".length) };
  }
  return null;
}

function expiry(start: number): number {
  const d = new Date(start);
  const day = d.getUTCDate();
  d.setUTCMonth(d.getUTCMonth() + 7, 0);
  d.setUTCDate(Math.min(day, d.getUTCDate()));
  return d.getTime();
}

export function readChoice(): Choice | null {
  try {
    const values = document.cookie.split(/;\s*/).filter(pair => pair.startsWith(key + "="));
    if (values.length !== 1) return null;
    const match = /^rr_analytics=v1\.(allow|deny)\.(\d{13})$/.exec(values[0]!);
    const now = Date.now();
    if (!match || Number(match[2]) > now || expiry(Number(match[2])) <= now) return null;
    return match[1] as Choice;
  } catch {
    return null;
  }
}

function domainFlag(scope: Scope) {
  return scope.domain ? "; Domain=" + scope.domain : "";
}

export function saveChoice(scope: Scope, choice: Choice) {
  const ms = Date.now();
  const value = key + "=v1." + choice + "." + ms;
  try {
    document.cookie = value + "; Expires=" + new Date(expiry(ms)).toUTCString() + flags + domainFlag(scope);
    return readChoice() === choice && document.cookie.split(/;\s*/).includes(value);
  } catch {
    return false;
  }
}

export function clearAnalyticsCookies(scope: Scope, measurement: string) {
  try {
    for (const name of ["_ga", "_ga_" + measurement.slice(2)]) {
      const erase = name + "=; Max-Age=0" + flags;
      document.cookie = erase;
      if (scope.domain) document.cookie = erase + domainFlag(scope);
    }
  } catch { /* Storage blocked. Collection still stops. */ }
}
