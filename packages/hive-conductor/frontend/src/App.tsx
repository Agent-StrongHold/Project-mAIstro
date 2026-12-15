import { createContext, lazy, Suspense, useContext, useEffect, useState } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { AppShell } from "./components/AppShell";
import { DefaultLandingRedirect } from "./components/DefaultLandingRedirect";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { ElevationProvider } from "./components/Elevation";
import { PermissionBoundary } from "./components/Authorization";
import { AuthorizationProvider } from "./context/AuthorizationContext";
import { ProjectProvider } from "./context/ProjectContext";
import { Onboarding } from "./components/Onboarding";
import { ToastProvider } from "./components/shared";
import { claimUiState } from "./lib/uiState";
// #1420: the startup probes' explicit instrumentation (see lib/rum.ts).
import { instrumentedGet } from "./lib/rum";
import { WorkspaceProvider } from "./context/WorkspaceContext";
import Login from "./pages/Login";
import Setup from "./pages/Setup";

// Routed pages (#1435): each is its own chunk, fetched only when its route
// is visited, instead of every page's code riding along in the one bundle
// Setup and Login (above) stay eager -- one of them is needed for the very
// first paint of every session, so splitting them would only add a round
// trip with nothing to show meanwhile.
const Activity = lazy(() => import("./pages/Activity"));
const Approvals = lazy(() => import("./pages/Approvals"));
const Attention = lazy(() => import("./pages/Attention"));
const AuditLog = lazy(() => import("./pages/AuditLog"));
const Backlog = lazy(() => import("./pages/Backlog"));
const Capabilities = lazy(() => import("./pages/Capabilities"));
const Chat = lazy(() => import("./pages/Chat"));
const CLI = lazy(() => import("./pages/CLI"));
const Containers = lazy(() => import("./pages/Containers"));
const DagBuilder = lazy(() => import("./pages/DagBuilder"));
const DagRuns = lazy(() => import("./pages/DagRuns"));
const DesignStudio = lazy(() => import("./pages/DesignStudio"));
const DeckBuilder = lazy(() => import("./pages/DeckBuilder"));
const Docs = lazy(() => import("./pages/Docs"));
const Goals = lazy(() => import("./pages/Goals"));
const Do = lazy(() => import("./pages/Do"));
const Home = lazy(() => import("./pages/Home"));
const RSI = lazy(() => import("./pages/RSI"));
const Memory = lazy(() => import("./pages/Memory"));
const Missions = lazy(() => import("./pages/Missions"));
const Quotas = lazy(() => import("./pages/Quotas"));
const Schedules = lazy(() => import("./pages/Schedules"));
const Settings = lazy(() => import("./pages/Settings"));
const Profile = lazy(() => import("./pages/Profile"));
const Credentials = lazy(() => import("./pages/Credentials"));
const WorkItems = lazy(() => import("./pages/WorkItems"));
const KnowledgeBase = lazy(() => import("./pages/KnowledgeBase"));
// D2: knowledge folders (saved sources with provenance).
const Know = lazy(() => import("./pages/Know"));
// #2553: the canonical Project host — deep links /w/:workspaceId/p/:projectId
// resolve against the canonical Project store or refuse.
const ProjectHost = lazy(() => import("./pages/ProjectHost"));

type UserInfo = {
  id: string;
  username: string;
  role: "admin" | "user";
  permissions: string[];
  did: string | null;
  elevated: boolean;
  elevated_until: number | null;
};

const UserCtx = createContext<UserInfo | null>(null);
export const useUser = () => useContext(UserCtx);

/** Application chrome, painted before the setup/whoami round trip resolves
 * (#1408): the same sidebar-plus-content grid the real shell uses, standing
 * in for what is about to render rather than a sentence on a blank screen.
 * Nothing here is interactive -- it carries no nav labels or real counts,
 * so it never claims to be data the fetch hasn't answered yet. */
function AppShellSkeleton() {
  return (
    <div className="app-shell" aria-busy="true" aria-label="Loading Maistro Conductor">
      <div className="icon-sidebar">
        {Array.from({ length: 6 }, (_, i) => (
          <div key={i} className="skeleton-nav-icon" />
        ))}
      </div>
      <main className="main-content">
        <div className="skeleton-block" style={{ width: "40%", height: 22, marginBottom: 18 }} />
        <div className="skeleton-block" style={{ width: "100%", height: 120, marginBottom: 12 }} />
        <div className="skeleton-block" style={{ width: "70%", height: 16 }} />
      </main>
    </div>
  );
}

