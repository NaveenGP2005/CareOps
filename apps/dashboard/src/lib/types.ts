export interface MetricReading {
  sensor_code: string;
  value: number;
  unit: string;
  quality_flag: string;
  recorded_at: string;
}

export interface OpenIncidentBadge {
  id: string;
  incident_number: string;
  severity: string;
  state: string;
  version: number;
}

export interface AssetItem {
  id: string;
  asset_code: string;
  zone_code: string;
  zone_name: string;
  zone_type: string;
  brick_class: string;
  criticality: string;
  iso_group: string | null;
  nabh_tag: string | null;
  operating_state: string;
  latest_metrics: Record<string, MetricReading>;
  open_incident: OpenIncidentBadge | null;
  data_origin: string;
}

export interface TelemetryPoint {
  recorded_at: string;
  operating_state?: string;
  quality_flag?: string;
  vibration_rms_mms?: number;
  bearing_temp_c?: number;
  motor_surface_temp_c?: number;
  motor_current_a?: number;
  diff_pressure_bar?: number;
}

export interface IncidentEvidenceItem {
  id: string;
  evidence_type: string;
  data_origin: string;
  source_ref_id: string | null;
  payload: Record<string, unknown>;
  captured_at: string;
}

export interface WorkOrderItem {
  work_order_code: string;
  assigned_technician: string;
  action_type: string;
  status: string;
  notes: string | null;
  started_at: string | null;
  completed_at: string | null;
}

export interface PendingApproval {
  approval_id: string;
  required_role: string;
  status: string;
  expires_at: string;
  proposed_action_hash: string;
  decided_via: string | null;
  decided_at: string | null;
  demo_token: string | null;
}

export interface RecoveryStatus {
  incident_id: string;
  work_order_code?: string;
  human_signoff_by?: string | null;
  window_required_sec: number;
  consecutive_good_readings: number;
  required_good_readings: number;
  vibration_rms_mms?: number;
  bearing_temp_c?: number;
  all_readings_good?: boolean;
  failed_window_count: number;
  verified: boolean;
  should_revert?: boolean;
  evaluated_at?: string;
}

export interface InventoryItemSummary {
  sku: string;
  part_name: string;
  qty_available: number;
  qty_reserved: number;
}

export interface InspectionReportItem {
  id: string;
  robot_task_id: string;
  data_origin: string;
  pose_error_m: number;
  thermal_max_c: number;
  thermal_delta_c: number;
  acoustic_score: number;
  leak_detected: boolean;
  artifacts: {
    thermal_image_uri?: string | null;
    rgb_image_uri?: string | null;
    audio_clip_uri?: string | null;
  };
  captured_at: string;
}

export interface RobotItem {
  id?: string;
  robot_code: string;
  status: string;
  battery_pct: number;
  pose: { x: number; y: number; yaw: number; frame_id: string } | null;
  e_stop_active: boolean;
  last_heartbeat_at: string | null;
}

export interface VoiceNoteItem {
  id: string;
  transcript: string;
  duration_sec?: number | null;
  telegram_user_id?: number | null;
  source_ref_id?: string | null;
  data_origin?: string;
  captured_at: string;
  created_at?: string;
}

export interface IncidentDetail {
  id: string;
  incident_number: string;
  asset_code: string | null;
  zone_code: string | null;
  nabh_tag: string | null;
  severity: string;
  state: string;
  version: number;
  opened_at: string;
  acknowledged_at: string | null;
  mitigated_at: string | null;
  closed_at: string | null;
  ai_summary: Record<string, unknown>;
  recovery: RecoveryStatus | null;
  postmortem_available: boolean;
  evidence: IncidentEvidenceItem[];
  voice_notes?: VoiceNoteItem[];
  work_orders: WorkOrderItem[];
  pending_approval: PendingApproval | null;
  inspection_reports?: InspectionReportItem[];
  inventory: InventoryItemSummary[];
  data_origin: string;
}

export interface AIHypothesis {
  cause: string;
  confidence: number;
  supporting_evidence_ids: string[];
  reasoning: string;
}

export interface ProposedRemediation {
  action_type: string;
  steps: string[];
  spare_parts_skus: string[];
}

export interface AIInvestigationReport {
  incident_id: string;
  pass_type: "INITIAL" | "POST_INSPECTION";
  investigation_mode: "LLM_LANGGRAPH" | "DETERMINISTIC_FALLBACK";
  hypotheses: AIHypothesis[];
  uncertainty_statement: string;
  recommended_next_step:
    | "RECOMMEND_ROVER_INSPECTION"
    | "REQUEST_HUMAN_APPROVAL"
    | "FLAG_SENSOR_DRIFT";
  proposed_remediation: ProposedRemediation;
  briefing_summary: string;
}

export interface LiveWsMessage {
  type: string;
  data_origin: string;
  assets: Record<
    string,
    {
      operating_state: string;
      recorded_at: string;
      metrics: Record<string, number>;
    }
  >;
  incidents: Array<{
    id: string;
    incident_number: string;
    severity: string;
    state: string;
    version: number;
    recovery: RecoveryStatus | null;
  }>;
  robots?: RobotItem[];
}

