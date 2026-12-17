import { type ReactNode, useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useNavigate } from "react-router-dom";
import {
  Blocks,
  ChevronDown,
  Home,
  KeyRound,
  LogOut,
  Palette,
  Play,
  Settings,
  User,
} from "lucide-react";
import { apiPost } from "../lib/api";
import { ADDON_LIBRARY_EVENT } from "../lib/addonLibrary";
import { clearUiState } from "../lib/uiState";
import type { NavItem } from "../lib/shellNav";
import { contributions } from "../packageRegistry";
import { useUser } from "../App";
import { AddonLibraryModal } from "./AddonLibraryModal";
import { AppearanceToggle } from "./AppearanceToggle";
import { ThemeTemplateDrawer } from "./ThemeTemplateDrawer";
import { DegradedBanner } from "./DegradedBanner";
import { LandingSuggestionBanner } from "./LandingSuggestionBanner";
import { LastSurfaceTracker } from "./LastSurfaceTracker";
import { PersonaWizard } from "./PersonaWizard";
import { ProjectTabs } from "./ProjectTabs";
import { WorkspaceAgentDock } from "./WorkspaceAgentDock";
import { WorkspaceAgentPersonaControl } from "./WorkspaceAgentPersona";
import { WorkspaceShare } from "./WorkspaceShare";
import { WorkspaceTabs } from "./WorkspaceTabs";
import { WorkspaceToolBindings } from "./WorkspaceToolBindings";

// #2862: nav entries for package-contributed surfaces come from the
// contribution manifest via src/packageRegistry.ts — never hardcoded in the
// shell. Canvas contributes no permanent tab (ADR-120326-b51e decision 1).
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

async function logout() {
  try {
    await apiPost("/v1/auth/logout");
  } catch {
    // best effort — even if it fails, redirecting lets the user log in fresh.
  }
  clearUiState();
  window.location.href = import.meta.env.BASE_URL || "/";
}

