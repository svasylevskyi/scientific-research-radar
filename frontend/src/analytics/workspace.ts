import { site } from "../appHosts";
import type { components } from "../types/api.generated";
import { clearAnalyticsCookies, consentScope, readChoice, saveChoice, type Choice } from "./consent";

const measurement = "G-GT60BYE3TB";
const scope = consentScope(import.meta.env.VITE_WORKSPACE_ANALYTICS, site, location.origin);
const page = { page_location: "https://workspace.getresearchradar.com/", page_title: "Workspace", page_referrer: "" };
const denied = { analytics_storage: "denied", ad_storage: "denied", ad_user_data: "denied", ad_personalization: "denied" };
const names = { explorer: "Explorer", researcher: "Researcher", professional: "Professional" };
type Quote = components["schemas"]["CheckoutQuoteRead"];
type EventName = "begin_registration" | "sign_up" | "begin_checkout";
type Hit = { name: EventName; params: Record<string, unknown> };
type TagWindow = Window & { dataLayer?: IArguments[]; "ga-disable-G-GT60BYE3TB"?: boolean };

function route() {
  return location.pathname.replace(/\/+$/, "");
}
function registrationPage() { return route() === "/radar/register"; }
function checkoutPage() { return ["/radar/register/plan", "/radar/plans", "/radar/subscription"].includes(route()); }
export function preferencesEnabled(pathname: string) {
  return !!scope && /^\/radar(?:\/|$)/.test(pathname);
}
export const preview = scope?.live === false;
export const live = scope?.live === true;
let session: number | undefined;
export function browserSession() {
  return live && currentChoice() === "allow" ? session : undefined;
}
let storageFailed = false;
let lastSynced: Choice | null = null;
export function currentChoice() {
  return scope && !storageFailed ? readChoice() : null;
}

// A static, referrer-free document keeps the tag out of forms and the SPA's
// routing history. No Google script or global data layer on the app document.
let frame: HTMLIFrameElement | undefined;
let tag: ((...args: unknown[]) => void) | undefined;
let pending: Hit[] = [];

function stop() {
  pending = [];
  session = undefined;
  if (!frame) return;
  const old = frame;
  frame = undefined;
  try {
    const target = old.contentWindow as TagWindow | null;
    if (target) {
      target["ga-disable-G-GT60BYE3TB"] = true;
      tag?.("consent", "update", denied);
      if (target.dataLayer) target.dataLayer.length = 0;
    }
  } catch { /* The frame may already have been discarded. */ }
  tag = undefined;
  old.remove();
}

function canMeasure() {
  return (registrationPage() || checkoutPage()) && currentChoice() === "allow";
}

function start() {
  if (!scope?.live || frame || !canMeasure()) return;
  const iframe = document.createElement("iframe");
  iframe.hidden = true;
  iframe.title = "Workspace analytics";
  iframe.referrerPolicy = "no-referrer";
  iframe.src = "/workspace-analytics.html";
  frame = iframe;
  iframe.onload = () => {
    if (frame !== iframe) return;
    try {
      const target = iframe.contentWindow as TagWindow | null;
      // An SPA fallback or error page is never a suitable measurement document.
      if (!target || target.location.href !== iframe.src || target.document.referrer ||
          target.document.title !== page.page_title || target.document.body?.childElementCount !== 0 ||
          !canMeasure()) return stop();
      target.dataLayer = [];
      function gtag(..._args: unknown[]) { target?.dataLayer?.push(arguments); }
      gtag("consent", "default", denied);
      gtag("set", "ads_data_redaction", true);
      gtag("set", "url_passthrough", false);
      gtag("consent", "update", { ...denied, analytics_storage: "granted" });
      gtag("js", new Date());
      gtag("config", measurement, {
        ...page, send_page_view: false, allow_google_signals: false,
        allow_ad_personalization_signals: false, allow_enhanced_conversions: false,
        cookie_domain: scope.domain, cookie_flags: "SameSite=Lax;Secure",
        cookie_expires: 15552000, cookie_update: false,
      });
      const script = target.document.createElement("script");
      script.async = true;
      script.referrerPolicy = "no-referrer";
      script.src = "https://www.googletagmanager.com/gtag/js?id=" + measurement;
      script.onerror = () => { if (frame === iframe) stop(); };
      target.document.head.append(script);
      tag = gtag;
      gtag("get", measurement, "session_id", (value: unknown) => {
        if (frame !== iframe || !canMeasure() || !/^[0-9]{10}$/.test(String(value))) return;
        session = Number(value);
        window.dispatchEvent(new Event("radar:analytics-session"));
      });
      const queue = pending;
      pending = [];
      queue.forEach(send);
    } catch { stop(); }
  };
  document.body.append(iframe);
}