function whoamiToUser(whoData: { authenticated?: boolean; user?: UserInfo }): UserInfo | null {
  if (whoData.authenticated && whoData.user) {
    const next = whoData.user;
    // Before anything under the guard mounts and reads localStorage: a
    // different account's remembered tab, scheme or tour state is cleared
    // here, not inherited (#1418, #1433).
    claimUiState(next.id);
    return next;
  }
  return null;
}

function AuthGuard({ children }: { children: React.ReactNode }) {
  const [ready, setReady] = useState(false);
  const [setupDone, setSetupDone] = useState(false);
  const [user, setUser] = useState<UserInfo | null>(null);

  async function loadSession(): Promise<UserInfo | null> {
    const whoRes = await instrumentedGet("/v1/auth/whoami");
    return whoamiToUser(await whoRes.json());
  }

  useEffect(() => {
    (async () => {
      try {
        // Fired together, not one after another (#1408): whoami's answer
        // does not depend on setup being finished -- it reports
        // unauthenticated either way, since no session cookie exists before
        // setup runs -- so paying for the two round trips in series bought
        // nothing but the wait. But only setup's own response gates the
        // Setup wizard: on a fresh, unconfigured instance a slow or
        // never-settling whoami must not hold up detecting that setup isn't
        // done, so whoami is only awaited once setup is confirmed complete.
        const setupPromise = instrumentedGet("/v1/setup/status");
        const whoPromise = instrumentedGet("/v1/auth/whoami");
        const setupData = await (await setupPromise).json();
        if (!setupData.setup_complete) {
          setSetupDone(false);
          setReady(true);
          return;
        }
        const whoData = await (await whoPromise).json();
        setSetupDone(true);
        setUser(whoamiToUser(whoData));
      } catch {
        setSetupDone(false);
      }
      setReady(true);
    })();
  }, []);

  async function handleAuthenticated() {
    const next = await loadSession();
    if (next) {
      setUser(next);
    }
  }

  if (!ready) {
    return <AppShellSkeleton />;
  }

  if (!setupDone) {
    return <Setup />;
  }

  if (!user) {
    return <Login onAuthenticated={handleAuthenticated} />;
  }

  return (
    <UserCtx.Provider value={user}>
      <AuthorizationProvider>
        <WorkspaceProvider>
          {/* #2553: canonical Project tabs. The tree belongs to the active
              Workspace, so it mounts inside the Workspace context and is
              never a second Workspace selector. */}
          <ProjectProvider>
            <OnboardingGate />
            {children}
          </ProjectProvider>
        </WorkspaceProvider>
      </AuthorizationProvider>
    </UserCtx.Provider>
  );
}

// Rendered only once authenticated: on a fresh install the Setup wizard and
// Login screen must never be covered by the onboarding modal.
function OnboardingGate() {
  const [showOnboarding, setShowOnboarding] = useState(() => !localStorage.getItem("hive_onboarded"));
  if (!showOnboarding) {
    return null;
  }
  return <Onboarding onComplete={() => setShowOnboarding(false)} />;
}