export function AppShell({ children }: { children?: ReactNode }) {
  const user = useUser();
  const navigate = useNavigate();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isMobile, setIsMobile] = useState(false);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [customizeOpen, setCustomizeOpen] = useState(false);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const drawerRef = useRef<HTMLElement>(null);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const userMenuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const media = window.matchMedia("(max-width: 900px)");
    const update = () => setIsMobile(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  useEffect(() => {
    const onOpenLibrary = () => setLibraryOpen(true);
    window.addEventListener(ADDON_LIBRARY_EVENT, onOpenLibrary);
    return () => window.removeEventListener(ADDON_LIBRARY_EVENT, onOpenLibrary);
  }, []);

  useEffect(() => {
    if (!userMenuOpen) return;
    const onDocClick = (event: MouseEvent) => {
      if (userMenuRef.current && !userMenuRef.current.contains(event.target as Node)) {
        setUserMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setUserMenuOpen(false);
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [userMenuOpen]);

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

  const shellTitle = "mAIstro's Workshop";
  const isAdmin = user?.role === "admin";
  const mobileNav: NavItem[] = [
    { to: "/home", icon: Home, label: "Home" },
    { to: "/dag-runs", icon: Play, label: "Runs" },
    { to: "/credentials", icon: KeyRound, label: "Credentials" },
    { to: "/settings", icon: Settings, label: "Settings" },
    ...packageNav,
  ];

  const workspaceMenuExtras = (
    <div className="chrome-ws-extras" aria-label="Workspace options">
      <div className="chrome-ws-extras-label">Workspace options</div>
      <div className="chrome-ws-extras-row">
        <WorkspaceShare />
        <WorkspaceAgentPersonaControl />
        <WorkspaceToolBindings />
        <PersonaWizard />
      </div>
    </div>
  );

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">Skip to main content</a>
      <LastSurfaceTracker />

      {/* Mobile slide-over drawer (narrow viewports only; desktop has zero left sidebar). */}
      <div
        className={`drawer-overlay${drawerOpen ? " open" : ""}`}
        onClick={() => setDrawerOpen(false)}
        aria-hidden="true"
      />
      <nav
        ref={drawerRef}
        id="mobile-navigation"
        className={`drawer${drawerOpen ? " open" : ""}`}
        aria-label="Mobile navigation"
        aria-hidden={isMobile && !drawerOpen}
        inert={isMobile && !drawerOpen ? true : undefined}
      >
        <div className="drawer-header">
          <span className="chrome-drawer-title">{shellTitle}</span>
          <AppearanceToggle />
          <button
            type="button"
            className="drawer-close"
            onClick={() => setDrawerOpen(false)}
            aria-label="Close menu"
          >
            &#x2715;
          </button>
        </div>
        {user && (
          <div className="drawer-user">
            <span
              className="hex-badge"
              style={{
                background: isAdmin ? "var(--danger)" : "var(--accent)",
                color: "var(--accent-on)",
              }}
            >
              {user.role}
            </span>
            <NavLink
              to="/profile"
              onClick={() => setDrawerOpen(false)}
              style={{ fontFamily: "var(--mono)", fontSize: 12, color: "inherit", textDecoration: "none" }}
            >
              {user.username}
            </NavLink>
          </div>
        )}
        <div className="drawer-nav">
          {mobileNav.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              className={({ isActive }) => `drawer-link${isActive ? " active" : ""}`}
              onClick={() => setDrawerOpen(false)}
            >
              <span className="drawer-link-icon"><item.icon size={16} strokeWidth={1.5} /></span>
              <span>{item.label}</span>
            </NavLink>
          ))}
          <button
            type="button"
            className="drawer-link"
            onClick={() => {
              setDrawerOpen(false);
              setLibraryOpen(true);
            }}
          >
            <span className="drawer-link-icon"><Blocks size={16} strokeWidth={1.5} /></span>
            <span>Template Packs &amp; Connectors</span>
          </button>
        </div>
        <div style={{ flex: 1 }} />
        <button
          type="button"
          className="drawer-link"
          style={{ borderTop: "1px solid var(--rule)", marginTop: 8 }}
          onClick={() => void logout()}
        >
          <span className="drawer-link-icon"><LogOut size={16} strokeWidth={1.5} /></span>
          <span>Sign out {user?.username}</span>
        </button>
      </nav>

      {/* Chrome-style single top tab strip — zero global left sidebar. */}
      <header className="chrome-tab-bar" data-testid="chrome-tab-bar">
        <div className="chrome-bar-left">
          <button
            ref={menuButtonRef}
            type="button"
            className="chrome-mobile-menu-btn hamburger"
            onClick={() => setDrawerOpen(true)}
            aria-label="Open menu"
            aria-expanded={drawerOpen}
            aria-controls="mobile-navigation"
          >
            <span /><span /><span />
          </button>
          <Link to="/home" className="chrome-brand" title={shellTitle} aria-label={shellTitle}>
            M
          </Link>
          <WorkspaceTabs menuExtras={workspaceMenuExtras} />
        </div>

        <nav className="chrome-tab-strip" aria-label="Surface tabs">
          <NavLink
            to="/home"
            end
            className={({ isActive }) => `chrome-tab chrome-tab-home${isActive ? " active" : ""}`}
            data-testid="chrome-tab-home"
          >
            <Home size={14} strokeWidth={1.7} aria-hidden="true" />
            <span>Home</span>
          </NavLink>
          <ProjectTabs />
          {packageNav.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              className={({ isActive }) => `chrome-tab${isActive ? " active" : ""}`}
            >
              <item.icon size={14} strokeWidth={1.7} aria-hidden="true" />
              <span>{item.label}</span>
            </NavLink>
          ))}
        </nav>

        <div className="chrome-utilities">
          <button
            type="button"
            className="chrome-util-btn chrome-util-drawer-dup"
            data-testid="open-addon-library"
            onClick={() => setLibraryOpen(true)}
            title="Browse opt-in Template Packs & Connectors"
          >
            <Blocks size={14} strokeWidth={1.7} aria-hidden="true" />
            <span className="chrome-util-label">Library</span>
          </button>

          {isAdmin && (
            <NavLink
              to="/credentials"
              className={({ isActive }) => `chrome-util-btn chrome-util-drawer-dup${isActive ? " active" : ""}`}
              title="Credentials & LLM Providers"
            >
              <KeyRound size={14} strokeWidth={1.7} aria-hidden="true" />
              <span className="chrome-util-label">Credentials</span>
            </NavLink>
          )}

          <NavLink
            to="/settings"
            className={({ isActive }) => `chrome-util-btn chrome-util-drawer-dup${isActive ? " active" : ""}`}
            title="Settings"
          >
            <Settings size={14} strokeWidth={1.7} aria-hidden="true" />
            <span className="chrome-util-label">Settings</span>
          </NavLink>

          <button
            type="button"
            className="chrome-util-btn"
            data-testid="open-customize"
            onClick={() => setCustomizeOpen(true)}
            title="Customize colours and reading comfort"
            aria-haspopup="dialog"
          >
            <Palette size={14} strokeWidth={1.7} aria-hidden="true" />
            <span className="chrome-util-label">Customize</span>
          </button>

          <AppearanceToggle />

          {user && (
            <div className="chrome-user-wrap" ref={userMenuRef}>
              <button
                type="button"
                className="chrome-user-pill"
                aria-haspopup="menu"
                aria-expanded={userMenuOpen}
                aria-label={`Account menu for ${user.username}`}
                data-testid="chrome-user-menu-btn"
                onClick={() => setUserMenuOpen((open) => !open)}
              >
                <span className="chrome-user-avatar" aria-hidden="true">
                  {user.username.slice(0, 1).toUpperCase()}
                </span>
                <span className="chrome-user-name">{user.username}</span>
                <ChevronDown size={13} strokeWidth={1.8} aria-hidden="true" />
              </button>
              {userMenuOpen && (
                <div className="chrome-user-popover" role="menu" aria-label="Account menu">
                  <div className="chrome-user-popover-header">
                    <span className="chrome-user-popover-name">{user.username}</span>
                    <span
                      className={`chrome-role-pill${isAdmin ? " chrome-role-admin" : ""}`}
                    >
                      {user.role}
                    </span>
                  </div>
                  <button
                    type="button"
                    role="menuitem"
                    className="chrome-menu-item"
                    onClick={() => {
                      setUserMenuOpen(false);
                      navigate("/profile");
                    }}
                  >
                    <User size={14} strokeWidth={1.6} aria-hidden="true" />
                    <span>Profile</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="chrome-menu-item"
                    onClick={() => {
                      setUserMenuOpen(false);
                      navigate("/dag-runs");
                    }}
                  >
                    <Play size={14} strokeWidth={1.6} aria-hidden="true" />
                    <span>Runs</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="chrome-menu-item"
                    onClick={() => {
                      setUserMenuOpen(false);
                      navigate("/credentials");
                    }}
                  >
                    <KeyRound size={14} strokeWidth={1.6} aria-hidden="true" />
                    <span>Credentials &amp; Providers</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="chrome-menu-item"
                    onClick={() => {
                      setUserMenuOpen(false);
                      navigate("/settings");
                    }}
                  >
                    <Settings size={14} strokeWidth={1.6} aria-hidden="true" />
                    <span>Settings</span>
                  </button>
                  <div className="chrome-menu-sep" role="separator" />
                  <button
                    type="button"
                    role="menuitem"
                    className="chrome-menu-item chrome-menu-item-danger"
                    onClick={() => {
                      setUserMenuOpen(false);
                      void logout();
                    }}
                  >
                    <LogOut size={14} strokeWidth={1.6} aria-hidden="true" />
                    <span>Sign out</span>
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      </header>

      <main id="main-content" className="main-content" tabIndex={-1}>
        <DegradedBanner />
        <LandingSuggestionBanner />
        {/* #2549: the persistent Workshop Agent is a shell-level surface —
            mounted once here, so it is present on every page rather than only
            inside Chat. */}
        <WorkspaceAgentDock />
        {children ?? <Outlet />}
      </main>

      <AddonLibraryModal open={libraryOpen} onClose={() => setLibraryOpen(false)} />
      {/* This shell is the tabbed one and Home does not render view spaces, so
          the panel offers the two layers that work here: Look and Assist. */}
      <ThemeTemplateDrawer
        open={customizeOpen}
        onClose={() => setCustomizeOpen(false)}
        onOpenLibrary={() => setLibraryOpen(true)}
        layers={{ frame: false, view: false }}
      />
    </div>
  );
}
