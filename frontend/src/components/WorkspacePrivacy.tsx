import CloseRounded from "@mui/icons-material/CloseRounded";
import ShieldOutlined from "@mui/icons-material/ShieldOutlined";
import { Box, Button, IconButton, Link, Paper, Typography } from "@mui/material";
import { createContext, useContext, useEffect, useRef, useState, type PropsWithChildren, type ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { choose, currentChoice, observeConsent, preferencesEnabled, preview, syncConsent } from "../analytics/workspace";
import type { Choice } from "../analytics/consent";
import { observeServerConsent } from "../analytics/server";
import { useAuth } from "../auth/AuthContext";
import { publicHome } from "../appHosts";

const Settings = createContext<ReactNode>(null);

export function CookieSettings() {
  return useContext(Settings);
}

export function WorkspacePrivacy({ children }: PropsWithChildren) {
  const { pathname } = useLocation();
  if (!preferencesEnabled(pathname)) return children;
  return <Preferences path={pathname}>{children}</Preferences>;
}

function Preferences({ children, path }: PropsWithChildren<{ path: string }>) {
  const { user } = useAuth();
  const [choice, setChoice] = useState(currentChoice);
  const [open, setOpen] = useState(!choice);
  const [failed, setFailed] = useState(false);
  const settings = useRef<HTMLButtonElement>(null);
  const reject = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLElement>(null);
  const manual = useRef(false);

  useEffect(() => observeConsent(setChoice), []);
  useEffect(() => observeServerConsent(user), [user]);
  useEffect(() => { setChoice(syncConsent()); }, [path]);
  useEffect(() => { setOpen(!choice); }, [choice]);

  function close() {
    setOpen(false);
    if (manual.current) settings.current?.focus({ preventScroll: true });
    manual.current = false;
  }

  function decide(value: Choice) {
    if (!choose(value)) {
      setChoice(null);
      setFailed(true);
      return;
    }
    setChoice(value);
    setFailed(false);
    close();
  }

  useEffect(() => {
    const card = panel.current;
    if (!open || !card) return;
    if (manual.current) reject.current?.focus({ preventScroll: true });
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented && !document.querySelector('[aria-modal="true"]')) close();
    };
    // Keep focused fields and submit buttons reachable above the non-modal banner.
    const root = document.documentElement;
    const before = root.style.scrollPaddingBottom;
    const resize = new ResizeObserver(() => { root.style.scrollPaddingBottom = card.offsetHeight + 24 + "px"; });
    resize.observe(card);
    const reveal = (e: FocusEvent) => {
      const field = e.target;
      if (field instanceof HTMLElement && !card.contains(field) && !field.closest('[aria-modal="true"]') &&
          field.getBoundingClientRect().bottom > card.getBoundingClientRect().top) {
        field.scrollIntoView({ block: "center", behavior: "instant" });
      }
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("focusin", reveal);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("focusin", reveal);
      resize.disconnect();
      root.style.scrollPaddingBottom = before;
    };
  }, [open]);

  const button = (
    <Link component="button" type="button" ref={settings} color="inherit"
      aria-expanded={open} aria-controls={open ? "analytics-choice" : undefined}
      sx={{ fontWeight: 650, fontSize: 14, minHeight: 32, textUnderlineOffset: "3px",
        "&:focus-visible": { outline: "2px solid currentColor", outlineOffset: 3 } }}
      onClick={() => {
        manual.current = true;
        setOpen(true);
        reject.current?.focus({ preventScroll: true });
      }}>
      Cookie settings
    </Link>
  );

  return (
    <Settings.Provider value={button}>
      {children}
      {open && (
        <Paper id="analytics-choice" component="section" ref={panel}
          aria-labelledby="analytics-heading" aria-describedby="analytics-copy"
          sx={{ position: "sticky", bottom: "max(12px, env(safe-area-inset-bottom))",
            zIndex: theme => theme.zIndex.appBar + 1, mx: "auto", mb: 1.5,
            width: "min(1076px, calc(100% - 24px))", maxHeight: "85dvh", overflow: "auto",
            borderRadius: "18px", border: "1px solid #cbdcd9", boxShadow: "0 10px 40px #071a2b26",
            display: "grid", alignItems: "center", gap: 1.75, p: { xs: 2, md: 2.5 }, pr: { md: 6 },
            gridTemplateColumns: { xs: "1fr", md: "42px 1fr auto" },
            "& button:focus-visible, & a:focus-visible": { outline: "3px solid #3271cd", outlineOffset: 2 } }}>
          <Box sx={{ display: { xs: "none", md: "grid" }, placeItems: "center", alignSelf: "start",
            bgcolor: "#dbfaf2", color: "primary.dark", width: 42, height: 42, borderRadius: "50%" }}>
            <ShieldOutlined />
          </Box>
          <Box>
            <Typography id="analytics-heading" component="h2" variant="h6" sx={{ fontSize: 17, pr: 3, mb: 0.5 }}>
              Your privacy choices
            </Typography>
            <Typography id="analytics-copy" variant="body2" sx={{ color: "#415969", lineHeight: 1.5 }}>
              May we use Google Analytics cookies to measure signups and checkout starts? Your choice applies across Radar
              for six months. Change it anytime in Cookie settings.{" "}
              <Link href={publicHome + "privacy"} target="_blank" rel="noopener noreferrer"
                sx={{ color: "#076957", fontWeight: 650 }}>Privacy notice</Link>
            </Typography>
            <Typography component="div" role="status" variant="caption" sx={{ color: "primary.dark", fontWeight: 650, mt: 0.5 }}>
              {failed ? "This browser couldn’t save your choice. Analytics is off. You can close this message and continue." :
                choice === "allow" ? "Analytics accepted. " : choice === "deny" ? "Analytics rejected. " : ""}
              {preview && "Preview only. No data goes to Google."}
            </Typography>
          </Box>
          <Box sx={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 1,
            "& button": { fontSize: { xs: 13, sm: 14 }, minHeight: 44, px: { xs: 0.5, sm: 2 }, lineHeight: 1.25,
              bgcolor: "#08765f", boxShadow: "none", "&:hover": { bgcolor: "primary.dark" } } }}>
            <Button ref={reject} variant="contained" onClick={() => decide("deny")}>Reject analytics</Button>
            <Button variant="contained" onClick={() => decide("allow")}>Accept analytics</Button>
          </Box>
          <IconButton aria-label="Close cookie settings without changing your choice" onClick={close}
            sx={{ position: "absolute", right: 6, top: 6 }}><CloseRounded fontSize="small" /></IconButton>
        </Paper>
      )}
    </Settings.Provider>
  );
}
