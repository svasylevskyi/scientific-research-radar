import { radarPathname } from "./workspaceRoutes";

declare global {
  interface Window { radarPublicOrigin: string | null }
}

// Only the server configuration chooses an origin. Never accept a return host
// from a query parameter or client navigation state.
const publicOrigin = window.radarPublicOrigin;
const workspace = publicOrigin?.replace("https://", "https://workspace.");
const admin = publicOrigin?.replace("https://", "https://admin.");
export const site = !publicOrigin ? "single"
  : window.location.origin === workspace ? "workspace"
  : window.location.origin === admin ? "admin" : "public";
export const publicHome = site === "admin" || site === "workspace" ? publicOrigin + "/" : "/";

/** Match Caddy's document redirects for client-side React Router transitions. */
export function externalDestination({ pathname, search, hash }: Pick<Location, "pathname" | "search" | "hash">) {
  if (!publicOrigin) return;
  const path = radarPathname(pathname.toLowerCase());
  const target = /^\/admin(\/|$)/.test(path) ? admin
    : /^\/radar(\/|$)/.test(path) ? workspace
    : ["/plans", "/contact", "/about", "/privacy", "/terms"].includes(path) ? publicOrigin
    : undefined;
  if (target && target !== window.location.origin) return target + pathname + search + hash;
}
