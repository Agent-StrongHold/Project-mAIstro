// Worksurface host (#2806 AC1, D1) — named views over one composition host.
//
// A host (Workspace Home, or one canonical Project) shows a tab strip of
// named views — Home / Know / Do / Make for a new host, then whatever the
// user adds, renames, reorders or deletes — and renders the selected view
// with the shared CompositionRenderer. Everything here projects the backend's
// answer (`routes/worksurfaces.py`): the view list, each view's regions and
// revision, and whether the caller's copy is personal or the shared baseline.
// Nothing is inferred client-side; every control sends the revision it saw
// and adopts the snapshot the backend returns, or says what failed and
// re-reads.
//
// Layouts are personal by default: every write lands in the caller's own
// layer. "Publish as shared" is the one baseline write, and it goes through
// the elevation affordance for `workspaces.write`.

import { useCallback, useEffect, useMemo, useState, type FormEvent, type KeyboardEvent } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, apiGet, apiPost } from "../lib/api";
import type { HomeDismissResult, HomeProjectionSection, HomeProjections, HomeRegion } from "../lib/home";
import { dismissPath, dismissTargetFor, projectionsPath } from "../lib/home";
import type { CompositionScope } from "../lib/composition";
import { ADDABLE_MODULES } from "../lib/composition";
import type { WorksurfaceSnapshot, WorksurfaceView } from "../lib/worksurfaces";
import { PUBLISH_PERMISSION, viewPath, viewRegionControlPath, viewsPath } from "../lib/worksurfaces";
import { useAuthorization } from "../context/AuthorizationContext";
import { useAuthorizedAction } from "./Elevation";
import { CompositionRenderer } from "./CompositionRenderer";
import { Card, EmptyState, LoadingSpinner, useToast } from "./shared";

const SECTION_KINDS = ["goals", "backlog", "runs", "chat", "design", "attention"];

const smallButton = {
  fontFamily: "var(--font-mono)",
  fontSize: "var(--text-xs)",
  padding: "2px 8px",
} as const;

function tabStyle(selected: boolean) {
  return {
    fontFamily: "var(--font-body)",
    fontSize: "var(--text-sm)",
    padding: "4px 12px",
    borderRadius: "var(--radius-pill)",
    border: "1px solid var(--border-soft)",
    background: selected ? "var(--accent)" : "transparent",
    color: selected ? "var(--accent-on)" : "var(--fg-2)",
    cursor: "pointer",
  } as const;
}

