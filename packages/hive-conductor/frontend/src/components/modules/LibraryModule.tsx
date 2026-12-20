/** Phase 2 Composable Workshop Module — Library (`library`, Slice 2G).
 *
 * Surfaces:
 *   1. Opt-in Persona Starter Packs (`Engineering`, `Ops / Reliability`, `Minimal`,
 *      plus domain packs) — OFF by default, editable, removable, and soft-dependency safe.
 *   2. Read-only `ModelPack` trust tiers (`verified` vs `inferred`).
 *   3. `PackRefinery` shadow-agreement % and cutover readiness (`ShadowRecorder`).
 *   4. Post-promotion activation proof lifecycle (`criteria-pending`,
 *      `activated-unproven`, `verified`, `not-declared`).
 */

import type { AssistPreferences } from "../../lib/assist";
import { assistText } from "../../lib/assist";
import {
  TEMPLATE_PACKS,
  installTemplatePack,
  uninstallTemplatePack,
} from "../../lib/homeSpaces";
import type { LibraryModuleProps } from "../../lib/workshopModules";
import { evaluateSoftDependencies } from "../../lib/workshopModules";
import type { PromotionActivationStatusLabel } from "../../lib/workshopStream";
import { useAssist, useHomeSpaces } from "../../hooks/useWorkshopLayers";
import { ActorBadge, TierBadge, WaitAge } from "../views/PresentationPrimitives";

function assertNeverActivationStatus(status: never): never {
  throw new Error(`Unhandled PromotionActivationStatusLabel: ${String(status)}`);
}

function activationStatusTone(status: PromotionActivationStatusLabel): string {
  switch (status) {
    case "verified":
      return "ws-mod-pill-ok";
    case "activated-unproven":
      return "ws-mod-pill-warn";
    case "criteria-pending":
      return "ws-mod-pill-accent";
    case "not-declared":
      return "ws-mod-pill-neutral";
    default:
      return assertNeverActivationStatus(status);
  }
}

