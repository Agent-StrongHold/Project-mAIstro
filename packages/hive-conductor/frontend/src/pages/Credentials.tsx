import { useCallback, useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost, apiPut } from "../lib/api";
import { AuthorizationNotice } from "../components/Authorization";
import { LlmProviders } from "../components/LlmProviders";
import { useAuthorizedAction } from "../components/Elevation";
import { useAuthorization } from "../context/AuthorizationContext";
import { PageHeader, SecretField } from "../components/shared";

// frontend-typed-client: allow pre-existing banked local type (was :6); line shifted by the #2283 authorization import lines above.
type ConfigField = {
  name: string;
  label: string;
  placeholder: string;
  required: boolean;
};

// frontend-typed-client: allow pre-existing banked local type (was :13); line shifted by the #2283 authorization import lines above.
type CredentialRow = {
  id: string;
  label: string;
  description: string;
  help_url: string;
  placeholder: string;
  configured: boolean;
  enabled: boolean;
  updated_at?: string | null;
  config_fields?: ConfigField[];
  config_values?: Record<string, string>;
};

/**
 * Non-secret configuration saved before the first key. `configured` names the
 * vault secret only, but the backend deletes a generic-gateway draft's config
 * too (`DELETE` removes secret and metadata), so a config-only draft must stay
 * deletable — otherwise a saved-but-keyless endpoint can only be removed by
 * hand.
 */
function hasDraftConfig(row: CredentialRow): boolean {
  return row.id === "openai_compatible" && Object.keys(row.config_values ?? {}).length > 0;
}

