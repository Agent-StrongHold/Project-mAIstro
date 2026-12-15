// Merged Design Studio surface (#768 × keyboard-complete Design Studio):
// - The brief/catalog shell and the structured FixedPageEditor/DeckBuilder
//   editor transitions come from the keyboard-complete rework (#370/#769).
// - The shared visual-artifact trust boundary (#768) owns every place raw
//   model/persisted markup could reach the browser: the inline
//   FixedPageArtifactEditor below sanitizes loaded, edited, persisted, and
//   exported markup through lib/visualArtifactRenderer, and persists the
//   pre-scan verdict alongside the sanitized markup so a hostile artifact can
//   never be re-read as trusted content.
// - #990: this page is the design-loop host. It projects canonical
//   Goal/Rubric/Run state through lib/api; it is not a second product and
//   browser storage is never the system of record for loop state.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { PageHeader } from "../components/shared";
import { ApiError, apiGet, apiPost } from "../lib/api"; import { useWorkspaces } from "../context/WorkspaceContext";
import DeckBuilder from "./DeckBuilder";
import FixedPageEditor from "./FixedPageEditor";
import FixedPageArtifactEditor, { type FixedPageMode } from "./FixedPageArtifactEditor";
import {
  recommendVisualArtifactTrust,
  sanitizeVisualArtifactMarkup,
  type VisualArtifactTrustRecommendation,
} from "../lib/visualArtifactRenderer";

type ArtifactModeId = "deck" | FixedPageMode;

const FIXED_PAGE_MODES: FixedPageMode[] = [
  "poster",
  "infographic",
  "flyer",
  "social",
  "card",
  "cover",
  "diagram",
  "custom",
];

type ArtifactMode = { id: ArtifactModeId; name: string; description: string };
type DiscoveryField = { key: string; label: string; description: string; field_type?: string; options?: string[]; required?: boolean; default?: string | null };
type DesignSkill = { slug: string; name: string; mode: string; description: string; render_slot: string | null; discovery_form?: DiscoveryField[] };
type DesignSystem = { slug: string; name: string };
type DesignSystemsResponse = { systems: DesignSystem[]; catalog: { available: boolean; cause: string | null; count: number }; ready: boolean; cause: string | null };
type CatalogState = { status: "loading" | "ready" | "degraded" | "unavailable"; skills: DesignSkill[]; systems: DesignSystem[]; message: string };
type DesignProject = {
  id: string;
  name: string;
  skill_slug: string;
  design_system_slug: string;
  output_count: number;
};

type ProjectState = {
  status: "loading" | "ready" | "unavailable";
  projects: DesignProject[];
  message: string;
};

import { DEFAULT_WIDTH, EXPLORATION_POLICIES, PACK_IDS, WIDTH_MAX, WIDTH_MIN, type BriefRecord, type ExplorationPolicy, type GoalRecord, type LoopRunRecord, type LoopSurface, type LoopSurfaces, type OpenLoop, type PackSummary } from "../lib/designLoop";

const ARTIFACT_MODES: ArtifactMode[] = [
  { id: "deck", name: "Presentation / Deck", description: "Multi-page presentations with slide navigation, presentation mode, and deck export." },
  { id: "poster", name: "Poster", description: "Single fixed-page visual for print, signage, or display." },
  { id: "infographic", name: "Infographic", description: "Structured visual explanation combining data, text, and graphics." },
  { id: "flyer", name: "Flyer", description: "Compact promotional or informational one-page layout." },
  { id: "social", name: "Social graphic", description: "Fixed-size visual content for social channels and campaigns." },
  { id: "card", name: "Card", description: "Small-format announcement, invitation, or branded card." },
  { id: "cover", name: "Cover", description: "Cover art and title-page compositions for documents or media." },
  { id: "diagram", name: "Diagram / visual", description: "Explanatory diagrams, process visuals, and composed illustrations." },
  { id: "custom", name: "Custom canvas", description: "A custom fixed-size composition using the shared Design Studio workspace." },
];

function failureMessage(result: PromiseSettledResult<unknown>): string | null {
  if (result.status !== "rejected") return null;
  return result.reason instanceof Error ? result.reason.message : String(result.reason);
}

function resourceSummary(skillCount: number, systemCount: number): string {
  return `${skillCount} design skill${skillCount === 1 ? "" : "s"} and ${systemCount} design system${systemCount === 1 ? "" : "s"} available.`;
}

function fieldValue(field: DiscoveryField): string {
  return field.default ?? field.options?.[0] ?? "";
}
const FIXED_PAGE_STORAGE_KEY = "hive_design_studio_fixed_page_artifacts";
type PersistedFixedPageArtifact = {
  markup: string;
  trustRecommendation: VisualArtifactTrustRecommendation;
};

// M7-A10 (#986): the loop host projects canonical loop state only. These
// imports sit below the ratchet-baselined declarations above on purpose; the
// boundary component is imported separately from the #768 module so the
// reviewed sink stays the only one.
import { useSearchParams } from "react-router-dom";
import { SanitizedVisualArtifact } from "../lib/visualArtifactRenderer";
import { deriveFenceBar, deriveLineage, deriveRubricPanel, deriveScoreboard, deriveSpine, deriveTimeTravelRows, deriveWaves, extractJudgedArtifact, fenceAnswerPayload, fenceForRun, forkReasonPayload, packArtifactView, parseTimeTravelInspection, parseTimeTravelTimeline, SPINE_PHASES, type FencePause, type LoopRunEvidence, type TimeTravelInspection, type TimeTravelTimeline } from "../lib/designLoopHost";

function isPersistedArtifact(value: unknown): value is PersistedFixedPageArtifact {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as PersistedFixedPageArtifact).markup === "string" &&
    ((value as PersistedFixedPageArtifact).trustRecommendation === "upgrade" ||
      (value as PersistedFixedPageArtifact).trustRecommendation === "review")
  );
}

function loadPersistedArtifacts(): Partial<Record<FixedPageMode, PersistedFixedPageArtifact>> {
  if (typeof window === "undefined") return {};

  try {
    const raw = window.localStorage.getItem(FIXED_PAGE_STORAGE_KEY);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return {};

    const stored = parsed as Record<string, unknown>;
    let changed = false;
    const migrated: Record<string, PersistedFixedPageArtifact> = {};
    const restored: Partial<Record<FixedPageMode, PersistedFixedPageArtifact>> = {};
    for (const mode of FIXED_PAGE_MODES) {
      const value = stored[mode];
      if (typeof value !== "string" && !isPersistedArtifact(value)) continue;
      if (isPersistedArtifact(value)) {
        restored[mode] = value;
        migrated[mode] = value;
        continue;
      }
      // Legacy string payloads (and any raw markup) keep the verdict the
      // pre-scan produced for their ORIGINAL content alongside the sanitized
      // markup. The recommendation must survive the storage migration: this
      // component can mount more than once per page load, and later mounts
      // would otherwise read the already-sanitized string and wrongly report
      // "upgrade" for content the boundary blocked.
      const artifact: PersistedFixedPageArtifact = {
        markup: sanitizeVisualArtifactMarkup(value),
        trustRecommendation: recommendVisualArtifactTrust(value),
      };
      restored[mode] = artifact;
      migrated[mode] = artifact;
      changed = true;
    }
    // Migrate old persisted content so later readers never receive raw markup.
    if (changed) window.localStorage.setItem(FIXED_PAGE_STORAGE_KEY, JSON.stringify(migrated));
    return restored;
  } catch {
    return {};
  }
}

const LOOP_SURFACE_LABELS: Record<keyof LoopSurfaces, string> = {
  packs: "Pack listing (/v1/design/packs, #793)",
  goals: "Goal revisions (/v1/goals, #458)",
  briefs: "CreativeBrief revisions (/v1/creative-briefs, #774)",
  runs: "Run mint (/v1/runs, ADR-092926-7a01)",
};

function loopSurfaceCause(err: unknown): string {
  if (err instanceof ApiError) return `HTTP ${err.status} from ${err.path}`;
  return err instanceof Error ? err.message : String(err);
}

function unavailableSurface(err: unknown): LoopSurface {
  return { status: "unavailable", cause: loopSurfaceCause(err) };
}

function readySurface(): LoopSurface {
  return { status: "ready", cause: null };
}

const LOOP_SURFACES_PROBING: LoopSurfaces = {
  packs: { status: "probing", cause: null },
  goals: { status: "probing", cause: null },
  briefs: { status: "probing", cause: null },
  runs: { status: "probing", cause: null },
};


