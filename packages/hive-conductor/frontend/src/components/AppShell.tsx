import { type ReactNode, useEffect, useRef, useState } from "react";
import { clearUiState } from "../lib/uiState";
import type { NavItem } from "../lib/shellNav";
import { contributions } from "../packageRegistry";
import { LandingSuggestionBanner } from "./LandingSuggestionBanner";
import { LastSurfaceTracker } from "./LastSurfaceTracker";
import { NavLink, Outlet } from "react-router-dom";
import { useUser } from "../App";
import { AppearanceToggle } from "./AppearanceToggle";
import { DegradedBanner } from "./DegradedBanner";
import { WorkspaceTabs } from "./WorkspaceTabs";
import { ProjectTabs } from "./ProjectTabs";
import { WorkspaceShare } from "./WorkspaceShare";
import { WorkspaceAgentPersonaControl } from "./WorkspaceAgentPersona";
import { WorkspaceToolBindings } from "./WorkspaceToolBindings";
import { PersonaWizard } from "./PersonaWizard";
import { WorkspaceAgentDock } from "./WorkspaceAgentDock";
import {
  Home,
  KeyRound,
  Palette,
  Settings,
} from "lucide-react";

// #2862 / ADR-120326-b51e decision 1: primary navigation is Project-first.
// The permanent rail carries only what nearly every user needs: the
// Workspace Home (the Workspace-wide composition projection surface) and
// the account utilities whose scope-correct surface sits outside a Project
// (the module migration inventory's utility carve-out). Every subsystem
// destination (Chat, Goals, Attention, Approvals, DAG Builder, DAG Runs,
// Schedules, Missions, Backlog, Capabilities, Quotas, Inner Temple, RSI,
// Containers, CLI, Audit, Design Studio) keeps its deep-link route until
// its #2274 retirement row burns (decision 7: deletion-last, never a route
// purge), but holds no permanent nav row: its contextual entry is the
// module's widget inside a Project composition (components/
// ProjectComposition.tsx) or on Home, per
// docs/architecture/PROJECT-FIRST-MODULE-MIGRATION-INVENTORY.md and
// packages/hive-conductor/docs/route-inventory.md.
const fullNav = [
  // #1048 / #2274: Home is the default Workspace landing; legacy Dashboard
  // page deleted (old /dashboard URL redirects to /home).
  { to: "/home", icon: Home, label: "Home" },
  // Account utilities (#58): credential router scope is managed where the
  // scope lives — outside any one Project.
  { to: "/credentials", icon: KeyRound, label: "Credentials" },
  // Account settings (#1050): same utility rule.
  { to: "/settings", icon: Settings, label: "Settings" },
];

// #2862: nav entries for package-contributed surfaces. The shell owns the
// sidebar, but the *entries* for package UI come from the contribution
// manifest via src/packageRegistry.ts — a package lands its nav by editing
// its manifest, not by patching shell-owned lists. Entries carry no scope:
// mount-state honesty happens at the route (PackageMountGate), and
// authorization stays at the API. Decision 1 of ADR-120326-b51e forbids a
// permanent Design Studio destination, so the canvas manifest contributes
// no nav row: the studio stays reachable at its deep links and contextually
// through the design module's widget. (NavItem's shape lives in
// lib/shellNav.ts.)
const PACKAGE_ICONS = {
  palette: Palette,
} as const;

const packageNav: NavItem[] = contributions.flatMap((contribution) =>
  contribution.nav.map((entry) => {
    const icon = PACKAGE_ICONS[entry.icon as keyof typeof PACKAGE_ICONS];
    if (!icon) {
      throw new Error(
        `package "${contribution.id}" nav entry "${entry.to}" names icon "${entry.icon}" with no shell mapping in AppShell.tsx PACKAGE_ICONS`,
      );
    }
    return { to: entry.to, icon, label: entry.label };
  }),
);