export function syncConsent() {
  const choice = currentChoice();
  if (!scope) return null;
  lastSynced = choice;
  try {
    if (canMeasure()) start();
    else stop();
    if (choice !== "allow") clearAnalyticsCookies(scope, measurement);
  } catch { stop(); }
  return choice;
}

export function choose(value: Choice) {
  if (!scope) return false;
  storageFailed = !saveChoice(scope, value);
  syncConsent();
  if (live) window.dispatchEvent(new Event("radar:analytics-session"));
  return !storageFailed;
}

export function observeConsent(update: (value: Choice | null) => void) {
  const changed = () => update(syncConsent());
  const check = () => { if (currentChoice() !== lastSynced) changed(); };
  // Cookie changes span sibling hosts, unlike storage events and BroadcastChannel.
  let cookies: CookieStore | undefined;
  try { cookies = window.cookieStore; } catch { /* Use the polling fallback. */ }
  const timer = window.setInterval(check, 2000);
  cookies?.addEventListener("change", check);
  document.addEventListener("visibilitychange", changed);
  window.addEventListener("focus", changed);
  window.addEventListener("pageshow", changed);
  window.addEventListener("pagehide", stop);
  changed();
  return () => {
    window.clearInterval(timer);
    cookies?.removeEventListener("change", check);
    document.removeEventListener("visibilitychange", changed);
    window.removeEventListener("focus", changed);
    window.removeEventListener("pageshow", changed);
    window.removeEventListener("pagehide", stop);
    stop();
  };
}

function send(hit: Hit) {
  // Never throw into authentication or billing, and never backfill a missed event.
  try {
    if (!canMeasure()) return;
    if (preview) {
      window.dispatchEvent(new CustomEvent("radar:analytics-preview", { detail: hit }));
    } else if (tag) {
      tag("event", hit.name, { ...page, ...hit.params, send_to: measurement });
    } else if (frame) {
      pending.push(hit);
    }
  } catch { /* Optional measurement cannot affect the underlying action. */ }
}

export function registrationStarted(status: number, created: boolean) {
  if (registrationPage() && status === 202 && created === true) {
    send({ name: "begin_registration", params: { method: "email" } });
  }
}

export function registrationConfirmed(status: number) {
  if (registrationPage() && status === 201) send({ name: "sign_up", params: { method: "email" } });
}

export function checkoutStarted(quote: Quote | null | undefined) {
  if (!checkoutPage() || !quote || typeof quote.code !== "string" || !Object.hasOwn(names, quote.code) ||
      !["monthly", "annual"].includes(quote.interval) || quote.currency !== "EUR" ||
      !Number.isSafeInteger(quote.net_amount_minor) || quote.net_amount_minor <= 0 ||
      typeof quote.sandbox !== "boolean" || (scope?.live && quote.sandbox)) return;
  const tier = quote.code as keyof typeof names;
  const interval = quote.interval === "annual" ? "yearly" : "monthly";
  const price = quote.net_amount_minor / 100;
  send({ name: "begin_checkout", params: {
    plan_tier: tier, billing_interval: interval, currency: "EUR", value: price,
    items: [{ item_id: tier + "_" + interval, item_name: names[tier], price, quantity: 1 }],
  } });
}
