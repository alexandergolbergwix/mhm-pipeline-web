import {api} from "@/api/client";
import type {LedgerSkip} from "@/api/wikidataStudio";

export type RunJobStatus =
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled";

export type RunJobKind =
  | "extraction"
  | "ner_verify"
  | "wikidata_verify"
  | "rdf_build"
  | "wikidata_studio_build"
  | "wikidata_reference_repair"
  | "wikidata_gila_audit"
  | "wikidata_gila_repair"
  | "wikidata_gila_case_review"
  | "wikidata_upload"
  | "wikidata_publication_ai_review"
  | "wikidata_publication_dry_run"
  | "wikidata_publication_prepare"
  | "wikidata_publication_execution"
  | "hmo_schema_bootstrap"
  | "hmo_coverage"
  | "hmo_item_upload"
  | "hmo_item_verify"
  | "hmo_item_bulk_approve"
  | "hmo_item_build"
  | "hmo_manifest_build"
  | "hmo_manifest_upload"
  | "wikidata_item_bulk_approve"
  | "hmo_rule_verify";

export interface RunJobProgress {
  phase?: string;
  processed?: number;
  total?: number;
  message?: string;
  /** Optional counter unit for the tray/inline UI (e.g. ``steps``, ``items``). */
  unit?: string;
  /** Nested progress within the current outer step (authority entities, RDF records, …). */
  sub_processed?: number;
  sub_total?: number;
  sub_unit?: string;
  sub_message?: string;
  /** Remaining seconds for the current step. Negative means the estimate ran over. */
  eta_seconds?: number | null;
  /** Remaining seconds for the whole build. Negative means the estimate ran over. */
  process_eta_seconds?: number | null;
  elapsed_seconds?: number;
  current_label?: string;
  next_attempt_at?: string | null;
  upload_target?: string;
  steps?: Array<{
    id?: string;
    label?: string;
    status?: string;
    processed?: number;
    total?: number;
    unit?: string;
    eta_seconds?: number | null;
    current_label?: string;
    description?: string;
  }>;
  current_entity?: string;
  current_control_number?: string;
  current_source?: string | null;
  matched?: boolean;
  is_new?: boolean;
  entity_kind?: string;
  session_id?: string;
  last_event_type?: string;
  mode?: string;
  /** Latest per-item upload outcome (HMO / Wikidata live upload). */
  item_outcome?: {
    local_id?: string;
    label?: string | null;
    entity_type?: string | null;
    status?: string;
    wikibase_id?: string | null;
    qid?: string | null;
    message?: string | null;
    source_uri?: string;
    ledger_skips?: LedgerSkip[];
  };
  /** Rolling window of recent item outcomes for mid-run table patches. */
  recent_item_outcomes?: Array<{
    local_id?: string;
    label?: string | null;
    entity_type?: string | null;
    status?: string;
    wikibase_id?: string | null;
    qid?: string | null;
    message?: string | null;
    source_uri?: string;
    ledger_skips?: LedgerSkip[];
  }>;
  /** Live upload aggregate counts (Wikidata upload modal). */
  outcome_counts?: {
    created?: number;
    updated?: number;
    adopted?: number;
    blocked?: number;
    skipped?: number;
    failed?: number;
    pending?: number;
  };
  /** Row currently under Wikidata write (loading pill in review table). */
  processing_local_id?: string | null;
  /** Pre-cached + warm-hit count for verify jobs (skips fresh LLM calls). */
  cache_hits?: number;
  session_snapshot?: {
    session_id?: string;
    run_id?: string;
    events?: unknown[];
    verdicts?: Array<Record<string, unknown>>;
  };
}