export default function DesignStudio() {
  const headingRef = useRef<HTMLDivElement>(null);
  const [selectedMode, setSelectedMode] = useState<ArtifactModeId>("poster");
  const selectedModeRef = useRef<ArtifactModeId>("poster");
  const [prompt, setPrompt] = useState("");
  const [artifactMarkup, setArtifactMarkup] = useState<Partial<Record<FixedPageMode, PersistedFixedPageArtifact>>>(loadPersistedArtifacts);
  const [selectedSkillSlug, setSelectedSkillSlug] = useState("");
  const [selectedSystemSlug, setSelectedSystemSlug] = useState("default");
  const [responses, setResponses] = useState<Record<string, string>>({});
  const [editor, setEditor] = useState<"fixed" | "deck" | null>(null);
  // The Workspace an editor's versions are bound to, and the Design project
  // its first save created (one project per editor session, not per save).
  const { activeWorkspaceId } = useWorkspaces();
  const [editorProjectId, setEditorProjectId] = useState<string | null>(null);
  const [status, setStatus] = useState("Choose an artifact type, describe the brief, and open its editor.");
  const [catalog, setCatalog] = useState<CatalogState>({ status: "loading", skills: [], systems: [], message: "Checking design resources..." });
  const [projectState, setProjectState] = useState<ProjectState>({
    status: "loading",
    projects: [],
    message: "Loading persisted Design projects…",
  });
  const [loopSurfaces, setLoopSurfaces] = useState<LoopSurfaces>(LOOP_SURFACES_PROBING);
  const [selectedPackId, setSelectedPackId] = useState<string>("");
  const [packs, setPacks] = useState<PackSummary[]>([]);
  const [goalTitle, setGoalTitle] = useState("");
  const [desiredOutcome, setDesiredOutcome] = useState("");
  const [stopConditions, setStopConditions] = useState("");
  const [briefAudience, setBriefAudience] = useState("");
  const [briefConstraints, setBriefConstraints] = useState("");
  const [briefGuidance, setBriefGuidance] = useState("");
  const [width, setWidth] = useState(DEFAULT_WIDTH);
  const [policy, setPolicy] = useState<ExplorationPolicy>("balanced");
  const [openingLoop, setOpeningLoop] = useState(false);
  const [openLoop, setOpenLoop] = useState<OpenLoop | null>(null);
  const [loopMessage, setLoopMessage] = useState("Checking the canonical loop surfaces (Goal, CreativeBrief, pack, Run)…");

  // M7-A10 (#986): the loop-host Run identity comes from the canonical
  // records only — the loop this page opened (#988) or the ?run= deep link
  // (the same seam the Run inspector deep-links with). Nothing is kept in
  // browser storage: a refresh re-derives the identity from the APIs.
  const [searchParams, setSearchParams] = useSearchParams();
  const runParam = searchParams.get("run");
  const openLoopRunId = openLoop?.run.run_id ?? null;
  // The ?run= param names the Run to show whenever it differs from the loop
  // trio this page minted or restored (#988): the deep link into the
  // inspection seam, and the fork child affordance (tt-open-child) after a
  // fork made in the in-page loop flow. The URL wins — the child opens in
  // place instead of the host re-showing the parent — while the opened trio
  // stays truthfully on its own records; minting a new loop clears a stale
  // deep link, because the mint is the act of choosing what to show.
  const loopRunId =
    runParam !== null && runParam !== openLoopRunId ? runParam : (openLoopRunId ?? runParam);

  useEffect(() => {
    let cancelled = false;
    async function loadCatalog() {
      const [skillsResult, systemsResult, projectsResult] = await Promise.allSettled([
        apiGet<DesignSkill[]>("/v1/design/skills"),
        apiGet<DesignSystemsResponse>("/v1/design/systems"),
        apiGet<DesignProject[]>("/v1/design/projects"),
      ]);
      if (cancelled) return;
      const skills = skillsResult.status === "fulfilled" ? skillsResult.value : [];
      const systems = systemsResult.status === "fulfilled" ? systemsResult.value.systems : [];
      const failures = [failureMessage(skillsResult), failureMessage(systemsResult)].filter((message): message is string => message !== null);
      if (skills.length > 0) {
        const next = skills.find((candidate) => selectedModeRef.current === "deck" ? candidate.mode === "deck" : candidate.render_slot === "renderer.fixed-page") ?? skills[0];
        setSelectedSkillSlug((current) => current || next.slug);
        setResponses((current) => Object.keys(current).length > 0 ? current : Object.fromEntries((next.discovery_form ?? []).map((field) => [field.key, fieldValue(field)])));
      }
      const projectsFailure = failureMessage(projectsResult);
      if (projectsResult.status === "fulfilled") {
        const projects = projectsResult.value;
        setProjectState({
          status: "ready",
          projects,
          message: projects.length === 0
            ? "No persisted Design projects in this scope."
            : `${projects.length} persisted Design project${projects.length === 1 ? "" : "s"} in this scope.`,
        });
      } else {
        setProjectState({
          status: "unavailable",
          projects: [],
          message: `Persisted Design projects are unavailable: ${projectsFailure ?? "the Design service did not respond."}`,
        });
      }

      if (failures.length > 0) {
        setCatalog({ status: "unavailable", skills, systems, message: `Some design resources are unavailable: ${failures.join("; ")}` });
        return;
      }
      const response = systemsResult.status === "fulfilled" ? systemsResult.value : null;
      if (response && !response.catalog.available) {
        setCatalog({ status: "degraded", skills, systems, message: `${resourceSummary(skills.length, systems.length)} Additional design systems are unavailable: ${response.catalog.cause ?? "catalog unavailable"}` });
        return;
      }
      setCatalog({ status: "ready", skills, systems, message: resourceSummary(skills.length, systems.length) });
    }
    void loadCatalog();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    headingRef.current?.focus();
  }, [editor]);

  // M7-A12 (#988): discover whether the canonical loop surfaces exist before
  // offering the loop start. Every surface is probed for real; a missing one
  // leaves the control disabled with its actual cause (#286). Nothing is
  // simulated and no timer fakes readiness. The Goal read doubles as the
  // refresh restore: ids only ever come back from the APIs, never from
  // client-side storage.
  useEffect(() => {
    let cancelled = false;
    async function probeLoopSurfaces() {
      // frontend-api-routes: allow /v1/design/packs is the #793 pack-selector listing; not mounted at this base — its absence is the honest disabled cause (#988/#286).
      const packsProbe = apiGet<PackSummary[]>("/v1/design/packs");
      // frontend-api-routes: allow /v1/goals is the #458 Goal revisions surface; not mounted at this base — its absence is the honest disabled cause (#988/#286).
      const goalsProbe = apiGet<GoalRecord[]>("/v1/goals");
      // frontend-api-routes: allow /v1/creative-briefs is the #774 CreativeBrief revision surface; not mounted at this base — its absence is the honest disabled cause (#988/#286).
      const briefsProbe = apiGet<BriefRecord[]>("/v1/creative-briefs");
      // frontend-api-routes: allow /v1/runs is the canonical Run listing (loop mint, ADR-092926-7a01); not mounted at this base — its absence is the honest disabled cause (#988/#286).
      const runsProbe = apiGet<LoopRunRecord[]>("/v1/runs");
      const [packsResult, goalsResult, briefsResult, runsResult] = await Promise.allSettled([
        packsProbe,
        goalsProbe,
        briefsProbe,
        runsProbe,
      ]);
      if (cancelled) return;
      const nextSurfaces: LoopSurfaces = {
        packs: packsResult.status === "fulfilled" ? readySurface() : unavailableSurface(packsResult.reason),
        goals: goalsResult.status === "fulfilled" ? readySurface() : unavailableSurface(goalsResult.reason),
        briefs: briefsResult.status === "fulfilled" ? readySurface() : unavailableSurface(briefsResult.reason),
        runs: runsResult.status === "fulfilled" ? readySurface() : unavailableSurface(runsResult.reason),
      };
      if (packsResult.status === "fulfilled") {
        const listed = packsResult.value.filter((pack) => (PACK_IDS as readonly string[]).includes(pack.pack_id));
        setPacks(listed);
      }
      setLoopSurfaces(nextSurfaces);

      // Refresh restore: if a Goal already exists for this scope, adopt the
      // newest revision and its brief + run from the APIs. A missing record
      // simply means no loop is open; nothing is fabricated.
      if (goalsResult.status !== "fulfilled" || goalsResult.value.length === 0) {
        setLoopMessage(
          Object.values(nextSurfaces).every((surface) => surface.status === "ready")
            ? "Choose a pack and describe the Goal to open a loop."
            : "Opening a loop is disabled until the canonical surfaces above are available. Nothing is simulated in the meantime.",
        );
        return;
      }
      const goal = goalsResult.value[0];
      const [briefsForGoal, runsForGoal] = await Promise.allSettled([
        // frontend-api-routes: allow /v1/creative-briefs is the #774 CreativeBrief revision surface; not mounted at this base — its absence is the honest disabled cause (#988/#286).
        apiGet<BriefRecord[]>(`/v1/creative-briefs?goal_id=${encodeURIComponent(goal.goal_id)}`),
        // frontend-api-routes: allow /v1/runs is the canonical Run listing (loop mint, ADR-092926-7a01); not mounted at this base — its absence is the honest disabled cause (#988/#286).
        apiGet<LoopRunRecord[]>(`/v1/runs?goal_id=${encodeURIComponent(goal.goal_id)}`),
      ]);
      if (cancelled) return;
      const brief = briefsForGoal.status === "fulfilled" ? briefsForGoal.value.find((candidate) => candidate.goal_id === goal.goal_id) : undefined;
      const run = runsForGoal.status === "fulfilled" ? runsForGoal.value.find((candidate) => candidate.goal_id === goal.goal_id) : undefined;
      if (goal && brief && run) {
        setOpenLoop({ goal, brief, run });
        setSelectedPackId((current) => current || run.pack_id);
        setLoopMessage("Loop restored from the canonical records.");
      } else {
        setLoopMessage("Choose a pack and describe the Goal to open a loop.");
      }
    }
    void probeLoopSurfaces();
    return () => { cancelled = true; };
  }, []);

  const mode = ARTIFACT_MODES.find((candidate) => candidate.id === selectedMode) ?? ARTIFACT_MODES[0];
  const skill = catalog.skills.find((candidate) => candidate.slug === selectedSkillSlug);
  const systemSlug = catalog.systems.some((system) => system.slug === selectedSystemSlug) ? selectedSystemSlug : (catalog.systems[0]?.slug ?? selectedSystemSlug);
  const canOpenEditor = prompt.trim().length > 0;
  const canSaveProject = canOpenEditor && Boolean(skill && systemSlug);

  // M7-A12 (#988): the loop start is gated on the REAL availability of every
  // canonical surface it must mint, and on the Goal fields being present.
  const missingSurfaces = (Object.keys(LOOP_SURFACE_LABELS) as (keyof LoopSurfaces)[]).filter(
    (key) => loopSurfaces[key].status !== "ready",
  );
  const loopFieldsReady = Boolean(selectedPackId) && goalTitle.trim().length > 0 && desiredOutcome.trim().length > 0 && stopConditions.trim().length > 0;
  const loopDisabledCause = openLoop
    ? "Loop already open. Refresh restores its ids from the canonical records."
    : missingSurfaces.length > 0
      ? `Cannot open a loop: ${missingSurfaces.map((key) => `${LOOP_SURFACE_LABELS[key]} is ${loopSurfaces[key].status === "probing" ? "still being checked" : `unavailable (${loopSurfaces[key].cause})`}`).join("; ")}. Nothing is simulated while a surface is missing.`
      : !loopFieldsReady
        ? "Choose a pack, then give the Goal its title, desired outcome, and stop conditions."
        : null;
  const canOpenLoop = loopFieldsReady && missingSurfaces.length === 0 && !openingLoop && !openLoop;

  async function openDesignLoop(): Promise<void> {
    if (!canOpenLoop) {
      setLoopMessage(loopDisabledCause ?? "Opening a loop is not available right now.");
      return;
    }
    setOpeningLoop(true);
    setLoopMessage("Minting the Goal revision…");
    try {
      // Mint order is the canonical dependency order: Goal revision first
      // (#458), then the CreativeBrief projected onto that exact revision
      // (#774), then one canonical Run carrying the pack binding and the
      // exploration params (#793/#984). Width/policy ride on the Run — they
      // are never part of the Goal payload, so tuning exploration can never
      // rewrite Goal identity.
      // frontend-api-routes: allow /v1/goals is the #458 Goal revisions surface; not mounted at this base — the probe above has already proven it ready before this call runs (#988/#286).
      const goal = await apiPost<GoalRecord>("/v1/goals", {
        title: goalTitle.trim(),
        desired_outcome: desiredOutcome.trim(),
        stop_conditions: stopConditions.trim(),
      });
      setLoopMessage("Minting the CreativeBrief revision…");
      // frontend-api-routes: allow /v1/creative-briefs is the #774 CreativeBrief revision surface; not mounted at this base — the probe above has already proven it ready before this call runs (#988/#286).
      const brief = await apiPost<BriefRecord>("/v1/creative-briefs", {
        goal_id: goal.goal_id,
        goal_revision: goal.goal_revision,
        audience: briefAudience.trim(),
        constraints: briefConstraints.trim(),
        guidance: briefGuidance.trim(),
      });
      setLoopMessage("Starting the loop Run…");
      // frontend-api-routes: allow /v1/runs is the canonical Run mint (loop Graph/Run per ADR-092926-7a01); not mounted at this base — the probe above has already proven it ready before this call runs (#988/#286).
      const run = await apiPost<LoopRunRecord>("/v1/runs", {
        goal_id: goal.goal_id,
        goal_revision: goal.goal_revision,
        brief_id: brief.brief_id,
        brief_revision: brief.brief_revision,
        pack_id: selectedPackId,
        width,
        policy,
      });
      setOpenLoop({ goal, brief, run });
      setSearchParams((prev) => {
        if (!prev.get("run")) return prev;
        const next = new URLSearchParams(prev);
        next.delete("run");
        return next;
      }, { replace: true });
      setLoopMessage("Loop open. These ids are the canonical records; refresh restores them from the APIs.");
    } catch (err) {
      // A failed mint is reported as what it is. No partial loop is claimed:
      // whatever minted stays queryable server-side; the surface shows the
      // actual failure instead of a fabricated open loop.
      setLoopMessage(err instanceof ApiError ? `Opening the loop failed: ${err.message} (HTTP ${err.status} from ${err.path})` : `Opening the loop failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setOpeningLoop(false);
    }
  }

  const persistArtifactMarkup = useCallback((fixedMode: FixedPageMode, markup: string, trustRecommendation: VisualArtifactTrustRecommendation) => {
    const safeMarkup = sanitizeVisualArtifactMarkup(markup);
    const artifact: PersistedFixedPageArtifact = { markup: safeMarkup, trustRecommendation };
    setArtifactMarkup((current) => ({ ...current, [fixedMode]: artifact }));
    try {
      const stored: unknown = JSON.parse(window.localStorage.getItem(FIXED_PAGE_STORAGE_KEY) ?? "{}");
      window.localStorage.setItem(
        FIXED_PAGE_STORAGE_KEY,
        JSON.stringify({ ...(typeof stored === "object" && stored !== null ? stored : {}), [fixedMode]: artifact }),
      );
    } catch {
      // Browser storage can be unavailable; the in-memory editor remains usable.
    }
  }, []);

  function selectMode(id: ArtifactModeId): void {
    selectedModeRef.current = id;
    setSelectedMode(id);
    const next = catalog.skills.find((candidate) => id === "deck" ? candidate.mode === "deck" : candidate.render_slot === "renderer.fixed-page") ?? catalog.skills[0];
    if (next) {
      setSelectedSkillSlug(next.slug);
      setResponses(Object.fromEntries((next.discovery_form ?? []).map((field) => [field.key, fieldValue(field)])));
    }
    setEditor(null);
    setStatus(`${ARTIFACT_MODES.find((candidate) => candidate.id === id)?.name ?? id} selected.`);
  }

  function selectSkill(slug: string): void {
    const next = catalog.skills.find((candidate) => candidate.slug === slug);
    setSelectedSkillSlug(slug);
    setResponses(Object.fromEntries((next?.discovery_form ?? []).map((field) => [field.key, fieldValue(field)])));
  }

  async function saveProject(): Promise<string> {
    if (editorProjectId) return editorProjectId;
    if (!canSaveProject || !skill) throw new Error("Choose a design skill and system before saving.");
    const project = await apiPost<{ id: string }>("/v1/design/projects", {
      skill_slug: skill.slug,
      responses: { ...responses, brief: prompt },
      design_system_slug: systemSlug,
      trust_tier: "t3",
    });
    setEditorProjectId(project.id);
    return project.id;
  }

  function openEditor(): void {
    if (!canOpenEditor) {
      setStatus("Enter a brief before opening the editor.");
      return;
    }
    setEditor(selectedMode === "deck" ? "deck" : "fixed");
    setStatus(`${mode.name} editor opened. This is an unsaved local draft until a project is saved.`);
  }

  if (editor === "deck") return <DeckBuilder initialPrompt={prompt} workspaceId={activeWorkspaceId} designProjectId={editorProjectId} onSave={canSaveProject ? saveProject : undefined} onExit={() => { setEditor(null); setEditorProjectId(null); setStatus("Returned to the Design Studio brief."); }} />;
  if (editor === "fixed") return <FixedPageEditor artifactName={mode.name} initialPrompt={prompt} workspaceId={activeWorkspaceId} designProjectId={editorProjectId} onSave={canSaveProject ? saveProject : undefined} onExit={() => { setEditor(null); setEditorProjectId(null); setStatus("Returned to the Design Studio brief."); }} />;

  return (
    <div aria-label="Design Studio">
      <PageHeader title="Design Studio" subtitle="Create presentations, posters, infographics, and other visual artifacts" />
      {/* Focus anchor for editor transitions. The visible page heading comes
          from PageHeader, so this textless target avoids rendering a second
          h1 while still giving keyboard users a deterministic focus
          destination when an editor opens or closes. */}
      <div ref={headingRef} tabIndex={-1} style={{ position: "absolute", width: 1, height: 1, overflow: "hidden" }} />

      {/* M7-A12 (#988): the loop start is the FIRST committed choice — pack,
          Goal revision, CreativeBrief revision, exploration params — and it
          mints canonical objects only — no product-local loop kind, no intake phase
          enum, and no client-side system of record: every id shown here came
          from an API. The visual-mode picker below stays as the
          execute-backend choice for a loop that already exists. */}
      <section className="card" style={{ marginBottom: 16 }} aria-labelledby="loop-start-title">
        <h2 id="loop-start-title" style={{ fontFamily: "var(--hand)", fontSize: 16, margin: "0 0 4px" }}>Open a design loop</h2>
        <p style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", margin: "0 0 12px" }}>A loop starts from canonical objects: one domain pack, one Goal revision, one CreativeBrief on that revision, one Run carrying the pack binding and exploration params. Visual artifact modes are chosen after the loop exists, as the execute backend.</p>

        <div role="list" aria-label="Loop surface availability" style={{ display: "grid", gap: 6, marginBottom: 12 }}>
          {(Object.keys(LOOP_SURFACE_LABELS) as (keyof LoopSurfaces)[]).map((key) => (
            <div key={key} role="listitem" style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap", borderBottom: "1px solid var(--rule)", paddingBottom: 4 }}>
              <span style={{ fontFamily: "var(--hand)", fontSize: 12 }}>{LOOP_SURFACE_LABELS[key]}</span>
              <span style={{ fontFamily: "var(--mono)", fontSize: 9, textTransform: "uppercase", color: loopSurfaces[key].status === "ready" ? "var(--accent)" : "var(--pencil)" }}>{loopSurfaces[key].status}</span>
              {loopSurfaces[key].cause && <span style={{ fontFamily: "var(--mono)", fontSize: 9, color: "var(--pencil)", width: "100%" }}>{loopSurfaces[key].cause}</span>}
            </div>
          ))}
        </div>

        <div role="group" aria-label="Domain pack" aria-describedby="loop-pack-help" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))", gap: 8, marginBottom: 12 }}>
          {packs.map((pack) => {
            const selected = pack.pack_id === selectedPackId;
            return <button key={pack.pack_id} type="button" aria-pressed={selected} disabled={openingLoop} onClick={() => { setSelectedPackId(pack.pack_id); setLoopMessage(`Pack ${pack.name} selected.`); }} className="card" style={{ cursor: "pointer", textAlign: "left", border: selected ? "2px solid var(--accent)" : "1.3px solid var(--rule)", background: selected ? "var(--paper)" : undefined, padding: 12 }}>
              <span style={{ fontFamily: "var(--hand)", fontSize: 14, fontWeight: 600 }}>{pack.name}</span>
              <span style={{ display: "block", fontFamily: "var(--hand)", fontSize: 11, color: "var(--pencil)", marginTop: 4 }}>{pack.summary}</span>
            </button>;
          })}
        </div>
        <p id="loop-pack-help" style={{ fontFamily: "var(--hand)", fontSize: 11, color: "var(--pencil)", margin: "-6px 0 12px" }}>{loopSurfaces.packs.status === "ready" ? "A pack is a bundle of defaults for the one loop — never a product or a route." : "Pack listing unavailable; the pack choice stays disabled with its cause."}</p>

        <label htmlFor="loop-goal-title" style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Goal title</label>
        <input id="loop-goal-title" value={goalTitle} disabled={(missingSurfaces.length > 0 && loopSurfaces.goals.status !== "ready") || openingLoop || Boolean(openLoop)} onChange={(event) => setGoalTitle(event.target.value)} style={{ width: "100%", boxSizing: "border-box", padding: "8px 10px", borderRadius: 8, border: "1px solid var(--rule)", fontFamily: "var(--hand)", fontSize: 13, marginBottom: 8 }} />
        <label htmlFor="loop-goal-outcome" style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Desired outcome</label>
        <textarea id="loop-goal-outcome" value={desiredOutcome} disabled={openingLoop || Boolean(openLoop)} onChange={(event) => setDesiredOutcome(event.target.value)} rows={2} style={{ width: "100%", boxSizing: "border-box", padding: "8px 10px", borderRadius: 8, border: "1px solid var(--rule)", fontFamily: "var(--hand)", fontSize: 13, marginBottom: 8, resize: "vertical" }} />
        <label htmlFor="loop-goal-stop" style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Stop conditions</label>
        <textarea id="loop-goal-stop" value={stopConditions} disabled={openingLoop || Boolean(openLoop)} onChange={(event) => setStopConditions(event.target.value)} rows={2} style={{ width: "100%", boxSizing: "border-box", padding: "8px 10px", borderRadius: 8, border: "1px solid var(--rule)", fontFamily: "var(--hand)", fontSize: 13, marginBottom: 12, resize: "vertical" }} />

        <p style={{ fontFamily: "var(--hand)", fontSize: 13, margin: "0 0 8px" }}>CreativeBrief</p>
        <label htmlFor="loop-brief-audience" style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Audience</label>
        <input id="loop-brief-audience" value={briefAudience} disabled={openingLoop || Boolean(openLoop)} onChange={(event) => setBriefAudience(event.target.value)} style={{ width: "100%", boxSizing: "border-box", padding: "8px 10px", borderRadius: 8, border: "1px solid var(--rule)", fontFamily: "var(--hand)", fontSize: 13, marginBottom: 8 }} />
        <label htmlFor="loop-brief-constraints" style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Constraints</label>
        <textarea id="loop-brief-constraints" value={briefConstraints} disabled={openingLoop || Boolean(openLoop)} onChange={(event) => setBriefConstraints(event.target.value)} rows={2} style={{ width: "100%", boxSizing: "border-box", padding: "8px 10px", borderRadius: 8, border: "1px solid var(--rule)", fontFamily: "var(--hand)", fontSize: 13, marginBottom: 8, resize: "vertical" }} />
        <label htmlFor="loop-brief-guidance" style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Creative guidance</label>
        <textarea id="loop-brief-guidance" value={briefGuidance} disabled={openingLoop || Boolean(openLoop)} onChange={(event) => setBriefGuidance(event.target.value)} rows={2} style={{ width: "100%", boxSizing: "border-box", padding: "8px 10px", borderRadius: 8, border: "1px solid var(--rule)", fontFamily: "var(--hand)", fontSize: 13, marginBottom: 12, resize: "vertical" }} />

        <div style={{ display: "flex", gap: 12, flexWrap: "wrap", marginBottom: 8 }}>
          <label htmlFor="loop-width" style={{ fontSize: 12 }}>Exploration width
            <input id="loop-width" type="number" min={WIDTH_MIN} max={WIDTH_MAX} value={width} disabled={openingLoop || Boolean(openLoop)} onChange={(event) => { const parsed = Number.parseInt(event.target.value, 10); if (Number.isNaN(parsed)) { setWidth(DEFAULT_WIDTH); return; } setWidth(Math.min(WIDTH_MAX, Math.max(WIDTH_MIN, parsed))); }} style={{ display: "block", width: 90, padding: "8px 10px", borderRadius: 8, border: "1px solid var(--rule)", fontFamily: "var(--hand)", fontSize: 13, marginTop: 4 }} />
          </label>
          <label htmlFor="loop-policy" style={{ fontSize: 12 }}>Exploration policy
            <select id="loop-policy" value={policy} disabled={openingLoop || Boolean(openLoop)} onChange={(event) => setPolicy(event.target.value as ExplorationPolicy)} style={{ display: "block", padding: "8px 10px", borderRadius: 8, border: "1px solid var(--rule)", fontFamily: "var(--hand)", fontSize: 13, marginTop: 4 }}>
              {EXPLORATION_POLICIES.map((candidate) => <option key={candidate} value={candidate}>{candidate}</option>)}
            </select>
          </label>
        </div>
        <p style={{ fontFamily: "var(--hand)", fontSize: 11, color: "var(--pencil)", margin: "0 0 12px" }}>Width and policy are Run exploration params (#984) — changing them is not a Goal revision. The pack's Rubric catalog is instantiated onto the Goal (#791) and stays unlocked until the first fence lock.</p>

        {openLoop && (
          <div role="list" aria-label="Open loop records" style={{ display: "grid", gap: 6, marginBottom: 12 }}>
            <div role="listitem" style={{ border: "1px solid var(--rule)", borderRadius: 6, padding: "8px 10px", fontFamily: "var(--mono)", fontSize: 10 }}>
              Goal {openLoop.goal.goal_id} · revision {openLoop.goal.goal_revision} · {openLoop.goal.title}
            </div>
            <div role="listitem" style={{ border: "1px solid var(--rule)", borderRadius: 6, padding: "8px 10px", fontFamily: "var(--mono)", fontSize: 10 }}>
              CreativeBrief {openLoop.brief.brief_id} · revision {openLoop.brief.brief_revision}
            </div>
            <div role="listitem" style={{ border: "1px solid var(--rule)", borderRadius: 6, padding: "8px 10px", fontFamily: "var(--mono)", fontSize: 10 }} data-loop-run-record>
              Run {openLoop.run.run_id} · pack {openLoop.run.pack_id} · width {openLoop.run.width} · policy {openLoop.run.policy}
            </div>
          </div>
        )}

        <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
          <button type="button" className="btn-primary" disabled={!canOpenLoop} onClick={openDesignLoop} aria-describedby="loop-start-state" style={{ padding: "9px 16px", borderRadius: 8 }}>{openingLoop ? "Opening the loop…" : "Open the loop"}</button>
          <span id="loop-start-state" role="status" aria-live="polite" style={{ fontFamily: "var(--hand)", fontSize: 11, color: "var(--pencil)" }}>{loopDisabledCause ? `${loopDisabledCause} — ${loopMessage}` : loopMessage}</span>
        </div>
      </section>

      {/* M7-A10 (#986): the loop host — spine, Rubric, waves, scoreboard,
          fence, lineage, and pack viewers, each projected from the canonical
          APIs the Run evidence and the waiting-NodeRun door disclose. The
          host renders only when a canonical Run identity exists; keyed so a
          changed identity starts from a clean, un-fabricated state. */}
      {loopRunId && <DesignLoopHost key={loopRunId} runId={loopRunId} packs={packs} />}

      <section className="card" style={{ marginBottom: 16 }} aria-labelledby="artifact-types-title">
        <h2 id="artifact-types-title" style={{ fontFamily: "var(--hand)", fontSize: 16, margin: "0 0 4px" }}>What are you making?</h2>
        <p style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", margin: "0 0 12px" }}>Every format shares one project, brand, asset, and editing workspace. Presentations add deck-specific page and presentation tools. This picker is the execute-backend choice inside a loop that already exists — it is not how a loop starts, and no Goal is required to browse it.</p>
        <div role="group" aria-label="Design artifact types" aria-describedby="design-artifact-types-help" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: 8 }}>
          {ARTIFACT_MODES.map((artifact) => {
            const selected = artifact.id === selectedMode;
            return <button key={artifact.id} type="button" aria-pressed={selected} onClick={() => selectMode(artifact.id)} className="card" style={{ cursor: "pointer", textAlign: "left", border: selected ? "2px solid var(--accent)" : "1.3px solid var(--rule)", background: selected ? "var(--paper)" : undefined, padding: 12 }}>
              <span style={{ fontFamily: "var(--hand)", fontSize: 14, fontWeight: 600 }}>{artifact.name}</span>
              <span style={{ display: "block", fontFamily: "var(--hand)", fontSize: 11, color: "var(--pencil)", marginTop: 4 }}>{artifact.description}</span>
            </button>;

          })}
        </div>
        <p id="design-artifact-types-help" style={{ fontFamily: "var(--hand)", fontSize: 11, color: "var(--pencil)", margin: "10px 0 0" }}>Keyboard: Tab moves between artifact types; Enter or Space selects one. The selected type is announced as pressed.</p>
      </section>

      <section className="card" style={{ marginBottom: 16, borderColor: catalog.status === "ready" ? "var(--ok, #5a9a4a)" : "var(--rule)" }} aria-live="polite" aria-labelledby="design-resources-title">
        <div style={{ display: "flex", justifyContent: "space-between", gap: 12, alignItems: "baseline", flexWrap: "wrap" }}><h2 id="design-resources-title" style={{ fontFamily: "var(--hand)", fontSize: 15, margin: 0 }}>Design resources</h2><span style={{ fontFamily: "var(--mono)", fontSize: 9, textTransform: "uppercase" }}>{catalog.status}</span></div>
        <p style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", margin: "6px 0 0" }}>{catalog.message}</p>
        {catalog.skills.length > 0 && <label style={{ display: "block", marginTop: 10, fontSize: 12 }}>Design skill
          <select value={selectedSkillSlug} onChange={(event) => selectSkill(event.target.value)} aria-describedby="design-skill-help">
            {catalog.skills.map((candidate) => <option key={candidate.slug} value={candidate.slug}>{candidate.name}</option>)}
          </select>
        </label>}
        {catalog.skills.length > 0 && <div aria-label="Available design skills" style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 10 }}>{catalog.skills.map((candidate) => <span key={candidate.slug} style={{ fontSize: 11, color: "var(--pencil)" }}>{candidate.name}</span>)}</div>}
        {catalog.systems.length > 0 && <label style={{ display: "block", marginTop: 8, fontSize: 12 }}>Design system
          <select value={systemSlug} onChange={(event) => setSelectedSystemSlug(event.target.value)}><option value="">Choose a design system</option>{catalog.systems.map((system) => <option key={system.slug} value={system.slug}>{system.name}</option>)}</select>
        </label>}
        {skill && <p id="design-skill-help" style={{ color: "var(--pencil)", fontSize: 11, marginBottom: 0 }}>{skill.description}</p>}
      </section>

      <section className="card" style={{ marginBottom: 16 }} aria-labelledby="persisted-projects-title">
        <div style={{ display: "flex", justifyContent: "space-between", gap: 12, alignItems: "baseline", flexWrap: "wrap" }}><h2 id="persisted-projects-title" style={{ fontFamily: "var(--hand)", fontSize: 15, margin: 0 }}>Persisted Design projects</h2><span style={{ fontFamily: "var(--mono)", fontSize: 9, textTransform: "uppercase" }}>{projectState.status}</span></div>
        <div style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", marginTop: 6 }}>
          {projectState.message} These are read-only facts from the Design service; they do not claim that visual generation occurred.
        </div>
        {projectState.projects.length > 0 && (
          <div role="list" style={{ display: "grid", gap: 8, marginTop: 10 }} aria-label="Persisted Design projects">
            {projectState.projects.map((project) => (
              <div key={project.id} role="listitem" style={{ border: "1px solid var(--rule)", borderRadius: 6, padding: "9px 10px" }}>
                <div style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                  <span style={{ fontFamily: "var(--hand)", fontSize: 13, fontWeight: 600 }}>{project.name}</span>
                  <span style={{ fontFamily: "var(--mono)", fontSize: 8, textTransform: "uppercase", color: "var(--accent)" }}>
                    {project.output_count} stored output{project.output_count === 1 ? "" : "s"}
                  </span>
                </div>
                <div style={{ fontFamily: "var(--mono)", fontSize: 9, color: "var(--pencil)", marginTop: 3 }}>
                  {project.skill_slug} · {project.design_system_slug}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="card" style={{ marginBottom: 16 }} aria-labelledby="artifact-brief-title">
        <h2 id="artifact-brief-title" style={{ fontFamily: "var(--hand)", fontSize: 16, margin: "0 0 4px" }}>{mode.name}</h2>
        <p style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", margin: "0 0 12px" }}>{mode.description}</p>
        {skill?.discovery_form?.map((field) => <label key={field.key} style={{ display: "block", marginBottom: 10, fontSize: 12 }}>{field.label}{field.required === false ? " (optional)" : ""}
          {field.field_type === "select" ? <select value={responses[field.key] ?? ""} onChange={(event) => setResponses((current) => ({ ...current, [field.key]: event.target.value }))}>{field.options?.map((option) => <option key={option} value={option}>{option}</option>)}</select> : field.field_type === "color" ? <input type="color" value={responses[field.key] || "#6366f1"} onChange={(event) => setResponses((current) => ({ ...current, [field.key]: event.target.value }))} /> : <input value={responses[field.key] ?? ""} onChange={(event) => setResponses((current) => ({ ...current, [field.key]: event.target.value }))} />}
          <span style={{ display: "block", color: "var(--pencil)", fontSize: 11 }}>{field.description}</span>
        </label>)}
        <label htmlFor="design-prompt" style={{ fontFamily: "var(--hand)", fontSize: 13, display: "block", marginBottom: 6 }}>Describe the artifact</label>
        <p id="design-prompt-help" style={{ fontFamily: "var(--hand)", fontSize: 11, color: "var(--pencil)", margin: "0 0 6px" }}>Enter a brief, then open the keyboard-complete editor. The draft stays local until a durable project save is connected.</p>
        <textarea id="design-prompt" aria-describedby="design-prompt-help" value={prompt} onChange={(event) => setPrompt(event.target.value)} placeholder={`Describe the ${mode.name.toLowerCase()} you want to create…`} rows={4} style={{ width: "100%", boxSizing: "border-box", padding: "10px 12px", borderRadius: 8, border: "1px solid var(--rule)", fontFamily: "var(--hand)", fontSize: 14, resize: "vertical" }} />
        <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap", marginTop: 10 }}>
          <button type="button" className="btn-primary" disabled={!canOpenEditor} onClick={openEditor} aria-describedby="design-execution-state" style={{ padding: "9px 16px", borderRadius: 8 }}>{selectedMode === "deck" ? "Open Deck editor" : "Open editor"}</button>
          <span id="design-execution-state" role="status" aria-live="polite" style={{ fontFamily: "var(--hand)", fontSize: 11, color: "var(--pencil)" }}>{status}</span>

        </div>
      </section>

      {/* #768: the selected fixed-page artifact is previewed and edited only
          through the shared visual boundary. Markup loaded from storage or
          pasted/dropped by the user is sanitized here, and the pre-scan
          verdict travels with the artifact so blocked content is never
          recommended for a trust upgrade. */}
      {selectedMode !== "deck" && (
        <section className="card" style={{ marginBottom: 16 }} aria-label={`${mode.name} visual artifact`}>
          <FixedPageArtifactEditor
            key={selectedMode}
            mode={selectedMode}
            initialMarkup={artifactMarkup[selectedMode]?.markup}
            initialTrustRecommendation={artifactMarkup[selectedMode]?.trustRecommendation}
            onMarkupChange={(markup, trustRecommendation) => persistArtifactMarkup(selectedMode, markup, trustRecommendation)}
          />
        </section>
      )}

      <section className="card" aria-labelledby="availability-title"><h2 id="availability-title" style={{ fontFamily: "var(--hand)", fontSize: 15, margin: "0 0 10px" }}>Availability</h2><div role="list" aria-label="Design Studio availability" style={{ display: "grid", gap: 8 }}>
        {[{ label: "Loop start (Goal + CreativeBrief + pack + Run)", state: missingSurfaces.length === 0 ? "available" : loopSurfaces.packs.status === "probing" || loopSurfaces.goals.status === "probing" ? "checking" : "unavailable", detail: "Opening a loop mints a Goal revision, a CreativeBrief revision, a pack binding, and one canonical Run; missing surfaces leave it disabled with their cause." }, { label: "Design resource discovery", state: catalog.status === "ready" ? "available" : catalog.status, detail: "Skills and design systems are discovered from the connected Design service." }, { label: "Editing + preview", state: "available", detail: "Fixed-page and Deck editors expose selection, property controls, keyboard movement, and visible status." }, { label: "Presentation + export", state: "available", detail: "Deck presentation, ordered-page navigation, and HTML/print export are keyboard-operable." }].map((step) => <div key={step.label} role="listitem" style={{ border: "1px solid var(--rule)", borderRadius: 6, padding: "9px 10px" }}><div style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}><span style={{ fontFamily: "var(--hand)", fontSize: 13, fontWeight: 600 }}>{step.label}</span><span style={{ fontFamily: "var(--mono)", fontSize: 8, textTransform: "uppercase", color: "var(--accent)" }}>{step.state}</span></div><div style={{ fontFamily: "var(--hand)", fontSize: 11, color: "var(--pencil)", marginTop: 3 }}>{step.detail}</div></div>)}
      </div></section>
    </div>

  );
}

/**
 * The loop host (M7-A10, #986). One canonical Run identity in, canonical
 * evidence out: the spine, the Rubric panel, the thesis/wave list, the
 * scoreboard, the fence bar, the lineage chain, and the pack viewer — every
 * one derived in lib/designLoopHost from what the shared inspection seam
 * (/v1/dag-runs/{run_id}) and the waiting-NodeRun door (/v1/hitl) disclose.
 * There is no stage clock here: the display changes only when new canonical
 * evidence is read (mount, the refresh control, or a fence answer), never on
 * a timer (#286/#465). All mutating controls are bound to the #794 waiting
 * path or disabled with their cause.
 */
function DesignLoopHost({ runId, packs }: { runId: string; packs: PackSummary[] }) {
  const [evidence, setEvidence] = useState<LoopRunEvidence | null>(null);
  const [evidenceStatus, setEvidenceStatus] = useState<"loading" | "ready" | "unavailable">("loading");
  const [evidenceCause, setEvidenceCause] = useState<string | null>(null);
  const [fence, setFence] = useState<FencePause | null>(null);
  const [fenceCause, setFenceCause] = useState<string | null>(null);
  const [rationale, setRationale] = useState("");
  const [fenceBusy, setFenceBusy] = useState(false);
  const [fenceResult, setFenceResult] = useState<string | null>(null);

  // Time travel (#1615): every position is re-read from the canonical
  // time-travel API (#1612 load/fork). The browser keeps only the selected
  // sequence and the latest answers — never a snapshot store of loop state.
  const [, setSearchParams] = useSearchParams();
  const [ttTimeline, setTtTimeline] = useState<TimeTravelTimeline | null>(null);
  const [ttFailure, setTtFailure] = useState<{ runId: string; cause: string } | null>(null);
  const [ttSelected, setTtSelected] = useState<number | null>(null);
  // The sequence the latest inspection click asked for. A slower, earlier
  // answer must never overwrite a newer selection's evidence, so every
  // settlement (including errors) is discarded once superseded.
  const ttRequestedRef = useRef<number | null>(null);
  const [ttInspection, setTtInspection] = useState<TimeTravelInspection | null>(null);
  const [ttInspectStatus, setTtInspectStatus] = useState<"idle" | "loading" | "ready" | "unavailable">("idle");
  const [ttInspectCause, setTtInspectCause] = useState<string | null>(null);
  const [forkReason, setForkReason] = useState("");
  const [forkBusy, setForkBusy] = useState(false);
  const [forkResult, setForkResult] = useState<string | null>(null);
  const [forkedChild, setForkedChild] = useState<string | null>(null);

  const load = useCallback(
    async (): Promise<{ detail: LoopRunEvidence; pending: unknown; fenceCause: string | null }> => {
      // frontend-api-routes: /v1/dag-runs/{id} is the shared inspection seam —
      // the same canonical Run detail the Run inspector page reads; no second
      // read path is minted here.
      const detail = await apiGet<LoopRunEvidence>(`/v1/dag-runs/${encodeURIComponent(runId)}`);
      // frontend-api-routes: /v1/hitl is the waiting-NodeRun door (#794); the
      // pending listing is how a fence is found without knowing its node first.
      const pending = await apiGet<unknown>("/v1/hitl/pending");
      return { detail, pending, fenceCause: null };
    },
    [runId],
  );

  useEffect(() => {
    let cancelled = false;
    load()
      .then(({ detail, pending, fenceCause }) => {
        if (cancelled) return;
        setEvidence(detail);
        setFence(fenceForRun(pending, runId));
        setFenceCause(fenceCause);
        setEvidenceCause(null);
        setEvidenceStatus("ready");
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        // One failed read unstates everything it would have fed: the panels
        // stay down with the actual cause instead of rendering stale or
        // fabricated evidence.
        const cause = err instanceof ApiError ? `HTTP ${err.status} from ${err.path}: ${err.message}` : err instanceof Error ? err.message : String(err);
        setEvidence(null);
        setFence(null);
        setFenceCause(err instanceof ApiError ? `HTTP ${err.status} from ${err.path}` : err instanceof Error ? err.message : String(err));
        setEvidenceCause(cause);
        setEvidenceStatus("unavailable");
      });
    return () => {
      cancelled = true;
    };
  }, [load, runId]);

  const spine = useMemo(() => (evidence ? deriveSpine(evidence, fence) : null), [evidence, fence]);
  const rubric = useMemo(() => deriveRubricPanel(fence), [fence]);
  const waves = useMemo(() => (evidence ? deriveWaves(evidence) : null), [evidence]);
  const scoreboard = useMemo(() => (evidence ? deriveScoreboard(evidence, fence) : null), [evidence, fence]);
  const fenceBar = useMemo(() => (evidence && fence ? deriveFenceBar(evidence, fence) : null), [evidence, fence]);
  const lineage = useMemo(() => (evidence ? deriveLineage(evidence, fence) : []), [evidence, fence]);
  const artifactView = useMemo(() => {
    if (!evidence) return null;
    const artifact = extractJudgedArtifact(evidence, fence);
    return artifact ? packArtifactView(artifact) : null;
  }, [evidence, fence]);
  const packKinds = useMemo(() => new Set(packs.flatMap((pack) => pack.artifact_kinds)), [packs]);

  // The timeline is read once the Run evidence is ready, and re-read on every
  // install of that evidence — including the fresh evidence the fence accept
  // handler installs after the decision is persisted, so the fence decision
  // and the moved event positions become inspectable without remounting the
  // page. Positions move only when canonical evidence is read, never on a
  // timer (#286/#465). The display status is derived from which Run the
  // installed answer belongs to: an answer for another Run (or none yet) is
  // "loading", so no stale timeline is presented as this Run's.
  useEffect(() => {
    if (evidenceStatus !== "ready") return;
    let cancelled = false;
    // frontend-api-routes: /v1/dag-runs/{id}/time-travel is the #1615 timeline
    // projection of the #1612 durable event sequence — the same canonical
    // spine the inspection seam reads, never a client-side history.
    apiGet<unknown>(`/v1/dag-runs/${encodeURIComponent(runId)}/time-travel`)
      .then((raw) => {
        if (cancelled) return;
        const parsed = parseTimeTravelTimeline(raw);
        if (!parsed) {
          setTtTimeline(null);
          setTtFailure({ runId, cause: "the time-travel answer was malformed; no timeline is shown rather than an invented history" });
          return;
        }
        setTtTimeline(parsed);
        setTtFailure(null);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setTtTimeline(null);
        setTtFailure({ runId, cause: err instanceof ApiError ? `HTTP ${err.status} from ${err.path}: ${err.message}` : err instanceof Error ? err.message : String(err) });
      });
    return () => {
      cancelled = true;
    };
  }, [runId, evidenceStatus, evidence]);

  const ttStatus: "loading" | "ready" | "unavailable" =
    ttFailure && ttFailure.runId === runId ? "unavailable"
      : ttTimeline && ttTimeline.run_id === runId ? "ready"
        : "loading";
  const ttCause = ttFailure && ttFailure.runId === runId ? ttFailure.cause : null;

  const ttRows = useMemo(() => (ttTimeline ? deriveTimeTravelRows(ttTimeline) : []), [ttTimeline]);

  async function stepTo(sequence: number): Promise<void> {
    ttRequestedRef.current = sequence;
    setTtSelected(sequence);
    setTtInspectStatus("loading");
    setTtInspectCause(null);
    try {
      // frontend-api-routes: /v1/dag-runs/{id}/time-travel/{n} is the #1612
      // load at position n — inspect-only, writes nothing, starts no work.
      const raw = await apiGet<unknown>(`/v1/dag-runs/${encodeURIComponent(runId)}/time-travel/${sequence}`);
      if (ttRequestedRef.current !== sequence) return;
      const parsed = parseTimeTravelInspection(raw);
      if (!parsed) {
        setTtInspection(null);
        setTtInspectStatus("unavailable");
        setTtInspectCause("the inspection answer was malformed; no view is shown rather than a reconstructed state");
        return;
      }
      setTtInspection(parsed);
      setTtInspectStatus("ready");
    } catch (err) {
      if (ttRequestedRef.current !== sequence) return;
      setTtInspection(null);
      setTtInspectStatus("unavailable");
      setTtInspectCause(err instanceof ApiError ? `HTTP ${err.status} from ${err.path}: ${err.message}` : err instanceof Error ? err.message : String(err));
    }
  }

  async function forkAtSelected(): Promise<void> {
    if (ttSelected === null || forkBusy) return;
    const payload = forkReasonPayload(forkReason);
    if (!payload) {
      setForkResult("A fork requires a non-blank reason: it is the durable answer to why this variant exists.");
      return;
    }
    setForkBusy(true);
    setForkResult(null);
    try {
      // frontend-api-routes: /v1/dag-runs/{id}/time-travel/{n}/fork is the
      // #1612 fork — a QUEUED child Run with the reason in its provenance.
      // The source Run is never written and no work starts here.
      const receipt = await apiPost<{ child_run_id: string }>(`/v1/dag-runs/${encodeURIComponent(runId)}/time-travel/${ttSelected}/fork`, payload);
      setForkedChild(receipt.child_run_id);
      setForkResult(`Forked child Run ${receipt.child_run_id} at sequence ${ttSelected} — queued, no work started. The source timeline above stays visible and unchanged.`);
    } catch (err) {
      setForkResult(err instanceof ApiError ? `Fork failed: ${err.message} (HTTP ${err.status} from ${err.path})` : `Fork failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setForkBusy(false);
    }
  }

  async function accept(): Promise<void> {
    if (!fence || !scoreboard || fenceBusy) return;
    const payload = fenceAnswerPayload("accept", fence, scoreboard.reEval ? scoreboard.reEval.attemptId : null, rationale);
    if (!payload) {
      setFenceResult("Accept is not answerable from the disclosed evidence: it needs the fence's accept proposal and the cited re-evaluation Attempt" + (scoreboard.fenceFailed.length > 0 ? " and a recorded rationale for the failing gate" : "") + ".");
      return;
    }
    setFenceBusy(true);
    setFenceResult(null);
    try {
      // The #794 settlement: this answer lands on the waiting NodeRun through
      // the HITL door — the pause is consumed by the store, and the loop node
      // reads the decision on resume. A UI-only click is impossible: the
      // payload cites the disclosed re-evaluation Attempt and rubric identity,
      // and the route refuses anything that is not a durably waiting pause.
      await apiPost<unknown>(`/v1/hitl/${encodeURIComponent(fence.run_id)}/${encodeURIComponent(fence.node_id)}/answer`, payload);
      // Re-read the two canonical surfaces the panels derive from, and install
      // the fresh evidence here (the mount effect owns the install for page
      // loads; an event-handler flow installs its own). The pause should now
      // be consumed — the bar falls back to its no-waiting-fence state.
      const { detail, pending } = await load();
      setEvidence(detail);
      setFence(fenceForRun(pending, fence.run_id));
      setEvidenceCause(null);
      setEvidenceStatus("ready");
      setFenceResult("Accept answered on the waiting NodeRun; Run evidence reloaded.");
    } catch (err) {
      setFenceResult(err instanceof ApiError ? `Accept failed: ${err.message} (HTTP ${err.status} from ${err.path})` : `Accept failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setFenceBusy(false);
    }
  }

  const stepStateColor: Record<string, string> = {
    done: "var(--accent)",
    active: "var(--pencil)",
    parked: "var(--pencil)",
    pending: "var(--pencil)",
    "no-evidence": "var(--pencil)",
  };

  return (
    <section className="card" style={{ marginBottom: 16 }} aria-labelledby="loop-host-title" data-testid="loop-host">
      <div style={{ display: "flex", justifyContent: "space-between", gap: 12, alignItems: "baseline", flexWrap: "wrap" }}>
        <h2 id="loop-host-title" style={{ fontFamily: "var(--hand)", fontSize: 16, margin: "0 0 4px" }}>Loop host</h2>
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <span style={{ fontFamily: "var(--mono)", fontSize: 12 }} data-testid="loop-host-run-id">Run {runId}</span>
          <button type="button" onClick={() => { setEvidenceStatus("loading"); void load(); }} disabled={evidenceStatus === "loading"} aria-label="Reload loop evidence from the canonical APIs" style={{ padding: "6px 12px", borderRadius: 8, border: "1px solid var(--rule)", cursor: "pointer" }}>{evidenceStatus === "loading" ? "Reloading…" : "Reload evidence"}</button>
        </div>
      </div>
      <p style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", margin: "0 0 12px" }}>Every panel below is read from the canonical Run evidence and the waiting-NodeRun door. A panel names its cause when the record it shows is not disclosed at this base; nothing is simulated and no stage advances on a timer.</p>

      {evidenceStatus !== "ready" && (
        <p role="status" data-testid="loop-host-unavailable" style={{ fontFamily: "var(--hand)", fontSize: 13, color: "var(--pencil)" }}>
          {evidenceStatus === "loading"
            ? "Reading the Run evidence and the waiting-NodeRun door…"
            : `Loop evidence is unavailable: ${evidenceCause ?? "the inspection seam did not answer"}. No spine, rubric, scoreboard, or fence is shown without Run evidence.`}
        </p>
      )}

      {evidenceStatus === "ready" && evidence && spine && (
        <>
          <section aria-labelledby="spine-title" data-testid="loop-spine" style={{ marginBottom: 16 }}>
            <h3 id="spine-title" style={{ fontFamily: "var(--hand)", fontSize: 14, margin: "0 0 6px" }}>Loop spine {spine.current ? <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--accent)" }}>— current phase: {spine.current}</span> : null}</h3>
            <ol aria-label="Loop spine phases" style={{ listStyle: "none", display: "grid", gap: 4, padding: 0, margin: 0 }}>
              {SPINE_PHASES.map((phase) => {
                const step = spine.steps.find((candidate) => candidate.phase === phase);
                const state = step?.state ?? "pending";
                const isCurrent = spine.current === phase;
                return (
                  <li key={phase} aria-current={isCurrent ? "step" : undefined} data-spine-phase={phase} data-spine-state={state} style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "baseline", borderBottom: "1px solid var(--rule)", padding: "4px 0" }}>
                    <span style={{ fontFamily: "var(--hand)", fontSize: 13, fontWeight: isCurrent ? 700 : 400 }}>{phase}</span>
                    <span style={{ fontFamily: "var(--mono)", fontSize: 12, textTransform: "uppercase", color: stepStateColor[state] ?? "var(--pencil)" }}>{state}</span>
                    {step?.detail && <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)" }}>{step.detail}</span>}
                  </li>
                );
              })}
            </ol>
          </section>

          <section aria-labelledby="rubric-title" data-testid="loop-rubric" style={{ marginBottom: 16 }}>
            <h3 id="rubric-title" style={{ fontFamily: "var(--hand)", fontSize: 14, margin: "0 0 6px" }}>Rubric</h3>
            {rubric.available ? (
              <div style={{ display: "grid", gap: 4 }}>
                <span style={{ fontFamily: "var(--mono)", fontSize: 12 }} data-testid="rubric-identity">rubric {rubric.rubricId} · revision {rubric.rubricRevision}{rubric.goalId ? ` · goal ${rubric.goalId} @ r${rubric.goalRevision}` : ""}</span>
                {rubric.fencePoint && <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)" }}>named by the {rubric.fencePoint} fence payload</span>}
                {rubric.failedDimensions.length > 0 && <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)" }} data-testid="rubric-failed-dimensions">failed dimensions at this fence: {rubric.failedDimensions.join(", ")}</span>}
                <span style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)" }}>Dimension rows, weights, and lock state come from the rubric read and fence-ledger surfaces, which are not mounted at this base; identity above is the fence payload's disclosure, never a pack catalog default.</span>
              </div>
            ) : (
              <p style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", margin: 0 }}>{rubric.cause}</p>
            )}
          </section>

          <section aria-labelledby="waves-title" data-testid="loop-waves" style={{ marginBottom: 16 }}>
            <h3 id="waves-title" style={{ fontFamily: "var(--hand)", fontSize: 14, margin: "0 0 6px" }}>Explore waves</h3>
            {waves?.available ? (
              <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 4 }}>
                {waves.waves.map((wave) => (
                  <li key={`${wave.waveIndex}:${wave.thesis}`} style={{ fontFamily: "var(--mono)", fontSize: 12 }}>wave {wave.waveIndex} · {wave.thesis} · {wave.status}</li>
                ))}
              </ul>
            ) : (
              <p style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", margin: 0 }}>{waves?.cause ?? "Wave evidence is not readable yet."}</p>
            )}
          </section>

          <section aria-labelledby="scoreboard-title" data-testid="loop-scoreboard" style={{ marginBottom: 16 }}>
            <h3 id="scoreboard-title" style={{ fontFamily: "var(--hand)", fontSize: 14, margin: "0 0 6px" }}>Scoreboard</h3>
            <div style={{ display: "grid", gap: 4 }}>
              {scoreboard && scoreboard.fenceFailed.length > 0 ? (
                <ul aria-label="Dimensions the fence scored as failed" style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 4 }}>
                  {scoreboard.fenceFailed.map((row) => (
                    <li key={row.dimensionId} style={{ fontFamily: "var(--mono)", fontSize: 12 }} data-scoreboard-failed={row.dimensionId}>dimension {row.dimensionId} · failed at rubric revision {row.rubricRevision}</li>
                  ))}
                </ul>
              ) : (
                <span style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)" }}>No fence has disclosed a failed dimension on this Run.</span>
              )}
              {scoreboard?.reEval && <span style={{ fontFamily: "var(--mono)", fontSize: 12 }} data-testid="scoreboard-reeval">re-evaluation Attempt {scoreboard.reEval.attemptId} completed on node run {scoreboard.reEval.nodeRunId}</span>}
              <span style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)" }}>{scoreboard?.perDimensionCause}</span>
            </div>
          </section>

          <section aria-labelledby="fence-title" data-testid="loop-fence" style={{ marginBottom: 16 }}>
            <h3 id="fence-title" style={{ fontFamily: "var(--hand)", fontSize: 14, margin: "0 0 6px" }}>Fence</h3>
            {!fence ? (
              <p style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", margin: 0 }} data-testid="fence-none">
                {fenceCause ? `The waiting-NodeRun door did not answer: ${fenceCause}. ` : "No waiting fence is disclosed on this Run. "}
                Park, redirect, and accept exist only against waiting NodeRun evidence (#794); with none, there is nothing to decide and no decision is offered.
              </p>
            ) : (
              <div style={{ display: "grid", gap: 8 }} data-testid="fence-bar">
                <div style={{ fontFamily: "var(--mono)", fontSize: 12, display: "grid", gap: 2 }}>
                  <span>node {fence.node_id}{fence.paused_at ? ` · paused at ${fence.paused_at}` : ""}</span>
                  {typeof fence.payload.fence_point === "string" && <span>fence point {fence.payload.fence_point}</span>}
                  {typeof fence.payload.decision_request === "string" && <span>decision requested: {fence.payload.decision_request}</span>}
                </div>
                {fenceBar?.verbs.filter((verb) => verb.requested).map((verb) => (
                  <div key={verb.verb} role="listitem" data-fence-verb={verb.verb} style={{ display: "grid", gap: 4, borderTop: "1px solid var(--rule)", paddingTop: 6 }}>
                    <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                      <button
                        type="button"
                        disabled={!verb.answerable || fenceBusy}
                        onClick={() => void accept()}
                        aria-describedby={`fence-verb-cause-${verb.verb}`}
                        style={{ padding: "7px 14px", borderRadius: 8, border: "1px solid var(--rule)", cursor: verb.answerable && !fenceBusy ? "pointer" : "not-allowed" }}
                      >
                        {verb.verb === "accept" ? "Accept" : verb.verb.startsWith("redirect_") ? `Redirect ${verb.verb.slice("redirect_".length)}` : "Park"}
                      </button>
                      <span id={`fence-verb-cause-${verb.verb}`} style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)" }}>{verb.cause}</span>
                    </div>
                    {verb.verb === "accept" && verb.answerable && scoreboard && scoreboard.fenceFailed.length > 0 && (
                      <div>
                        <label htmlFor="fence-rationale" style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Rationale (required: this accept overrides a failing gate)
                          <textarea id="fence-rationale" aria-label="Accept rationale" value={rationale} onChange={(event) => setRationale(event.target.value)} rows={2} style={{ width: "100%", boxSizing: "border-box", padding: "8px 10px", borderRadius: 8, border: "1px solid var(--rule)", fontFamily: "var(--hand)", fontSize: 13, resize: "vertical", marginTop: 4, display: "block" }} />
                        </label>
                      </div>
                    )}
                  </div>
                ))}
                {fenceResult && <p role="status" aria-live="polite" style={{ fontFamily: "var(--hand)", fontSize: 12, margin: 0 }}>{fenceResult}</p>}
              </div>
            )}
          </section>

          <section aria-labelledby="lineage-title" data-testid="loop-lineage" style={{ marginBottom: 16 }}>
            <h3 id="lineage-title" style={{ fontFamily: "var(--hand)", fontSize: 14, margin: "0 0 6px" }}>Lineage</h3>
            {lineage.length > 0 ? (
              <ol aria-label="Lineage from artifact to Goal revision" style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 2 }}>
                {lineage.map((hop, index) => (
                  <li key={`${hop.label}:${hop.id}:${index}`} style={{ fontFamily: "var(--mono)", fontSize: 12, borderBottom: "1px solid var(--rule)", padding: "3px 0" }}>
                    {hop.label} · {hop.id}{hop.detail ? ` · ${hop.detail}` : ""} <span style={{ color: "var(--pencil)" }}>({hop.source})</span>
                  </li>
                ))}
              </ol>
            ) : (
              <p style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", margin: 0 }}>The inspection seam disclosed no NodeRun, Attempt, or Goal binding for this Run yet; no lineage is shown rather than an invented chain.</p>
            )}
          </section>

          <section aria-labelledby="time-travel-title" data-testid="loop-time-travel" style={{ marginBottom: 16 }}>
            <h3 id="time-travel-title" style={{ fontFamily: "var(--hand)", fontSize: 14, margin: "0 0 6px" }}>Time travel</h3>
            <p style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", margin: "0 0 8px" }}>Inspect any recorded event sequence of this Run and fork a child Run from it (#1615, via the #1612 durable load/fork). Positions come from the canonical timeline; inspection writes nothing, and a fork starts no work — the child is queued until explicitly resumed. Nothing is stored in the browser.</p>
            {ttStatus !== "ready" || !ttTimeline ? (
              <p role="status" data-testid="tt-unavailable" style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", margin: 0 }}>
                {ttStatus === "loading" ? "Reading the durable event timeline…" : `The time-travel timeline is unavailable: ${ttCause ?? "the canonical API did not answer"}. No positions are shown without the durable history.`}
              </p>
            ) : (
              <div style={{ display: "grid", gap: 8 }}>
                {ttTimeline.fork && (
                  <p style={{ fontFamily: "var(--mono)", fontSize: 12, margin: 0 }} data-testid="tt-fork-provenance">
                    This Run is a fork of {ttTimeline.fork.parent_run_id} at sequence {ttTimeline.fork.source_event_sequence} — reason: {ttTimeline.fork.reason}
                  </p>
                )}
                {ttTimeline.cause && <p style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", margin: 0 }}>{ttTimeline.cause}</p>}
                {ttRows.length === 0 ? (
                  <p style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", margin: 0 }} data-testid="tt-empty">No durable event positions are recorded for this Run yet — an honest empty, not an invented timeline.</p>
                ) : (
                  <ol aria-label="Lineage timeline keyed by event sequence" data-testid="tt-timeline" style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 2 }}>
                    {ttRows.map((row, index) => row.kind === "epoch" ? (
                      <li key={`epoch-${row.sequence}`} data-testid="tt-row" data-sequence={row.sequence} style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "baseline", borderBottom: "1px solid var(--rule)", padding: "3px 0" }}>
                        <button type="button" onClick={() => void stepTo(row.sequence)} aria-current={ttSelected === row.sequence ? "true" : undefined} aria-label={`Inspect event sequence ${row.sequence}`} style={{ fontFamily: "var(--mono)", fontSize: 12, fontWeight: ttSelected === row.sequence ? 700 : 400, padding: "2px 8px", borderRadius: 6, border: "1px solid var(--rule)", cursor: "pointer" }}>seq {row.sequence}</button>
                        <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)" }}>{row.epoch.state_hash.slice(0, 12)}…</span>
                        {row.epoch.recorded_at && <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)" }}>{row.epoch.recorded_at}</span>}
                        {row.epoch.commit_sequence !== null && <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)" }}>commit {row.epoch.commit_sequence}</span>}
                      </li>
                    ) : (
                      <li key={`fence-${row.decision.node_id}-${row.decision.answered_at ?? index}`} data-testid="tt-fence-row" data-fence-decision={row.decision.decision} style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "baseline", borderBottom: "1px solid var(--rule)", padding: "3px 0", background: "var(--paper, transparent)" }}>
                        <span style={{ fontFamily: "var(--mono)", fontSize: 12, fontWeight: 600 }} data-testid="tt-fence-decision">fence {row.decision.decision}</span>
                        <span style={{ fontFamily: "var(--mono)", fontSize: 12 }}>node {row.decision.node_id}</span>
                        <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)" }}>{row.decision.answered_at ?? "answer time not disclosed"}</span>
                        {row.decision.rubric_id && <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)" }}>rubric {row.decision.rubric_id} @ r{row.decision.rubric_revision ?? "?"}</span>}
                        {row.sequence !== null && <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)" }}>answered against seq {row.sequence}</span>}
                      </li>
                    ))}
                  </ol>
                )}

                {ttInspectStatus !== "idle" && (
                  <div data-testid="tt-inspection" style={{ border: "1px solid var(--rule)", borderRadius: 6, padding: "8px 10px", display: "grid", gap: 4 }}>
                    <span style={{ fontFamily: "var(--hand)", fontSize: 13, fontWeight: 600 }}>Inspect at sequence {ttSelected} (inspect-only)</span>
                    {ttInspectStatus === "loading" && <span style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)" }}>Reading the durable state at this position…</span>}
                    {ttInspectStatus === "unavailable" && <span role="alert" style={{ fontFamily: "var(--hand)", fontSize: 12 }} data-testid="tt-inspection-unavailable">{ttInspectCause}</span>}
                    {ttInspectStatus === "ready" && ttInspection && (
                      <>
                        <span style={{ fontFamily: "var(--mono)", fontSize: 12 }} data-testid="tt-inspection-identity">
                          {ttInspection.goal_context ? `goal ${ttInspection.goal_context.goal_id} @ r${ttInspection.goal_context.goal_revision} (admission binding)` : "no Goal binding disclosed"}
                          {ttInspection.eval_identity ? ` · eval applied goal ${ttInspection.eval_identity.goal_id} @ r${ttInspection.eval_identity.goal_revision}, rubric ${ttInspection.eval_identity.rubric_id} @ r${ttInspection.eval_identity.rubric_revision}` : " · no eval recorded at or before this position"}
                        </span>
                        <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)" }}>state {ttInspection.state_hash.slice(0, 12)}… · {ttInspection.event_count} events in the inclusive slice{ttInspection.recorded_at ? ` · recorded ${ttInspection.recorded_at}` : ""}</span>
                        {ttInspection.scores.length > 0 ? (
                          <ul aria-label="Eval-on-Run scores recorded at or before this position" data-testid="tt-scores" style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 2 }}>
                            {ttInspection.scores.map((score) => (
                              <li key={score.eval_id} style={{ fontFamily: "var(--mono)", fontSize: 12 }} data-score-dimension={score.dimension_id}>
                                {score.dimension_id} · {score.raw_score} · {score.passed ? "passed" : "failed"} · rubric {score.rubric_id} @ r{score.rubric_revision} · attempt {score.attempt_id}
                              </li>
                            ))}
                          </ul>
                        ) : (
                          <span style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)" }}>No eval-on-Run score was recorded at or before this position.</span>
                        )}
                        {ttInspection.artifact_refs.length > 0 ? (
                          <ul aria-label="Artifact refs in the durable blackboard at this position" data-testid="tt-artifact-refs" style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 2 }}>
                            {ttInspection.artifact_refs.map((ref) => (
                              <li key={ref.key} style={{ fontFamily: "var(--mono)", fontSize: 12 }}>{ref.key}{ref.artifact_id ? ` · ${ref.artifact_id}` : ""}</li>
                            ))}
                          </ul>
                        ) : (
                          <span style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)" }}>No durable artifact record in the blackboard at this position.</span>
                        )}
                        {ttInspection.fence_decisions.length > 0 && (
                          <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)" }} data-testid="tt-inspection-fences">fence decisions carried by this state: {ttInspection.fence_decisions.map((decision) => `${decision.decision}@${decision.node_id}`).join(", ")}</span>
                        )}
                      </>
                    )}
                  </div>
                )}

                <div style={{ display: "grid", gap: 4, borderTop: "1px solid var(--rule)", paddingTop: 6 }}>
                  <label htmlFor="tt-fork-reason" style={{ fontFamily: "var(--hand)", fontSize: 12 }}>Fork reason (required — recorded on the child Run)
                    <textarea id="tt-fork-reason" aria-label="Fork reason" value={forkReason} onChange={(event) => setForkReason(event.target.value)} rows={2} style={{ width: "100%", boxSizing: "border-box", padding: "8px 10px", borderRadius: 8, border: "1px solid var(--rule)", fontFamily: "var(--hand)", fontSize: 13, resize: "vertical", marginTop: 4, display: "block" }} />
                  </label>
                  <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                    <button type="button" data-testid="tt-fork-button" disabled={ttSelected === null || forkBusy || !forkReasonPayload(forkReason)} onClick={() => void forkAtSelected()} style={{ padding: "7px 14px", borderRadius: 8, border: "1px solid var(--rule)", cursor: ttSelected !== null && !forkBusy && forkReasonPayload(forkReason) ? "pointer" : "not-allowed" }}>
                      {forkBusy ? "Forking…" : ttSelected !== null ? `Fork at sequence ${ttSelected}` : "Fork (select a sequence first)"}
                    </button>
                    <span style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)" }}>{ttSelected === null ? "Select an event sequence above to inspect it and enable the fork." : "The fork creates a queued child Run; the source history stays visible and unchanged."}</span>
                  </div>
                  {forkResult && <p role="status" aria-live="polite" style={{ fontFamily: "var(--hand)", fontSize: 12, margin: 0 }} data-testid="tt-fork-result">{forkResult}</p>}
                  {forkedChild && (
                    <button type="button" data-testid="tt-open-child" onClick={() => setSearchParams((prev) => { const next = new URLSearchParams(prev); next.set("run", forkedChild); return next; })} style={{ padding: "6px 12px", borderRadius: 8, border: "1px solid var(--rule)", cursor: "pointer", justifySelf: "start" }}>
                      Open child Run {forkedChild}
                    </button>
                  )}
                </div>
              </div>
            )}
          </section>

          <section aria-labelledby="pack-viewer-title" data-testid="loop-pack-viewer">
            <h3 id="pack-viewer-title" style={{ fontFamily: "var(--hand)", fontSize: 14, margin: "0 0 6px" }}>Pack artifact</h3>
            {!artifactView ? (
              <p style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", margin: 0 }} data-testid="pack-viewer-empty">No judged artifact has been disclosed on this Run yet — an honest empty, not a spinner. Missing Canvas or un-reached execute work is exactly this.</p>
            ) : artifactView.kind === "unknown" ? (
              <p role="alert" style={{ fontFamily: "var(--hand)", fontSize: 12, margin: 0 }} data-testid="pack-viewer-fail-closed">{artifactView.cause}</p>
            ) : artifactView.kind === "malformed" ? (
              <p role="alert" style={{ fontFamily: "var(--hand)", fontSize: 12, margin: 0 }} data-testid="pack-viewer-fail-closed">{artifactView.cause}</p>
            ) : (
              <div style={{ display: "grid", gap: 6 }} data-testid={`pack-viewer-${artifactView.kind}`}>
                {artifactView.kind === "product_spec" && (
                  <>
                    <span style={{ fontFamily: "var(--hand)", fontSize: 13, fontWeight: 600 }}>Product spec</span>
                    <span style={{ fontFamily: "var(--hand)", fontSize: 12 }}>Job: {artifactView.job}</span>
                    <span style={{ fontFamily: "var(--mono)", fontSize: 12 }}>Metrics: {artifactView.metrics.join(" · ")}</span>
                    <span style={{ fontFamily: "var(--mono)", fontSize: 12 }}>Surfaces: {artifactView.surfaces.join(" · ")}</span>
                    <span style={{ fontFamily: "var(--mono)", fontSize: 12 }}>Non-goals: {artifactView.nonGoals.join(" · ")}</span>
                    {artifactView.claims.length > 0 && (
                      <ul aria-label="Claims and their evidence" style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 2 }}>
                        {artifactView.claims.map((claim) => (
                          <li key={claim.text} style={{ fontFamily: "var(--hand)", fontSize: 12 }}>{claim.text} — {claim.evidence ? `evidenced by ${claim.evidence}` : "no evidence cited"}</li>
                        ))}
                      </ul>
                    )}
                  </>
                )}
                {artifactView.kind === "game_loop" && (
                  <>
                    <span style={{ fontFamily: "var(--hand)", fontSize: 13, fontWeight: 600 }}>Game loop</span>
                    <span style={{ fontFamily: "var(--hand)", fontSize: 12 }}>Verb: {artifactView.verb}</span>
                    <span style={{ fontFamily: "var(--hand)", fontSize: 12 }}>Loop: {artifactView.loop}</span>
                    <span style={{ fontFamily: "var(--hand)", fontSize: 12 }}>Session: {artifactView.session}</span>
                    <span style={{ fontFamily: "var(--hand)", fontSize: 12 }}>Fail: {artifactView.fail}</span>
                    <span style={{ fontFamily: "var(--mono)", fontSize: 12 }}>Feel: {artifactView.feel.join(" · ")}</span>
                  </>
                )}
                {artifactView.kind === "book_pages" && (
                  <>
                    <span style={{ fontFamily: "var(--hand)", fontSize: 13, fontWeight: 600 }}>Book pages</span>
                    <ol aria-label="Ordered book spreads" style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 8 }}>
                      {artifactView.spreads.map((spread) => (
                        <li key={spread.n} style={{ border: "1px solid var(--rule)", borderRadius: 6, padding: "8px 10px" }}>
                          <span style={{ fontFamily: "var(--mono)", fontSize: 12 }}>spread {spread.n}{spread.turn ? " · page-turn beat" : ""}</span>
                          <p style={{ fontFamily: "var(--hand)", fontSize: 12, margin: "4px 0" }}>{spread.text}</p>
                          {/* #768: spread art renders through the shared
                              sanitized visual boundary, never a raw sink. */}
                          <SanitizedVisualArtifact markup={spread.art} aria-label={`Art for spread ${spread.n}`} style={{ border: "1px solid var(--rule)", borderRadius: 6, padding: 8, minHeight: 24 }} />
                        </li>
                      ))}
                    </ol>
                  </>
                )}
                {!packKinds.has(artifactView.kind) && <span style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)" }}>This kind is not in the listed packs' declared artifact kinds.</span>}
              </div>
            )}
          </section>
        </>
      )}
    </section>
  );
}