// #1417 review: gated entries are only shown for sessions the canonical
// authorization policy lets act on them (admins pass every gate, as in the
// backend), so the nav never advertises a screen whose mutations all 403.
async function logout() {
  try {
    // frontend-typed-client: allow pre-existing banked raw fetch (was :60); line shifted by the #97 DegradedBanner import/render above.
    await fetch("/v1/auth/logout", { method: "POST", credentials: "same-origin" });
  } catch {
    // best effort — even if it fails, redirecting lets the user log in fresh.
  }
  // Nothing of this account's stays behind for the next one (#1418).
  clearUiState();
  // #2671: the shell title carries the owner-ratified product name — the
  // Maistro family brand plus this app's Conductor identity — not the
  // retired theme.
  // Stay inside the app (which auto-shows Login when no session); going
  // to "/" dumps the user at the external catalog page with no obvious way back.
  window.location.href = import.meta.env.BASE_URL || "/";
}

export function AppShell({ children }: { children?: ReactNode }) {
  const user = useUser();
  // #2862: the shell reads no live capability snapshot — every permanent nav
  // row is ungated, and the scoped surfaces gate themselves at the route
  // (#373's contract lives at PermissionBoundary + the API).
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isMobile, setIsMobile] = useState(false);
  const drawerRef = useRef<HTMLElement>(null);
  const menuButtonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const media = window.matchMedia("(max-width: 900px)");
    const update = () => setIsMobile(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  // Keyboard journeys (#370): opening the drawer moves focus into the menu;
  // closing it (close button, overlay click, or a nav link) restores focus to
  // the trigger instead of stranding the user on <body> so the next Tab
  // restarts the page. The restore runs only after an actual open→closed
  // transition: a narrow viewport's first render also lands here with
  // drawerOpen already false, and stealing focus for the hamburger then would
  // jump the user past the skip link before they pressed anything (Codex
  // review on PR #2530). The drawer has no Escape handler; do not claim one.
  const drawerWasOpenRef = useRef(false);
  useEffect(() => {
    if (drawerOpen) {
      drawerWasOpenRef.current = true;
      drawerRef.current?.querySelector<HTMLElement>("a, button")?.focus();
    } else if (drawerWasOpenRef.current) {
      drawerWasOpenRef.current = false;
      if (isMobile) menuButtonRef.current?.focus();
    }
  }, [drawerOpen, isMobile]);
  // #2862: no permanent nav row carries an authorization gate anymore — the
  // scoped surfaces are URL-only, so #373's gating lives at the surface
  // (PermissionBoundary + the API), not in the chrome. The rail is the
  // permanent Project-first rows plus whatever the package manifests
  // contribute.
  const nav: NavItem[] = [...fullNav, ...packageNav];
  // #2671/#2862: the shell title carries the owner-ratified product name —
  // mAIstro's Workshop — not the retired theme words or the Conductor name.
  const shellTitle = "mAIstro's Workshop";

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">Skip to main content</a>
      {/* #1050/#1822: stamp last surface for recent-return landing. */}
      <LastSurfaceTracker />
      <button
        ref={menuButtonRef}
        className="hamburger"
        onClick={() => setDrawerOpen(true)}
        aria-label="Open menu"
        aria-expanded={drawerOpen}
        aria-controls="mobile-navigation"
      >
        <span /><span /><span />
      </button>

      <div
        className={`drawer-overlay${drawerOpen ? " open" : ""}`}
        onClick={() => setDrawerOpen(false)}
        aria-hidden="true"
      />

      <nav
        ref={drawerRef}
        id="mobile-navigation"
        className={`drawer${drawerOpen ? " open" : ""}`}
        aria-label="Primary navigation"
        aria-hidden={isMobile && !drawerOpen}
        inert={isMobile && !drawerOpen ? true : undefined}
      >
        <div className="drawer-header">
          <span style={{ fontFamily: "var(--hand)", fontSize: 20, fontWeight: 700 }}>{shellTitle}</span>
          <AppearanceToggle />
          <button className="drawer-close" onClick={() => setDrawerOpen(false)} aria-label="Close menu">&#x2715;</button>
        </div>
        <div style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)", padding: "0 12px 8px" }}>
          Multi-agent · multi-MCP · Force Convergence sandbox
        </div>
        {user && (
          <div className="drawer-user">
            <span className="hex-badge" style={{ background: user.role === "admin" ? "var(--danger)" : "var(--accent)", color: "var(--paper)" }}>{user.role}</span>
            <NavLink to="/profile" style={{ fontFamily: "var(--mono)", fontSize: 12, color: "inherit", textDecoration: "none" }}>{user.username}</NavLink>
            {user.did && <span style={{ fontSize: 12, opacity: 0.6 }} title={user.did}>DID</span>}
          </div>
        )}
        <div className="drawer-nav">
          {nav.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              className={({ isActive }) => `drawer-link${isActive ? " active" : ""}`}
              end={item.to === "/cli"}
              onClick={() => setDrawerOpen(false)}
              title={item.label}
            >
              <span className="drawer-link-icon"><item.icon size={16} strokeWidth={1.5} /></span>
              <span>{item.label}</span>
            </NavLink>
          ))}
        </div>
        <div style={{ flex: 1 }} />
        <button className="drawer-link" style={{ borderTop: "1px solid var(--rule)", marginTop: 8 }} onClick={() => void logout()}>
          <span className="drawer-link-icon">&#x2192;</span>
          <span>Sign out {user?.username}</span>
        </button>
      </nav>

      <nav className="icon-sidebar" aria-label="Primary navigation">
        {nav.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            className={({ isActive }) => `nav-icon${isActive ? " active" : ""}`}
            end={item.to === "/cli"}
            title={item.label}
          >
            <span aria-hidden><item.icon size={16} strokeWidth={1.5} /></span>
            <span className="nav-icon-label">{item.label}</span>
          </NavLink>
        ))}
        <div style={{ flex: 1 }} />
        <AppearanceToggle />
        {user && (
          <div
            className="nav-icon"
            style={{
              color: "var(--pencil)",
              fontSize: 12,
              fontFamily: "var(--mono)",
              lineHeight: 1.2,
              textAlign: "center",
              padding: "6px 0",
              borderTop: "1px solid var(--rule)",
              marginTop: 4,
            }}
            title={`Signed in as ${user.username} (${user.role}) — click to sign out`}
          >
            <span
              style={{
                display: "inline-block",
                padding: "1px 4px",
                borderRadius: 2,
                background: user.role === "admin" ? "var(--danger)" : "var(--accent)",
                color: "var(--paper)",
                fontWeight: 700,
                fontSize: 12,
                letterSpacing: 0.5,
              }}
            >
              {(user.role || "user").toUpperCase()}
            </span>
            <div style={{ fontSize: 12, marginTop: 3, color: "var(--ink)" }}>
              {user.username}
            </div>
          </div>
        )}
        <button
          type="button"
          className="nav-icon"
          style={{
            background: "none",
            border: "none",
            color: "var(--danger)",
            cursor: "pointer",
            fontSize: 18,
            padding: "10px 0",
          }}
          onClick={() => void logout()}
          title="Sign out"
          aria-label="Sign out"
        >
          <span aria-hidden>⎋</span>
          <span className="nav-icon-label" style={{ color: "var(--danger)" }}>Sign out</span>
        </button>
      </nav>
      <main id="main-content" className="main-content" tabIndex={-1}>
        {/* M3-B7 (#97): degraded mode is a user-facing operating state —
            the banner names every degraded optional capability from
            /health and disappears on its own when they recover. */}
        <DegradedBanner />
        {/* #1050: non-blocking learned-landing proposal (preference-aware). */}
        <LandingSuggestionBanner />
        <div className="workspace-toolbar">
          <WorkspaceTabs />
          {/* #2553: canonical Project tabs — the primary Project navigation,
              distinct from the Workspace selector above it. */}
          <ProjectTabs />
          <WorkspaceShare />
          <WorkspaceAgentPersonaControl />
          <WorkspaceToolBindings />
          <PersonaWizard />
        </div>
        {/* #2549: the persistent Workshop Agent is a shell-level surface —
            mounted once here, so it is present on every page (Home, Chat,
            Goals, Attention, Approvals, Design Studio, DAG Builder, DAG Runs,
            Missions, Backlog, Capabilities, Quotas, Inner Temple, CLI,
            Credentials, Audit, Settings) rather than only inside Chat. */}
        <WorkspaceAgentDock />
        {children ?? <Outlet />}
      </main>
    </div>
  );
}