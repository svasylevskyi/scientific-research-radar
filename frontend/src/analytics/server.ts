import { linkAnalytics } from "../api/client";
import type { User } from "../types/auth";
import type { components } from "../types/api.generated";
import { browserSession, currentChoice, live } from "./workspace";

function withdraw() {
  // Works even after logout. The HttpOnly receipt has no other authority.
  return fetch("/api/v1/analytics/withdraw", {
    method: "POST", credentials: "same-origin", referrerPolicy: "no-referrer", keepalive: true,
  }).then(response => response.ok, () => false);
}

export function observeServerConsent(user: User | null) {
  if (!live || (user && (user.role !== "user" || !user.is_active || user.is_super_admin))) return;
  let previous = "";
  let stopped = false;
  let linking = false;
  let retryAt = 0;
  let cookies: CookieStore | undefined;

  function check() {
    if (stopped || linking) return;
    const choice = currentChoice();
    if (choice !== "allow") {
      if ((choice === "deny" || previous) && previous !== "revoked" &&
          (previous !== "retry" || Date.now() >= retryAt)) {
        previous = "revoked";
        void withdraw().then(ok => {
          if (!ok && previous === "revoked") {
            previous = "retry";
            retryAt = Date.now() + 30000;
          }
        });
      }
      return;
    }
    if (!user || Date.now() < retryAt) return;
    // The browser sends the shared preference and GA cookie directly to the
    // same-origin API. No account identifier or client ID in the request body.
    let pair: string[];
    try {
      pair = document.cookie.split(/;\s*/).filter(x => /^(rr_analytics|_ga)=/.test(x)).sort();
    } catch { return; }
    if (pair.length !== 2 || !/^_ga=GA1\.\d+\.\d{1,12}\.\d{9,12}$/.test(pair[0]!)) return;
    const body: components["schemas"]["BrowserSession"] = { session_id: browserSession() };
    const key = pair.join(";") + "/" + (body.session_id ?? "");
    if (previous === key) return;
    linking = true;
    void linkAnalytics(body).catch(() => false).then(ok => {
      if (ok) previous = key;
      else retryAt = Date.now() + 30000;
    }).finally(() => {
      linking = false;
      // Withdrawal may have raced the response setting the receipt.
      if (currentChoice() !== "allow") {
        retryAt = 0;
        if (stopped) void withdraw();
        else {
          previous = "retry";
          check();
        }
      }
    });
  }

  try { cookies = window.cookieStore; } catch { /* Use the timer. */ }
  cookies?.addEventListener("change", check);
  window.addEventListener("radar:analytics-session", check);
  window.addEventListener("focus", check);
  const timer = window.setInterval(check, 2000);
  check();
  return () => {
    stopped = true;
    cookies?.removeEventListener("change", check);
    window.removeEventListener("radar:analytics-session", check);
    window.removeEventListener("focus", check);
    window.clearInterval(timer);
  };
}