export default function Credentials() {
  const [rows, setRows] = useState<CredentialRow[]>([]);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  // task #27: per-provider config drafts (e.g. Airtable base_id).
  // Shape: { providerId: { field_name: value } }
  const [configDrafts, setConfigDrafts] = useState<
    Record<string, Record<string, string>>
  >({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const authorizedAction = useAuthorizedAction();
  const authorization = useAuthorization();
  const credentialPermission = authorization.surfacePermission("credentials") ?? "credentials.write";

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiGet<{ credentials: CredentialRow[] }>("/v1/credentials");
      setRows(data.credentials);
      // Hydrate config drafts from server-persisted config_values
      const init: Record<string, Record<string, string>> = {};
      for (const row of data.credentials) {
        if (row.config_fields?.length) {
          init[row.id] = { ...(row.config_values ?? {}) };
        }
      }
      setConfigDrafts(init);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load credentials");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function save(providerId: string) {
    const secret = drafts[providerId]?.trim();
    if (!secret) return;
    setSaving(providerId);
    setError(null);
    setMessage(null);
    try {
      await authorizedAction("credentials.write", () => apiPut(`/v1/credentials/${providerId}`, { secret }));
      setDrafts((d) => ({ ...d, [providerId]: "" }));
      setMessage(`${providerId} saved securely`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSaving(null);
    }
  }

  async function saveConfig(providerId: string) {
    const config = configDrafts[providerId] ?? {};
    setSaving(providerId);
    setError(null);
    setMessage(null);
    try {
      await authorizedAction("credentials.write", () => apiPut(`/v1/credentials/${providerId}/config`, { config }));
      setMessage(`${providerId} config saved`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSaving(null);
    }
  }

  async function testGateway(providerId: string) {
    const config = configDrafts[providerId] ?? {};
    const secret = drafts[providerId]?.trim();
    setSaving(providerId);
    setError(null);
    setMessage(null);
    try {
      const result = await apiPost<{
        models: string[];
        model_count: number;
      }>(`/v1/credentials/${providerId}/test`, {
        config,
        ...(secret ? { secret } : {}),
      });
      setMessage(`${providerId}: connectivity verified; discovered ${result.model_count} model${result.model_count === 1 ? "" : "s"}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Connectivity test failed");
    } finally {
      setSaving(null);
    }
  }

  async function setEnabled(providerId: string, enabled: boolean) {
    setSaving(providerId);
    setError(null);
    setMessage(null);
    try {
      await apiPut(`/v1/credentials/${providerId}/config`, {
        config: configDrafts[providerId] ?? {},
        enabled,
      });
      setMessage(`${providerId}: ${enabled ? "enabled" : "disabled"}`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not change provider state");
    } finally {
      setSaving(null);
    }
  }

  async function remove(providerId: string) {
    setSaving(providerId);
    setError(null);
    try {
      await authorizedAction("credentials.write", () => apiDelete(`/v1/credentials/${providerId}`));
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delete failed");
    } finally {
      setSaving(null);
    }
  }

  return (
    <div style={{ padding: "20px 24px", maxWidth: 720 }}>
      <PageHeader
        title="Integration credentials"
        subtitle="Encrypted at rest in this container — used by workspace agents and MCP at runtime. Never sent back to the browser."
      />

      <AuthorizationNotice permission={credentialPermission} label="Credential changes" />

      <LlmProviders />

      <div className="card" style={{ marginBottom: 14, padding: 12, borderLeft: "3px solid var(--accent)" }}>
        <div style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)", marginBottom: 6 }}>
          CONTAINER RUNTIME
        </div>
        <div style={{ fontFamily: "var(--hand)", fontSize: 12, lineHeight: 1.4 }}>
          Configure <strong>Jira</strong>, <strong>Confluence</strong>, and <strong>Atlassian Rovo MCP</strong> tokens here
          for headless agent and MCP calls in this sandbox. Launch may also inject{" "}
          <code style={{ fontFamily: "var(--mono)", fontSize: 12 }}>ATLASSIAN_API_TOKEN</code> /{" "}
          <code style={{ fontFamily: "var(--mono)", fontSize: 12 }}>ATLASSIAN_SITE_URL</code> at deploy time.
          Cursor OAuth is optional for local template development only.
        </div>
      </div>

      {error && (
        <div className="card" style={{ borderLeft: "3px solid var(--danger)", marginBottom: 12 }}>
          <div style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--danger)" }}>{error}</div>
        </div>
      )}
      {message && (
        <div className="card" style={{ borderLeft: "3px solid var(--ok)", marginBottom: 12 }}>
          <div style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--ok)" }}>{message}</div>
        </div>
      )}

      {loading ? (
        <div style={{ fontFamily: "var(--hand)", color: "var(--pencil)" }}>Loading…</div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          {rows.map((row) => (
            <article key={row.id} className="card" style={{ padding: 14 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                <div>
                  <div style={{ fontFamily: "var(--hand)", fontSize: 16, fontWeight: 600 }}>{row.label}</div>
                  <div style={{ fontFamily: "var(--hand)", fontSize: 12, color: "var(--pencil)", marginTop: 4 }}>
                    {row.description}
                  </div>
                </div>
                <span
                  className="hex-badge"
                  style={{
                    background: row.configured ? "var(--ok)" : "var(--rule)",
                    color: row.configured ? "var(--paper)" : "var(--pencil)",
                    fontSize: 12,
                  }}
                >
                  {row.configured ? (row.enabled ? "configured" : "disabled") : "missing"}
                </span>
              </div>

              <a
                href={row.help_url}
                target="_blank"
                rel="noopener noreferrer"
                style={{
                  fontFamily: "var(--mono)",
                  fontSize: 12,
                  color: "var(--accent)",
                  marginTop: 8,
                  display: "inline-block",
                }}
              >
                Create or manage token ↗
              </a>

              <div style={{ marginTop: 10, display: "flex", gap: 8, alignItems: "center" }}>
                {/* Named for the integration rather than by a placeholder that
                    disappears on the first keystroke (#375). Whether a token is
                    already configured is described, never shown: the client
                    does not hold the stored value and must not imply it does. */}
                <SecretField
                  label={`${row.label} token`}
                  value={drafts[row.id] ?? ""}
                  onChange={(next) => setDrafts((d) => ({ ...d, [row.id]: next }))}
                  stored={row.configured}
                  storedNote={`A ${row.label} token is already stored. Entering a new one replaces it.`}
                  hint={row.placeholder || undefined}
                  autoComplete="off"
                  style={{ flex: 1 }}
                />
                <button
                  type="button"
                  className="btn btn-accent"
                  disabled={!authorization.can(credentialPermission) || saving === row.id || !drafts[row.id]?.trim()}
                  onClick={() => void save(row.id)}
                  style={{ fontSize: 12 }}
                >
                  {saving === row.id ? "saving…" : "save"}
                </button>
                {row.id === "openai_compatible" && row.configured && (
                  <button
                    type="button"
                    className="btn"
                    /* The toggle issues the same credentials.write PUT as
                       save/delete (#373): without the authority it must sit
                       disabled beside them, not look actionable and 403. */
                    disabled={!authorization.can(credentialPermission) || saving === row.id}
                    onClick={() => void setEnabled(row.id, !row.enabled)}
                    style={{ fontSize: 9 }}
                  >
                    {row.enabled ? "disable" : "enable"}
                  </button>
                )}
                {(row.configured || hasDraftConfig(row)) && (
                  <button
                    type="button"
                    className="btn"
                    disabled={!authorization.can(credentialPermission) || saving === row.id}
                    onClick={() => void remove(row.id)}
                    style={{ fontSize: 12 }}
                  >
                    delete
                  </button>
                )}
              </div>

              {row.config_fields && row.config_fields.length > 0 && (
                <div
                  style={{
                    marginTop: 12,
                    paddingTop: 10,
                    borderTop: "1px dashed var(--rule)",
                  }}
                >
                  <div
                    style={{
                      fontFamily: "var(--mono)",
                      fontSize: 12,
                      color: "var(--pencil)",
                      marginBottom: 6,
                    }}
                  >
                    Provider config (non-secret)
                  </div>
                  {row.config_fields.map((f) => (
                    <div
                      key={f.name}
                      style={{
                        display: "flex",
                        gap: 8,
                        alignItems: "center",
                        marginBottom: 6,
                      }}
                    >
                      {/* `htmlFor`/`id`: the <label> was beside the control, not
                          bound to it, so the field's only name was its
                          placeholder (#375). `required` is on the input too --
                          the red asterisk says so to people who can see it. */}
                      <label
                        htmlFor={`${row.id}-${f.name}`}
                        style={{
                          fontFamily: "var(--hand)",
                          fontSize: 12,
                          minWidth: 110,
                          color: "var(--ink)",
                        }}
                      >
                        {f.label}
                        {f.required && (
                          <span style={{ color: "var(--danger)" }}> *</span>
                        )}
                      </label>
                      <input
                        id={`${row.id}-${f.name}`}
                        required={f.required}
                        className="input-field"
                        type="text"
                        placeholder={f.placeholder}
                        value={
                          configDrafts[row.id]?.[f.name] ??
                          row.config_values?.[f.name] ??
                          ""
                        }
                        onChange={(e) =>
                          setConfigDrafts((cd) => ({
                            ...cd,
                            [row.id]: {
                              ...(cd[row.id] ?? row.config_values ?? {}),
                              [f.name]: e.target.value,
                            },
                          }))
                        }
                        style={{ flex: 1 }}
                      />
                    </div>
                  ))}
                  <button
                    type="button"
                    className="btn"
                    disabled={!authorization.can(credentialPermission) || saving === row.id}
                    onClick={() => void saveConfig(row.id)}
                    style={{ fontSize: 12, marginTop: 4 }}
                  >
                    {saving === row.id ? "saving…" : "save config"}
                  </button>
                  {row.id === "openai_compatible" && (
                    <button
                      type="button"
                      className="btn btn-accent"
                      /* POST /v1/credentials/{id}/test is a credentials.write
                         op (#373): the probe button is gated like every other
                         write control on the page, or an unauthorized user
                         gets a primary-looking button that can only 403. */
                      disabled={!authorization.can(credentialPermission) || saving === row.id}
                      onClick={() => void testGateway(row.id)}
                      style={{ fontSize: 9, marginTop: 4, marginLeft: 6 }}
                    >
                      test & discover models
                    </button>
                  )}
                </div>
              )}
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