function AppRoutes() {
  return (
    <Routes>
      <Route path="/setup" element={<Setup />} />
      <Route
        path="/*"
        element={
          <AuthGuard>
            <Suspense fallback={<AppShellSkeleton />}>
              <Routes>
                <Route path="/" element={<AppShell />}>
                  {/* #1048 / #1050: default landing is Workspace Home unless
                      the user set preferences.workspace_default_landing on
                      the canonical profile. #2274: legacy Dashboard page is
                      deleted — /dashboard redirects to Home. */}
                  <Route index element={<DefaultLandingRedirect />} />
                  <Route path="home" element={<Home />} />
                  <Route path="dashboard" element={<Navigate to="/home" replace />} />
                  <Route path="chat" element={<Chat />} />
                  {/* #1049: Attention is the Workspace orchestration inbox
                      (read-only projection). Home links default here. */}
                  <Route path="attention" element={<Attention />} />
                  {/* Undo v0: activity log ("what happened, and who decided"). */}
                  <Route path="activity" element={<Activity />} />
                  <Route path="missions" element={<Missions />} />
                  <Route path="backlog" element={<Backlog />} />
                  {/* #2278 / Parity P-1: approvals projection over the same
                      /v1/capabilities/approvals and /v1/hitl/* doors as CLI. */}
                  <Route path="approvals" element={<Approvals />} />
                  <Route path="dags" element={<DagBuilder />} />
                  <Route path="dag-runs" element={<DagRuns />} />
                  <Route path="goals" element={<Goals />} />
                  {/* Concept step 7: read-only Goals | To-do | Decide over the
                      same canonical reads as those three pages. */}
                  <Route path="do" element={<Do />} />
                  <Route path="schedules" element={<Schedules />} />
                  {/* #2273: Capabilities is the only product surface for slots /
                      providers. Legacy /agents /mcp /skills /topology deep
                      links redirect here — they must not revive the deleted
                      page modules. */}
                  <Route path="capabilities" element={<Capabilities />} />
                  <Route path="agents" element={<Navigate to="/capabilities" replace />} />
                  <Route path="skills" element={<Navigate to="/capabilities" replace />} />
                  <Route path="mcp" element={<Navigate to="/capabilities" replace />} />
                  <Route path="topology" element={<Navigate to="/capabilities" replace />} />
                  <Route path="work-items" element={<WorkItems />} />
                  <Route path="know" element={<Know />} />
                  <Route path="knowledge" element={<KnowledgeBase />} />
                  {/* #311 M0 containment lifted: the M2 Deck sanitizer
                      (lib/deckSanitizer.ts, #752/#873) now sanitizes every
                      render sink, so the keyboard-complete Deck editor (#769)
                      is reachable at /decks and from Design Studio. */}
                  <Route path="decks" element={<DeckBuilder />} />
                  {/* #1049 MERGE: MessageBoard + OptimizationInbox fold into
                      Attention. Old URLs redirect so bookmarks do not revive
                      the deleted modules. */}
                  <Route path="optimizer" element={<Navigate to="/attention" replace />} />
                  <Route path="optimization-inbox" element={<Navigate to="/attention" replace />} />
                  <Route path="messages" element={<Navigate to="/attention" replace />} />
                  <Route path="quotas" element={<Quotas />} />
                  <Route path="audit" element={<AuditLog />} />
                  <Route path="cli" element={<CLI />} />
                  {/* #95: Design Studio is the product, so its deep link is the
                      product's name. Capability APIs keep their /v1/canvas and
                      /v1/design namespaces; the UI route namespace is product
                      identity and does not borrow the Canvas tool's name. The
                      implementation-era /cli/canvas path survives only as a
                      compatibility redirect, asserted by
                      design-studio-truthfulness.spec.ts. */}
                  <Route path="design-studio" element={<DesignStudio />} />
                  <Route path="cli/canvas" element={<Navigate to="/design-studio" replace />} />
                  <Route path="containers" element={<Containers />} />
                  <Route path="docs" element={<Docs />} />
                  {/* #2275 / conductor-411: Evolution is HIDE for v1.0 — no
                      shipped route, no stub claiming availability. The page
                      module stays in-tree for v1.2 restore (#51). Direct
                      /evolution hits fall through the shell outlet empty
                      rather than advertise a product surface. */}
                  {/* #373: the RSI page's controls fail 403 without the
                      rsi.execute scope; the boundary renders the safe
                      explanation + elevation entry instead of the page. */}
                  <Route path="rsi" element={<PermissionBoundary permission="rsi.execute"><RSI /></PermissionBoundary>} />
                  <Route path="memory" element={<Memory />} />
                  <Route path="settings" element={<Settings />} />
                  <Route path="profile" element={<Profile />} />
                  <Route path="credentials" element={<Credentials />} />
                  {/* #2553: canonical Project deep link. The host resolves
                      the (workspace, project) pair against the canonical
                      store before rendering, and refuses honestly when the
                      pair is unknown, foreign, or revoked. */}
                  <Route path="w/:workspaceId/p/:projectId" element={<ProjectHost />} />
                </Route>
              </Routes>
            </Suspense>
          </AuthGuard>
        }
      />
    </Routes>
  );
}

export default function App() {
  return (
    <ErrorBoundary>
      <ToastProvider>
        <ElevationProvider>
          <AppRoutes />
        </ElevationProvider>
      </ToastProvider>
    </ErrorBoundary>
  );
}