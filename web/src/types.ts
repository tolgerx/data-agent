export interface ModelInfo {
  id: string;
  label: string;
  tier: string;
  available: boolean;
}

export interface HealthResponse {
  runtime_version?: string;
  diagnostics_version?: string;
  status: string;
  catalog_version: string;
  database: string;
  models: ModelInfo[];
  default_model: string;
  replay_count: number;
  auth_required?: boolean;
}

export interface ValueHit {
  table: string;
  column: string;
  alias: string | null;
  canonical_value: string;
  match_type: string;
  score: number;
}

export interface RetrievalEvidence {
  matched_metrics: { name: string; score: number }[];
  selected_tables: string[];
  bridge_tables: string[];
  value_hits: ValueHit[];
  ambiguity_hints: string[];
  context_chars: number;
  full_context_chars: number;
}

export interface DiagnosticFinding {
  code?: string;
  message: string;
  evidence?: string;
}

export interface DiagnosticResult {
  status: "ok" | "violation" | "undecidable";
  findings: DiagnosticFinding[];
  undecidable_reason?: string | null;
}

export interface SubagentAttempt {
  round: number;
  action: string;
  sql: string | null;
  error: string | null;
  execution_status: string;
  diagnostic: DiagnosticResult | null;
}

export interface QueryResultData {
  columns: string[];
  rows: (string | number | null)[][];
  truncated: boolean;
}

export interface SubagentRun {
  rollback_triggered?: boolean;
  rollback_reason?: string | null;
  sub_question: string;
  status: "success" | "clarification" | "failed";
  sql: string | null;
  result: QueryResultData | null;
  message: string | null;
  diagnostic: DiagnosticResult | null;
  attempts: SubagentAttempt[];
  retrieval_evidence: RetrievalEvidence | null;
}

export interface AgentStepRecord {
  step: number;
  action?: string;
  decision?: Record<string, unknown>;
  observation?: Record<string, unknown>;
  error?: string;
}

export interface AgentTrace {
  catalog_version?: string;
  diagnostics_version?: string;
  id?: string;
  question: string;
  status: "success" | "clarification" | "reject" | "chat" | "failed";
  expected_behavior: string;
  message: string;
  steps: AgentStepRecord[];
  subagent_runs: SubagentRun[];
  semantic_evidence: RetrievalEvidence | null;
  options?: string[];
  follow_ups?: string[];
  inherited_context?: string[];
  total_model_calls: number;
  total_tokens: number | null;
  elapsed_ms: number;
  model?: string;
}

export interface ReplayCaseMeta {
  id: string;
  type: string;
  expected_behavior: string;
  question: string;
  has_trace: boolean;
}

export interface ChatTurn {
  id: string;
  role: "user" | "assistant";
  content: string;
  status?: "streaming" | "success" | "clarification" | "reject" | "chat" | "failed";
  isReplay?: boolean;
  steps: AgentStepRecord[];
  trace?: AgentTrace;
  liveRetrieval?: RetrievalEvidence | null;
  liveSubagents?: SubagentRun[];
  inheritedContext?: string[];
}

export interface SessionSummary {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  model?: string | null;
  turn_count: number;
  revision: number;
  is_replay?: boolean;
  title_source?: "auto" | "ai" | "user";
}

export interface SessionDetail extends SessionSummary {
  turns: ChatTurn[];
}