export function LibraryModule({
  workspaceId,
  assist,
  libraryStatus = null,
  installedPackIds,
  onInstallPack,
  onUninstallPack,
  mountedModules,
}: LibraryModuleProps) {
  const hookAssist = useAssist();
  const resolvedAssist: AssistPreferences = assist ?? hookAssist;
  const homeSpaces = useHomeSpaces();
  const installedSet = new Set(installedPackIds ?? homeSpaces.installedPacks);

  const softDeps = evaluateSoftDependencies("library", mountedModules ?? []);

  const modelPacks = libraryStatus?.model_packs ?? [];
  const shadowRows = libraryStatus?.shadow_agreement ?? [];
  const promotions = libraryStatus?.promotions ?? [];

  function handleInstall(packId: string) {
    if (onInstallPack) {
      onInstallPack(packId);
    } else {
      installTemplatePack(packId);
    }
  }

  function handleUninstall(packId: string) {
    if (onUninstallPack) {
      onUninstallPack(packId);
    } else {
      uninstallTemplatePack(packId);
    }
  }

  return (
    <section
      className="ws-mod-panel"
      aria-label={assistText("Library", "Packs & Add-ons", resolvedAssist)}
      data-module-id="library"
      data-workspace-id={workspaceId ?? undefined}
      data-standalone={softDeps.mode === "standalone" ? "true" : "false"}
      data-testid="module-library"
    >
      <header className="ws-mod-header">
        <div className="ws-mod-title-block">
          <h2 className="ws-mod-title">
            {assistText("Workshop Library", "Packs & Add-ons", resolvedAssist)}
          </h2>
          <p className="ws-mod-subtitle">
            Opt-in Persona Starter Packs, ModelPack trust tiers, PackRefinery shadow stats &amp;
            activation proof
          </p>
        </div>
        <div className="ws-meta-row">
          <ActorBadge actor="system" assist={resolvedAssist} />
          <TierBadge tier="acts_alone" assist={resolvedAssist} />
          <WaitAge sinceIso={libraryStatus?.computed_at ?? null} />
          <span className="ws-origin-stamp ws-mod-origin" data-origin="workshop.library">
            workshop.library
          </span>
        </div>
      </header>

      {/* 1. Opt-in Persona Starter Packs */}
      <div className="ws-mod-subblock" data-testid="library-persona-packs">
        <h3 className="ws-mod-section-heading">
          Persona Starter Packs (opt-in · off by default)
        </h3>
        <div className="ws-mod-grid">
          {TEMPLATE_PACKS.map((pack) => {
            const installed = installedSet.has(pack.id);
            return (
              <article
                key={pack.id}
                className="ws-card ws-mod-card"
                data-pack-id={pack.id}
                data-installed={installed ? "true" : "false"}
              >
                <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                  <h4 className="ws-mod-card-title">{pack.name}</h4>
                  <span className="ws-mod-pill ws-mod-pill-neutral">{pack.category}</span>
                </div>
                <p className="ws-mod-body-copy">{pack.description}</p>
                <div className="ws-meta-row">
                  <span className="ws-mod-subtitle">
                    Spaces: {pack.spaces.map((s) => s.name).join(" · ")}
                  </span>
                </div>
                {(pack.modules?.length ?? 0) > 0 && (
                  <div className="ws-meta-row">
                    {(pack.modules ?? []).map((m) => (
                      <span key={m} className="ws-mod-pill ws-mod-pill-accent">
                        {m}
                      </span>
                    ))}
                  </div>
                )}
                {(pack.coreWidgets?.length ?? 0) > 0 && (
                  <div className="ws-meta-row">
                    {(pack.coreWidgets ?? []).map((w) => (
                      <span key={w} className="ws-mod-pill ws-mod-pill-neutral">
                        {w}
                      </span>
                    ))}
                  </div>
                )}
                {pack.recommendedLookId && (
                  <span className="ws-mod-subtitle">
                    Colour Look hook: {pack.recommendedLookId}
                  </span>
                )}
                <div className="ws-actions-row">
                  {installed ? (
                    <button
                      type="button"
                      className="ws-btn ws-btn-danger"
                      onClick={() => handleUninstall(pack.id)}
                    >
                      Remove Pack
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="ws-btn ws-btn-primary"
                      onClick={() => handleInstall(pack.id)}
                    >
                      Install Pack
                    </button>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      </div>

      {/* 2. ModelPack Trust Tiers */}
      <div className="ws-mod-subblock" data-testid="library-model-packs">
        <h3 className="ws-mod-section-heading">ModelPack Trust Tiers ({modelPacks.length})</h3>
        {modelPacks.length === 0 ? (
          <p className="ws-mod-empty-copy">No ModelPack governance entries loaded yet.</p>
        ) : (
          <div className="ws-mod-lane-list">
            {modelPacks.map((pack) => (
              <div key={pack.pack_id} className="ws-mod-lane-row" data-trust-tier={pack.trust_tier}>
                <strong>{pack.name}</strong>
                <span className="ws-mod-mono">{pack.pack_id}</span>
                <span
                  className={`ws-mod-pill ${pack.trust_tier === "verified" ? "ws-mod-pill-ok" : "ws-mod-pill-warn"}`}
                >
                  {pack.trust_tier}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 3. PackRefinery Shadow Agreement Stats */}
      <div className="ws-mod-subblock" data-testid="library-shadow-agreement">
        <h3 className="ws-mod-section-heading">
          PackRefinery Shadow Agreement ({shadowRows.length})
        </h3>
        {shadowRows.length === 0 ? (
          <p className="ws-mod-empty-copy">No active shadow-mode comparisons recorded.</p>
        ) : (
          <div className="ws-mod-lane-list">
            {shadowRows.map((row) => (
              <div key={row.point} className="ws-mod-lane-row">
                <span className="ws-mod-mono">{row.point}</span>
                <span
                  className={`ws-mod-pill ${row.ready_for_cutover ? "ws-mod-pill-ok" : "ws-mod-pill-warn"}`}
                >
                  {row.agreement_pct.toFixed(1)}% ({row.agree}/{row.total})
                </span>
                {row.candidate_errors > 0 && (
                  <span className="ws-mod-pill ws-mod-pill-danger">
                    {row.candidate_errors} swallowed errors
                  </span>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 4. Post-Promotion Activation Proof Status */}
      <div className="ws-mod-subblock" data-testid="library-activation-proofs">
        <h3 className="ws-mod-section-heading">
          Post-Promotion Activation Proof ({promotions.length})
        </h3>
        {promotions.length === 0 ? (
          <p className="ws-mod-empty-copy">No promoted records awaiting activation proof.</p>
        ) : (
          <div className="ws-mod-lane-list">
            {promotions.map((promo) => (
              <div
                key={promo.record_id}
                className="ws-mod-lane-row"
                data-activation-status={promo.activation_status}
              >
                <strong>{promo.subject}</strong>
                <span className="ws-mod-mono">v{promo.new_version}</span>
                <span
                  className={`ws-mod-pill ${activationStatusTone(promo.activation_status)}`}
                >
                  {promo.activation_status}
                </span>
                <span className="ws-mod-subtitle">
                  {promo.receipts_count} / {promo.activation_criteria.length} criteria receipts
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