export function WorksurfaceHost({ scope: scopeProp, testId }: { scope: CompositionScope; testId?: string }) {
  // Keyed on the host identity, not the caller's object, so a parent that
  // rebuilds the scope each render does not re-trigger the load.
  const { host, workspaceId, projectId } = scopeProp;
  const scope = useMemo<CompositionScope>(
    () => ({ host, workspaceId, projectId }),
    [host, workspaceId, projectId],
  );
  const toast = useToast();
  const navigate = useNavigate();
  const authorization = useAuthorization();
  const authorizedAction = useAuthorizedAction();
  const canPublish =
    authorization.can(PUBLISH_PERMISSION) || authorization.canElevate(PUBLISH_PERMISSION);

  const [snapshot, setSnapshot] = useState<WorksurfaceSnapshot | null>(null);
  const [sections, setSections] = useState<HomeProjectionSection[]>([]);
  // Home only: the backend's own dismissal counts ("Not this"), keyed by item.
  const [dismissed, setDismissed] = useState<Record<string, number>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [configuringId, setConfiguringId] = useState<string | null>(null);
  const [addModule, setAddModule] = useState<string>("note");
  const [newTitle, setNewTitle] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [views, projections] = await Promise.all([
        apiGet<WorksurfaceSnapshot>(viewsPath(scope)),
        apiGet<HomeProjections>(projectionsPath(scope.workspaceId)).catch(() => null),
      ]);
      setSnapshot(views);
      setDismissed(projections?.dismissed ?? {});
      // A projection read that failed is shown as unavailable, never as empty.
      setSections(
        projections?.sections ??
          SECTION_KINDS.map((kind) => ({
            kind,
            status: "unavailable" as const,
            items: [],
            reason: "Couldn't load this projection.",
          })),
      );
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't load this surface's views.");
    } finally {
      setLoading(false);
    }
  }, [scope]);

  useEffect(() => {
    const first = setTimeout(() => void load(), 0);
    return () => clearTimeout(first);
  }, [load]);

  const views = useMemo(() => snapshot?.views ?? [], [snapshot]);
  const selected: WorksurfaceView | null =
    views.find((v) => v.id === selectedId) ?? views[0] ?? null;
  const regions = useMemo(() => {
    const list = selected?.regions ?? [];
    return [...list].sort((a, b) => a.position - b.position || a.id.localeCompare(b.id));
  }, [selected]);

  /** One write: send it, adopt the returned snapshot, or say what failed and re-read. */
  const write = useCallback(
    async (label: string, key: string, send: () => Promise<WorksurfaceSnapshot>) => {
      setBusy(key);
      try {
        const next = await send();
        setSnapshot(next);
        return next;
      } catch (e) {
        toast(e instanceof ApiError ? e.message : `Couldn't ${label}.`, "error");
        await load();
        return null;
      } finally {
        setBusy(null);
      }
    },
    [toast, load],
  );

  if (loading && !snapshot) {
    return (
      <div aria-busy="true" aria-label="Loading views" data-testid="worksurface-loading">
        <LoadingSpinner />
      </div>
    );
  }
  if (error || !snapshot || !selected) {
    return (
      <Card>
        <p style={{ margin: 0, color: "var(--danger)" }} data-testid="worksurface-error">
          {error ?? "This surface has no views."}
        </p>
        <button type="button" onClick={() => void load()} style={{ marginTop: 8 }}>
          Retry
        </button>
      </Card>
    );
  }

  const index = views.findIndex((v) => v.id === selected.id);
  const viewScope: CompositionScope = { ...scope, viewId: selected.id };
  const revision = selected.revision;

  const control = (region: HomeRegion, name: string, body: Record<string, unknown>, label: string) =>
    void write(label, region.id, () =>
      apiPost<WorksurfaceSnapshot>(viewRegionControlPath(scope, selected.id, region.id, name), {
        ...body,
        expectedRevision: revision,
      }),
    );

  const reorder = (from: number, to: number) => {
    const ids = views.map((v) => v.id);
    const [moved] = ids.splice(from, 1);
    ids.splice(to, 0, moved);
    void write("reorder the views", "views", () =>
      apiPost<WorksurfaceSnapshot>(`${viewsPath(scope)}/order`, {
        viewIds: ids,
        expectedRevision: snapshot.revision,
      }),
    );
  };

  const onTabKey = (e: KeyboardEvent<HTMLButtonElement>, at: number) => {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    e.preventDefault();
    const next = views[(at + (e.key === "ArrowRight" ? 1 : views.length - 1)) % views.length];
    setSelectedId(next.id);
    setConfiguringId(null);
  };

  const onAddView = async (e: FormEvent) => {
    e.preventDefault();
    const title = (newTitle ?? "").trim();
    if (!title) return;
    const next = await write("add the view", "views", () =>
      apiPost<WorksurfaceSnapshot>(viewsPath(scope), { title, expectedRevision: snapshot.revision }),
    );
    if (next) {
      setNewTitle(null);
      const created = next.views.find((v) => !views.some((old) => old.id === v.id));
      if (created) setSelectedId(created.id);
    }
  };

  const onRename = async (e: FormEvent) => {
    e.preventDefault();
    const title = (renameDraft ?? "").trim();
    if (!title) return;
    const next = await write("rename the view", "views", () =>
      apiPost<WorksurfaceSnapshot>(viewPath(scope, selected.id, "rename"), {
        title,
        expectedRevision: snapshot.revision,
      }),
    );
    if (next) setRenameDraft(null);
  };

  const onDelete = () => {
    void write("delete the view", "views", () =>
      apiPost<WorksurfaceSnapshot>(viewPath(scope, selected.id, "delete"), {
        expectedRevision: snapshot.revision,
      }),
    ).then((next) => {
      if (next) setSelectedId(null);
    });
  };

  const onReset = () => {
    void write("reset the view", "views", () =>
      apiPost<WorksurfaceSnapshot>(viewPath(scope, selected.id, "reset"), {
        expectedRevision: snapshot.revision,
      }),
    );
  };

  const onPublish = () => {
    void write("publish the shared layout", "views", () =>
      authorizedAction(PUBLISH_PERMISSION, () =>
        apiPost<WorksurfaceSnapshot>(`${viewsPath(scope)}/publish`, {
          expectedRevision: snapshot.baselineRevision,
        }),
      ),
    ).then((next) => {
      if (next) toast("Published as the shared layout", "ok");
    });
  };

  const onAddWidget = () => {
    void write("add the widget", "new", () =>
      apiPost<WorksurfaceSnapshot>(viewPath(scope, selected.id, "regions"), {
        module: addModule,
        expectedRevision: revision,
      }),
    );
  };

  const hiddenKeys = Object.keys(dismissed).sort();

  /** "Not this" on an Agent pick: record a dismissal for the one canonical
   * item behind the region and adopt the backend's returned count. */
  const onDismiss = (region: HomeRegion) => {
    const target = dismissTargetFor(region);
    if (scope.host !== "home" || !target) return;
    setBusy(region.id);
    apiPost<HomeDismissResult>(dismissPath(scope.workspaceId), {
      itemType: target.itemType,
      itemId: target.itemId,
    })
      .then((result) => {
        setDismissed((prev) => ({ ...prev, [result.key]: result.dismissed }));
        toast("Recorded for everyone in this Workspace.", "ok");
      })
      .catch((e) => {
        toast(e instanceof ApiError ? e.message : "Couldn't record that.", "error");
      })
      .finally(() => setBusy(null));
  };

  const onOpen = (href: string) => {
    if (href.startsWith("/")) navigate(href);
    else window.location.assign(href);
  };

  const viewsBusy = busy === "views";

  return (
    <section data-testid={testId ?? "worksurface-host"} aria-label="Worksurface views">
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: "var(--space-2)",
          flexWrap: "wrap",
          margin: "0 0 var(--space-3)",
        }}
      >
        <div role="tablist" aria-label="Views" style={{ display: "flex", gap: "var(--space-1)", flexWrap: "wrap" }}>
          {views.map((view, at) => (
            <button
              key={view.id}
              type="button"
              role="tab"
              id={`worksurface-tab-${view.id}`}
              aria-selected={view.id === selected.id}
              aria-controls="worksurface-panel"
              tabIndex={view.id === selected.id ? 0 : -1}
              data-view-id={view.id}
              style={tabStyle(view.id === selected.id)}
              onKeyDown={(e) => onTabKey(e, at)}
              onClick={() => {
                setSelectedId(view.id);
                setConfiguringId(null);
                setRenameDraft(null);
              }}
            >
              {view.title}
            </button>
          ))}
        </div>
        {newTitle === null ? (
          <button
            type="button"
            style={smallButton}
            disabled={viewsBusy}
            aria-label="Add a view"
            data-testid="worksurface-add-view"
            onClick={() => setNewTitle("")}
          >
            + View
          </button>
        ) : (
          <form onSubmit={(e) => void onAddView(e)} style={{ display: "flex", gap: "var(--space-1)" }}>
            <input
              value={newTitle}
              maxLength={64}
              onChange={(e) => setNewTitle(e.target.value)}
              placeholder="View name"
              aria-label="New view name"
              style={{ fontSize: "var(--text-sm)" }}
            />
            <button type="submit" style={smallButton} disabled={viewsBusy || !newTitle.trim()}>
              Add
            </button>
            <button type="button" style={smallButton} aria-label="Cancel new view" onClick={() => setNewTitle(null)}>
              Cancel
            </button>
          </form>
        )}
        {canPublish && (
          <button
            type="button"
            style={{ ...smallButton, marginLeft: "auto" }}
            disabled={viewsBusy}
            data-testid="worksurface-publish"
            title="Make your views the shared layout members start from"
            onClick={onPublish}
          >
            Publish as shared
          </button>
        )}
      </div>

      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: "var(--space-2)",
          flexWrap: "wrap",
          margin: "0 0 var(--space-3)",
          fontSize: "var(--text-xs)",
          color: "var(--muted)",
        }}
      >
        {renameDraft === null ? (
          <>
            <span data-testid="worksurface-layer">
              {selected.personalOnly
                ? "Only you have this view."
                : selected.personalized
                  ? "Your personal version of a shared view."
                  : "Shared view — your changes stay personal until you publish."}
            </span>
            <button
              type="button"
              style={smallButton}
              disabled={viewsBusy}
              aria-label={`Rename ${selected.title}`}
              onClick={() => setRenameDraft(selected.title)}
            >
              Rename
            </button>
            <button
              type="button"
              style={smallButton}
              disabled={viewsBusy || index <= 0}
              aria-label={`Move ${selected.title} left`}
              onClick={() => reorder(index, index - 1)}
            >
              ←
            </button>
            <button
              type="button"
              style={smallButton}
              disabled={viewsBusy || index >= views.length - 1}
              aria-label={`Move ${selected.title} right`}
              onClick={() => reorder(index, index + 1)}
            >
              →
            </button>
            {!selected.isDefault && (
              <button
                type="button"
                style={smallButton}
                disabled={viewsBusy}
                aria-label={`Delete ${selected.title}`}
                onClick={onDelete}
              >
                Delete
              </button>
            )}
            {selected.personalized && !selected.personalOnly && (
              <button
                type="button"
                style={smallButton}
                disabled={viewsBusy}
                aria-label={`Reset ${selected.title} to the shared version`}
                onClick={onReset}
              >
                Reset to shared
              </button>
            )}
          </>
        ) : (
          <form onSubmit={(e) => void onRename(e)} style={{ display: "flex", gap: "var(--space-1)" }}>
            <input
              value={renameDraft}
              maxLength={64}
              onChange={(e) => setRenameDraft(e.target.value)}
              aria-label="View name"
              style={{ fontSize: "var(--text-sm)" }}
            />
            <button type="submit" style={smallButton} disabled={viewsBusy || !renameDraft.trim()}>
              Save
            </button>
            <button type="button" style={smallButton} aria-label="Cancel rename" onClick={() => setRenameDraft(null)}>
              Cancel
            </button>
          </form>
        )}
        <span style={{ marginLeft: "auto", display: "flex", gap: "var(--space-1)", alignItems: "center" }}>
          <label
            htmlFor="worksurface-add-module"
            style={{ display: "flex", gap: "var(--space-1)", alignItems: "center" }}
          >
            Add widget
            <select
              id="worksurface-add-module"
              aria-label="Add widget module"
              value={addModule}
              onChange={(e) => setAddModule(e.target.value)}
              style={{ fontFamily: "var(--font-mono)", fontSize: "var(--text-xs)" }}
            >
              {ADDABLE_MODULES.map((m) => (
                <option key={m.module_id} value={m.module_id}>
                  {m.label}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            style={smallButton}
            disabled={busy !== null}
            data-testid="home-add-widget"
            aria-label="Add widget"
            onClick={onAddWidget}
          >
            Add
          </button>
        </span>
      </div>

      <div role="tabpanel" id="worksurface-panel" aria-labelledby={`worksurface-tab-${selected.id}`}>
        <CompositionRenderer
          key={selected.id}
          scope={viewScope}
          regions={regions}
          sections={sections}
          busyId={busy}
          configuringId={configuringId}
          onTogglePin={(region) => control(region, "pin", { pinned: !region.pinned }, "update the pin")}
          onConfigure={(region) => setConfiguringId(region.id)}
          onConfigureSave={(region, config) => {
            setConfiguringId(null);
            control(region, "configure", { config }, "save the configuration");
          }}
          onConfigureCancel={() => setConfiguringId(null)}
          onMove={(region, position) => control(region, "move", { position }, "move the widget")}
          onResize={(region, size) => control(region, "resize", { size }, "resize the widget")}
          onRemove={(region) => control(region, "remove", {}, "remove the widget")}
          onOpen={onOpen}
          dismissed={scope.host === "home" ? dismissed : undefined}
          onDismiss={scope.host === "home" ? onDismiss : undefined}
        />
        {scope.host === "home" && hiddenKeys.length > 0 && (
          <details style={{ marginTop: 12, fontSize: 12, color: "var(--pencil)" }} data-testid="home-hidden">
            <summary style={{ cursor: "pointer" }}>
              {hiddenKeys.length === 1
                ? "1 item was marked \"Not this\""
                : `${hiddenKeys.length} items were marked "Not this"`}{" "}
              — recorded for everyone in this Workspace; the agent does not read it yet
            </summary>
            <ul style={{ margin: "6px 0 0", paddingLeft: 18, fontFamily: "var(--mono)" }}>
              {hiddenKeys.map((key) => (
                <li key={key}>
                  {key} · {dismissed[key]}×
                </li>
              ))}
            </ul>
          </details>
        )}
        {regions.length === 0 && (
          <EmptyState
            title={`An empty ${selected.title} view`}
            action="Add a widget above. The agent cannot arrange this space yet."
          />
        )}
      </div>
    </section>
  );
}
