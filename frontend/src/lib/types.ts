export interface DatabaseHealth {
  status: "connected" | "disconnected";
  latency_ms: number | null;
  error: string | null;
}

export interface BackendHealthResponse {
  status: "ok" | "degraded";
  service: string;
  version: string;
  environment: string;
  timestamp: string;
  database: DatabaseHealth;
}

export interface SimulationRun {
  id: string;
  name: string;
  seed: number;
  is_control: boolean;
  data_source_type?: "synthetic" | "real_public" | string;
  source_dataset_name?: string | null;
  start_time: string;
  end_time: string;
  interval_minutes: number;
  pricing_assumptions: Record<string, unknown>;
  created_at: string;
}

export interface ImportedDataset {
  id: string;
  simulation_run_id: string | null;
  dataset_format: string;
  source_provider: string;
  original_filename: string;
  status: "processing" | "completed" | "failed" | string;
  rows_read: number;
  rows_imported: number;
  rows_skipped: number;
  sample_every_n: number;
  max_rows: number;
  bucket_minutes: number;
  service_filter: string | null;
  error_message: string | null;
  provenance_notes: Record<string, unknown>;
  created_by: string | null;
  owner_user_id?: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface DatasetPreview {
  columns: string[];
  sample_rows: Record<string, unknown>[];
  detected_format: string;
  suggested_mapping: Record<string, string>;
}

export interface DemoSeedResponse {
  simulation_run_id: string;
  name: string;
  message: string;
}

export interface ServiceHealthRow {
  service_name: string;
  resource_type: string;
  status: "healthy" | "warning" | "critical";
  cpu_utilization_pct: number;
  memory_utilization_pct: number;
  request_volume: number;
  error_rate: number;
  hourly_cost_usd: number;
}

export interface CostPoint {
  timestamp: string;
  total_cost_usd: number;
}

export interface TrafficPoint {
  timestamp: string;
  request_count: number;
  error_rate: number;
}

export interface ComputePoint {
  timestamp: string;
  avg_cpu_pct: number;
  avg_memory_pct: number;
}

export interface OverviewResponse {
  simulation_run_id: string | null;
  run_name: string | null;
  total_cost_usd: number;
  current_hourly_spend_usd: number;
  estimated_daily_spend_usd: number;
  active_incidents: number;
  critical_incidents: number;
  pending_remediation_approvals: number;
  services_healthy: number;
  services_degraded: number;
  service_health: ServiceHealthRow[];
  cost_series: CostPoint[];
  traffic_series: TrafficPoint[];
  compute_series: ComputePoint[];
}

export interface ServiceCostBreakdown {
  service_name: string;
  service_category: string;
  total_cost_usd: number;
  avg_hourly_cost_usd: number;
  share_pct: number;
}

export interface IncidentCostItem {
  incident_id: string;
  service_name: string;
  severity: string;
  start_time: string;
  end_time: string;
  estimated_additional_cost_usd: number;
}

export interface CostIntelligenceResponse {
  simulation_run_id: string | null;
  total_cost_usd: number;
  daily_cost_usd: number;
  hourly_cost_usd: number;
  estimated_monthly_projection_usd: number;
  incident_additional_cost_usd: number;
  pricing_assumptions: Record<string, number>;
  cost_over_time: CostPoint[];
  service_breakdown: ServiceCostBreakdown[];
  incident_costs: IncidentCostItem[];
}

export interface RelatedIncidentSummary {
  id: string;
  service_name: string;
  severity: string;
  status: string;
  start_time: string;
  end_time: string;
  title: string;
}

export interface DeploymentDetail {
  id: number;
  deployment_id: string;
  service_name: string;
  version: string;
  commit_sha: string;
  deployed_by: string;
  environment: string;
  status: string;
  deployed_at: string;
  commit_message: string | null;
  commit_author: string | null;
  files_changed: number | null;
  lines_added: number | null;
  lines_deleted: number | null;
  committed_at: string | null;
  temporally_nearby_incidents: RelatedIncidentSummary[];
}

export interface Incident {
  id: string;
  detection_run_id: string;
  simulation_run_id: string;
  service_name: string;
  severity: "low" | "medium" | "high" | "critical" | string;
  status: string;
  start_time: string;
  end_time: string;
  peak_z_score: number;
  correlated_metrics_count: number;
  title: string;
  trigger_reason: string;
  created_at: string;
}

export interface AnomalyEvidence {
  id: number;
  incident_id: string;
  simulation_run_id: string;
  timestamp: string;
  service_name: string;
  metric_name: string;
  metric_category: string;
  baseline_median: number;
  baseline_mad: number;
  observed_value: number;
  z_score: number;
  pct_change: number;
  explanation: string;
}

export interface IncidentContext {
  incident_id: string;
  related_metrics: Array<{
    id: number;
    timestamp: string;
    cpu_utilization_pct: number;
    memory_utilization_pct: number;
    disk_iops: number;
    cache_hit_rate_pct: number | null;
    queue_depth: number;
  }>;
  related_logs: Array<{
    id: number;
    timestamp: string;
    endpoint: string;
    http_method: string;
    status_code: number;
    request_count: number;
    retry_count: number;
    latency_ms: number;
    trace_id: string;
  }>;
  related_db_queries: Array<{
    id: number;
    timestamp: string;
    query_type: string;
    query_fingerprint: string;
    execution_count: number;
    mean_duration_ms: number;
    rows_scanned: number;
  }>;
  related_deployments: Array<{
    id: number;
    deployment_id: string;
    version: string;
    commit_sha: string;
    deployed_by: string;
    deployed_at: string;
    commit_message: string | null;
  }>;
}

export interface Investigation {
  id: string;
  incident_id: string;
  simulation_run_id: string;
  status: string;
  provider_name: string;
  model_name: string;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface InvestigationReport {
  id: string;
  investigation_id: string;
  incident_id: string;
  affected_service: string;
  incident_start_time: string;
  detection_time: string;
  likely_root_cause: string;
  confidence_level: string;
  confidence_score: number;
  confidence_explanation: string;
  estimated_additional_cost_usd: number;
  recommended_next_step: string;
  investigation_status: string;
  evidence_source_ids: string[];
  structured_report: {
    observed_anomaly: string;
    historical_baseline: string;
    likely_root_cause: string;
    facts: Array<{ statement: string; evidence_source_ids: string[] }>;
    hypotheses: Array<{
      statement: string;
      kind: string;
      is_supported: boolean;
      supporting_source_ids: string[];
    }>;
    alternative_explanations: string[];
    recommended_next_step: string;
    confidence_level: string;
    confidence_score: number;
    confidence_explanation: string;
    estimated_additional_cost_usd: number;
    evidence_source_ids: string[];
    investigation_status: string;
  };
  created_at: string;
  updated_at: string;
}

export interface InvestigationEvidence {
  id: number;
  investigation_id: string;
  source_table: string;
  source_record_id: string;
  source_ref: string;
  evidence_type: string;
  timestamp: string;
  summary: string;
  raw_excerpt: Record<string, unknown>;
  created_at: string;
}

export interface AllowlistedAction {
  action_type: string;
  display_name: string;
  description: string;
  expected_result: string;
  potential_risks: string;
  parameters_schema: Record<string, unknown>;
}

export interface RemediationExecution {
  id: string;
  proposal_id: string;
  simulation_run_id: string;
  action_type: string;
  status: string;
  before_state: Record<string, unknown>;
  after_state: Record<string, unknown> | null;
  verification_result: Record<string, unknown> | null;
  error_message: string | null;
  started_at: string;
  completed_at: string | null;
}

export interface RemediationAuditLog {
  id: number;
  proposal_id: string;
  event_type: string;
  actor: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface RemediationProposal {
  id: string;
  incident_id: string;
  investigation_id: string;
  simulation_run_id: string;
  affected_service: string;
  problem_description: string;
  action_type: string;
  action_parameters: Record<string, unknown>;
  reason: string;
  supporting_evidence: string[];
  expected_result: string;
  potential_risks: string;
  confidence_level: string;
  confidence_score: number;
  status: string;
  approved_by: string | null;
  approved_at: string | null;
  rejected_by: string | null;
  rejected_at: string | null;
  rejection_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface RemediationProposalDetail extends RemediationProposal {
  execution: RemediationExecution | null;
  audit_logs: RemediationAuditLog[];
}

export interface UserProfile {
  user_id: string | null;
  email: string;
  full_name: string;
  roles: string[];
  assigned_role?: string | null;
  requested_role?: string;
  role_request_status?: string;
  permissions: string[];
  is_verified?: boolean;
  csrf_token?: string | null;
  email_delivery_status?: string | null;
  email_delivery_detail?: string | null;
  dev_verification_url?: string | null;
}

export interface EmailActionResponse {
  message: string;
  email_delivery_status: string;
  email_delivery_detail: string;
  dev_action_url?: string | null;
}

export interface AdminUser {
  id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  is_verified: boolean;
  verified_at: string | null;
  roles: string[];
  assigned_role: string;
  requested_role: string;
  role_request_status: string;
  created_at: string;
}

export interface RoleAuditEntry {
  id: number;
  actor_email: string;
  target_email: string;
  old_role: string;
  new_role: string;
  created_at: string;
}

export interface SecurityAuditEntry {
  id: number;
  actor_user_id: string | null;
  actor_email: string | null;
  action: string;
  target_record: string;
  result: string;
  request_id: string | null;
  detail: string | null;
  created_at: string;
}
