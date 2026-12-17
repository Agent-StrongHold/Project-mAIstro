import { type ReactNode, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import {
  BookOpen,
  CheckSquare,
  FileText,
  Folder,
  Home,
  KeyRound,
  LogOut,
  Menu,
  Palette,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Settings,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import { clearUiState } from "../lib/uiState";
import type { NavItem } from "../lib/shellNav";
import { contributions } from "../packageRegistry";
import { isProjectPath, projectPath, splitProjectPath } from "../lib/projects";
import type { HomeSpace } from "../lib/homeSpaces";
import { setActiveHomeSpaceId, setOverviewMode } from "../lib/homeSpaces";
import { useProjects } from "../context/ProjectContext";
import { useUser } from "../App";
import { useAssist, useFrame, useHomeSpaces } from "../hooks/useWorkshopLayers";
import { DegradedBanner } from "./DegradedBanner";
import { LandingSuggestionBanner } from "./LandingSuggestionBanner";
import { LastSurfaceTracker } from "./LastSurfaceTracker";
import { PersonaWizard } from "./PersonaWizard";
import { ProjectTabs } from "./ProjectTabs";
import { TemplateLibraryModal } from "./TemplateLibraryModal";
import { ThemeTemplateDrawer } from "./ThemeTemplateDrawer";
import { WorkspaceAgentDock } from "./WorkspaceAgentDock";
import { WorkspaceAgentPersonaControl } from "./WorkspaceAgentPersona";
import { WorkspaceShare } from "./WorkspaceShare";
import { WorkspaceTabs } from "./WorkspaceTabs";
import { WorkspaceToolBindings } from "./WorkspaceToolBindings";

const utilityNav: NavItem[] = [
  { to: "/credentials", icon: KeyRound, label: "Credentials" },
  { to: "/settings", icon: Settings, label: "Settings" },
];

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
    // frontend-typed-client: allow pre-existing banked raw fetch (was :60); line shifted by shell updates.
    await fetch("/v1/auth/logout", { method: "POST", credentials: "same-origin" });
  } catch {
    // best effort — even if it fails, redirecting lets the user log in fresh.
  }
  clearUiState();
  window.location.href = import.meta.env.BASE_URL || "/";
}

function SpaceIcon({ kind }: { kind: HomeSpace["kind"] }) {
  switch (kind) {
    case "home":
      return <Home size={16} strokeWidth={1.75} aria-hidden="true" />;
    case "know":
      return <BookOpen size={16} strokeWidth={1.75} aria-hidden="true" />;
    case "do":
    case "build":
      return <CheckSquare size={16} strokeWidth={1.75} aria-hidden="true" />;
    case "make":
    case "write":
      return <FileText size={16} strokeWidth={1.75} aria-hidden="true" />;
    default:
      return <Sparkles size={16} strokeWidth={1.75} aria-hidden="true" />;
  }
}