export interface RunJobSnapshot {
  id: string;
  project_id: string;
  run_id: string;
  kind: RunJobKind | string;
  status: RunJobStatus;
  progress: RunJobProgress;
  params: Record<string, unknown>;
  result: Record<string, unknown> | null;
  error: string | null;
  created_by: string | null;
  started_at: string | null;
  finished_at: string | null;
  cancel_requested_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export const JOB_KIND_LABELS: Record<string, string> = {
  extraction:               "AI Extraction",
  ner_verify:               "NER AI verify",
  wikidata_verify:          "Wikidata AI verify",
  rdf_build:                "RDF build",
  wikidata_studio_build:    "Wikidata Studio build",
  wikidata_upload:          "Wikidata upload",
  wikidata_publication_ai_review: "Wikidata Publication AI review",
  wikidata_publication_dry_run: "Wikidata Publication dry-run",
  wikidata_publication_prepare: "Wikidata Publication prepare",
  wikidata_reference_repair: "Wikidata reference repairs",
  wikidata_gila_audit: "Wikidata manuscript audit",
  wikidata_gila_repair: "Automatic manuscript repair",
  wikidata_gila_case_review: "Manuscript case review",
  wikidata_publication_execution: "Wikidata Publication execution",
  hmo_schema_bootstrap:     "HMO schema bootstrap",
  hmo_coverage:             "HMO coverage report",
  hmo_item_upload:          "HMO item upload",
  hmo_item_verify:          "HMO item AI verify",
  hmo_item_bulk_approve:    "HMO approve visible",
  hmo_item_build:           "HMO item build",
  hmo_manifest_build:       "HMO manifest build",
  hmo_manifest_upload:      "HMO manifest upload",
  wikidata_item_bulk_approve: "Wikidata approve visible",
};

/** Job kinds whose progress lives in a modal rather than on the page itself. */
const JOB_KINDS_WITH_MODAL = new Set([
  "wikidata_verify",
  "wikidata_upload",
  "hmo_item_verify",
  "ner_verify",
]);

/**
 * Where the tray's "View" should land.
 *
 * For a job whose progress is shown in a modal, the page alone is not enough —
 * the curator clicked View to watch *that* run, so the job id rides along in
 * `?job=` and the page reopens the originating window.
 */
export function jobRunHref(job: RunJobSnapshot): string {
  const path = jobRunPath(job);
  return JOB_KINDS_WITH_MODAL.has(job.kind) ? `${path}?job=${job.id}` : path;
}

function jobRunPath(job: RunJobSnapshot): string {
  if (job.params.repair_workspace === true) return "/admin/wikidata-gila-repairs";
  switch (job.kind) {
    case "extraction":
    case "ner_verify":
      return `/runs/${job.run_id}/extraction`;
    case "rdf_build":
      return `/runs/${job.run_id}/rdf`;
    case "wikidata_reference_repair":
      return job.params.reference_scope === "remaining"
        ? "/admin/wikidata-gila-repairs#repair-references"
        : "/admin/wikidata-gila-repairs#repair-references-original";
    case "wikidata_gila_audit":
    case "wikidata_gila_repair":
    case "wikidata_gila_case_review":
      return "/admin/wikidata-gila-repairs";
    case "wikidata_studio_build":
    case "wikidata_verify":
    case "wikidata_upload":
    case "wikidata_publication_ai_review":
    case "wikidata_publication_dry_run":
    case "wikidata_publication_prepare":
    case "wikidata_publication_execution":
    case "wikidata_item_bulk_approve":
      return `/runs/${job.run_id}/wikidata-studio`;
    case "hmo_schema_bootstrap":
    case "hmo_coverage":
    case "hmo_item_upload":
    case "hmo_item_verify":
    case "hmo_item_bulk_approve":
    case "hmo_item_build":
    case "hmo_manifest_build":
    case "hmo_manifest_upload":
      return `/runs/${job.run_id}/hmo-studio`;
    default:
      return `/runs/${job.run_id}/overview`;
  }
}

export const RunJobs = {
  listMine: (active = false) =>
    api.get<{jobs: RunJobSnapshot[]}>(`/jobs/mine${active ? "?active=true" : ""}`),

  listForRun: (
    runId: string,
    active = false,
    opts?: {kind?: string; limit?: number; includeResult?: boolean},
  ) => {
    const qs = new URLSearchParams();
    if (active) qs.set("active", "true");
    if (opts?.kind) qs.set("kind", opts.kind);
    if (opts?.limit != null) qs.set("limit", String(opts.limit));
    if (opts?.includeResult === false) qs.set("include_result", "false");
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return api.get<{jobs: RunJobSnapshot[]}>(`/runs/${runId}/jobs${suffix}`);
  },

  get: (runId: string, jobId: string, opts?: {includeSessionSnapshot?: boolean}) => {
    const qs = opts?.includeSessionSnapshot ? "?include_session_snapshot=true" : "";
    return api.get<RunJobSnapshot>(`/runs/${runId}/jobs/${jobId}${qs}`);
  },

  start: (runId: string, kind: RunJobKind, params: Record<string, unknown> = {}) =>
    api.post<RunJobSnapshot>(`/runs/${runId}/jobs`, {kind, params}),

  cancel: (runId: string, jobId: string) =>
    api.post<RunJobSnapshot>(`/runs/${runId}/jobs/${jobId}/cancel`, {}),
};