export function AppShell({ children }: { children?: ReactNode }) {
  const user = useUser();
  const location = useLocation();
  const navigate = useNavigate();
  const frameId = useFrame();
  const assist = useAssist();
  const spacesState = useHomeSpaces();
  const { root: rootProject, children: childProjects } = useProjects();

  const [customizeOpen, setCustomizeOpen] = useState(false);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  const [toolbarExpanded, setToolbarExpanded] = useState(false);

  const onHomeRoute = location.pathname === "/home" || location.pathname === "/";
  const urlProject = isProjectPath(location.pathname) ? splitProjectPath(location.pathname) : null;
  const activeProjectId = urlProject?.projectId ?? null;
  const allProjects = [rootProject, ...childProjects].filter(
    (p): p is NonNullable<typeof p> => p !== null,
  );
  const extraNav = [...utilityNav, ...packageNav];

  function openHomeSpace(spaceId: string) {
    setActiveHomeSpaceId(spaceId);
    setOverviewMode("tabs");
    if (!onHomeRoute) navigate("/home");
    setMobileSidebarOpen(false);
  }

  function openProject(workspaceId: string, projectId: string) {
    navigate(projectPath(workspaceId, projectId));
    setMobileSidebarOpen(false);
  }

  const shellTitle = "mAIstro's Workshop";

  return (
    <div
      className={`app-shell ws-shell${sidebarCollapsed ? " ws-sidebar-collapsed" : ""}`}
      data-frame={frameId}
      data-testid="workshop-app-shell"
    >
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>
      <LastSurfaceTracker />

      {/* Frame: Calm Sidebar (`06` — optional desktop left rail) */}
      {frameId === "calm-sidebar" && (
        <>
          {mobileSidebarOpen && (
            <button
              type="button"
              aria-label="Close sidebar"
              onClick={() => setMobileSidebarOpen(false)}
              style={{
                position: "fixed",
                inset: 0,
                zIndex: 90,
                border: 0,
                background: "rgba(15, 20, 30, 0.35)",
                padding: 0,
              }}
            />
          )}
          <nav
            className={`ws-calm-sidebar${mobileSidebarOpen ? " open" : ""}`}
            aria-label="Workshop sidebar navigation"
            data-testid="calm-sidebar-nav"
          >
            <div className="ws-calm-sidebar-head">
              {!sidebarCollapsed && (
                <span className="ws-chrome-brand" style={{ padding: 0 }}>
                  <span className="ws-chrome-brand-mark" aria-hidden="true">
                    W
                  </span>
                  <span>{shellTitle}</span>
                </span>
              )}
              <button
                type="button"
                className="ws-btn ws-btn-ghost"
                aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
                onClick={() => setSidebarCollapsed((v) => !v)}
              >
                {sidebarCollapsed ? (
                  <PanelLeftOpen size={16} aria-hidden="true" />
                ) : (
                  <PanelLeftClose size={16} aria-hidden="true" />
                )}
              </button>
            </div>

            {!sidebarCollapsed && (
              <div className="ws-calm-sidebar-section-title">Home Spaces</div>
            )}
            {spacesState.spaces.map((space) => {
              const isActive = onHomeRoute && spacesState.activeSpaceId === space.id;
              return (
                <button
                  key={space.id}
                  type="button"
                  className={`ws-calm-sidebar-item${isActive ? " active" : ""}`}
                  aria-current={isActive ? "page" : undefined}
                  onClick={() => openHomeSpace(space.id)}
                  title={space.name}
                >
                  <SpaceIcon kind={space.kind} />
                  {!sidebarCollapsed && <span>{space.name}</span>}
                </button>
              );
            })}
            <button
              type="button"
              className="ws-calm-sidebar-item"
              onClick={() => setLibraryOpen(true)}
              title="Add space or Template Pack"
            >
              <Plus size={16} aria-hidden="true" />
              {!sidebarCollapsed && <span>Add space / Pack</span>}
            </button>

            {allProjects.length > 0 && (
              <>
                {!sidebarCollapsed && (
                  <div className="ws-calm-sidebar-section-title">Projects</div>
                )}
                {allProjects.map((proj) => {
                  const isActive = activeProjectId === proj.project_id;
                  return (
                    <button
                      key={proj.project_id}
                      type="button"
                      className={`ws-calm-sidebar-item${isActive ? " active" : ""}`}
                      aria-current={isActive ? "page" : undefined}
                      onClick={() => openProject(proj.workspace_id, proj.project_id)}
                      title={proj.name}
                    >
                      <Folder size={16} aria-hidden="true" />
                      {!sidebarCollapsed && <span>{proj.name}</span>}
                    </button>
                  );
                })}
              </>
            )}

            <div style={{ flex: 1 }} />

            <button
              type="button"
              className="ws-calm-sidebar-item"
              onClick={() => setCustomizeOpen(true)}
              title="Customize Look, Frame, View, and Assist"
            >
              <SlidersHorizontal size={16} aria-hidden="true" />
              {!sidebarCollapsed && <span>Customize</span>}
            </button>

            {extraNav.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                className={({ isActive }) =>
                  `ws-calm-sidebar-item${isActive ? " active" : ""}`
                }
                onClick={() => setMobileSidebarOpen(false)}
                title={item.label}
              >
                <item.icon size={16} strokeWidth={1.75} aria-hidden="true" />
                {!sidebarCollapsed && <span>{item.label}</span>}
              </NavLink>
            ))}

            {user && (
              <button
                type="button"
                className="ws-calm-sidebar-item ws-util-btn-danger"
                onClick={() => void logout()}
                title={`Sign out ${user.username}`}
              >
                <LogOut size={16} aria-hidden="true" />
                {!sidebarCollapsed && <span>Sign out ({user.username})</span>}
              </button>
            )}
          </nav>
        </>
      )}

      <div className="ws-main-column">
        {/* Top Chrome Tab Strip (default `chrome-tabs` frame, plus compact header in `calm-sidebar` / `bottom-tabs`) */}
        <header className="ws-chrome-bar" data-testid="workshop-chrome-bar">
          {frameId === "calm-sidebar" && (
            <button
              type="button"
              className="ws-util-btn"
              aria-label="Open sidebar navigation"
              onClick={() => setMobileSidebarOpen(true)}
            >
              <Menu size={16} aria-hidden="true" />
            </button>
          )}

          <NavLink to="/home" className="ws-chrome-brand" title={shellTitle}>
            <span className="ws-chrome-brand-mark" aria-hidden="true">
              W
            </span>
            <span className="ws-chrome-brand-text">{shellTitle}</span>
          </NavLink>

          {frameId === "chrome-tabs" ? (
            <nav
              className="ws-chrome-tabs"
              aria-label="Workshop spaces and open projects"
              data-testid="chrome-tab-strip"
            >
              {spacesState.spaces.map((space) => {
                const isActive = onHomeRoute && spacesState.activeSpaceId === space.id;
                return (
                  <button
                    key={space.id}
                    type="button"
                    className={`ws-chrome-tab${isActive ? " active" : ""}`}
                    aria-current={isActive ? "page" : undefined}
                    data-testid={`chrome-tab-${space.id}`}
                    onClick={() => openHomeSpace(space.id)}
                  >
                    <SpaceIcon kind={space.kind} />
                    <span>{space.name}</span>
                  </button>
                );
              })}

              {childProjects.map((proj) => {
                const isActive = activeProjectId === proj.project_id;
                return (
                  <button
                    key={proj.project_id}
                    type="button"
                    className={`ws-chrome-tab ws-chrome-tab-project${isActive ? " active" : ""}`}
                    aria-current={isActive ? "page" : undefined}
                    onClick={() => openProject(proj.workspace_id, proj.project_id)}
                    title={`Project: ${proj.name}`}
                  >
                    <Folder size={14} aria-hidden="true" />
                    <span>{proj.name}</span>
                  </button>
                );
              })}

              <button
                type="button"
                className="ws-chrome-tab-add"
                aria-label="Add space or Template Pack"
                title="Add space or open Template Pack Library"
                data-testid="chrome-tab-add"
                onClick={() => setLibraryOpen(true)}
              >
                <Plus size={16} aria-hidden="true" />
              </button>
            </nav>
          ) : (
            <div
              style={{
                flex: 1,
                minWidth: 0,
                fontSize: 14,
                fontWeight: 600,
                color: "var(--fg)",
                whiteSpace: "nowrap",
                overflow: "hidden",
                textOverflow: "ellipsis",
              }}
            >
              {spacesState.spaces.find((s) => s.id === spacesState.activeSpaceId)?.name ?? "Workshop"}
            </div>
          )}

          <div className="ws-chrome-utils">
            {assist.enabled && (
              <span
                className="ws-river-date-pill ws-hide-mobile"
                data-testid="assist-active-pill"
              >
                Assist on
              </span>
            )}
            <button
              type="button"
              className="ws-util-btn"
              aria-expanded={toolbarExpanded}
              onClick={() => setToolbarExpanded((v) => !v)}
              title="Workspaces, Projects & Persona tools"
            >
              <span>Workspace</span>
            </button>
            <button
              type="button"
              className="ws-util-btn primary"
              aria-expanded={customizeOpen}
              data-testid="open-customize-btn"
              onClick={() => setCustomizeOpen(true)}
            >
              <SlidersHorizontal size={15} aria-hidden="true" />
              <span>Customize</span>
            </button>
            {frameId !== "calm-sidebar" && (
              <>
                <NavLink
                  to="/settings"
                  className="ws-util-btn ws-hide-mobile"
                  title="Settings"
                  aria-label="Settings"
                >
                  <Settings size={15} aria-hidden="true" />
                </NavLink>
                {user && (
                  <button
                    type="button"
                    className="ws-util-btn ws-util-btn-danger ws-hide-mobile"
                    onClick={() => void logout()}
                    title={`Sign out ${user.username}`}
                    aria-label="Sign out"
                  >
                    <LogOut size={15} aria-hidden="true" />
                  </button>
                )}
              </>
            )}
          </div>
        </header>

        <main id="main-content" className="main-content" tabIndex={-1}>
          <DegradedBanner />
          <LandingSuggestionBanner />

          {toolbarExpanded && (
            <div className="ws-context-strip" data-testid="workspace-context-strip">
              <div className="workspace-toolbar">
                <WorkspaceTabs />
                <ProjectTabs />
                <WorkspaceShare />
                <WorkspaceAgentPersonaControl />
                <WorkspaceToolBindings />
                <PersonaWizard />
              </div>
              <div className="ws-meta-row">
                {extraNav.map((item) => (
                  <NavLink key={item.to} to={item.to} className="ws-util-btn">
                    <item.icon size={14} aria-hidden="true" />
                    <span>{item.label}</span>
                  </NavLink>
                ))}
                {user && (
                  <button
                    type="button"
                    className="ws-util-btn ws-util-btn-danger"
                    onClick={() => void logout()}
                  >
                    Sign out ({user.username})
                  </button>
                )}
              </div>
            </div>
          )}

          {/* Persistent Workshop Agent surface mounted once in AppShell */}
          <WorkspaceAgentDock />

          {children ?? <Outlet />}
        </main>
      </div>

      {/* Frame: Bottom Tabs (`09` — thumb-reachable bottom bar) */}
      {frameId === "bottom-tabs" && (
        <nav
          className="ws-bottom-bar"
          aria-label="Bottom tab navigation"
          data-testid="bottom-tab-bar"
        >
          {spacesState.spaces.slice(0, 4).map((space) => {
            const isActive = onHomeRoute && spacesState.activeSpaceId === space.id;
            return (
              <button
                key={space.id}
                type="button"
                className={`ws-bottom-tab${isActive ? " active" : ""}`}
                aria-current={isActive ? "page" : undefined}
                data-testid={`bottom-tab-${space.id}`}
                onClick={() => openHomeSpace(space.id)}
              >
                <SpaceIcon kind={space.kind} />
                <span>{space.name}</span>
              </button>
            );
          })}
          <button
            type="button"
            className="ws-bottom-tab"
            onClick={() => setCustomizeOpen(true)}
            aria-label="Customize Workshop"
          >
            <SlidersHorizontal size={16} aria-hidden="true" />
            <span>Layers</span>
          </button>
        </nav>
      )}

      <ThemeTemplateDrawer
        open={customizeOpen}
        onClose={() => setCustomizeOpen(false)}
        onOpenLibrary={() => setLibraryOpen(true)}
      />

      <TemplateLibraryModal
        open={libraryOpen}
        onClose={() => setLibraryOpen(false)}
      />
    </div>
  );
}
