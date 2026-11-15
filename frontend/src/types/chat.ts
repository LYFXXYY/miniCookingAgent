export interface RetrievedChunk {
  filename: string;
  page_number?: number;
  rrf_rank?: number;
  rerank_score?: number | null;
  text?: string;
}

export interface RagTrace {
  tool_used?: boolean;
  tool_name?: string;
  choice_prompt?: ChoicePrompt | null;
  followups?: FollowupSuggestion[];
  hybrid_retrieval?: {
    strategy?: string;
    accepted?: boolean;
    skipped?: boolean;
    not_rewritten?: boolean;
    original_query?: string;
    standard_dish?: string;
    matched_text?: string;
    rewritten_query?: string;
    score?: number | null;
    margin?: number | null;
    candidates?: Array<{
      name: string;
      score?: number | null;
    }>;
    alias_debug?: string;
    lexical_debug?: string;
    dense_debug?: string;
    summary?: string;
  };
  retrieval_stage?: string;
  grade_score?: number;
  grade_route?: string;
  rewrite_needed?: boolean;
  rewrite_strategy?: string;
  rewrite_query?: string;
  retrieval_pipeline?: string;
  retrieval_mode?: string;
  candidate_k?: number;
  candidate_k_config_error?: string;
  candidate_k_source?: string;
  retrieval_candidate_multiplier?: number;
  recall_count?: number | null;
  post_merge_candidate_count?: number | null;
  candidate_count?: number | null;
  retrieval_top_k?: number;
  retrieved_chunks?: RetrievedChunk[];
  leaf_retrieve_level?: number;
  auto_merge_enabled?: boolean | null;
  auto_merge_applied?: boolean | null;
  auto_merge_threshold?: number;
  auto_merge_replaced_chunks?: number;
  auto_merge_steps?: number;
  rerank_enabled?: boolean | null;
  rerank_applied?: boolean | null;
  rerank_model?: string;
  rerank_error?: string;
  expansion_type?: string;
  step_back_question?: string;
  expanded_query?: string;
  hypothetical_doc?: string;
  complexity?: 'simple' | 'complex' | string;
  complexity_reason?: string;
  sub_questions?: string[];
  sub_agent_count?: number;
  synthesis_merged_count?: number;
  sub_traces?: any[];
  initial_retrieved_chunks?: RetrievedChunk[];
  expanded_retrieved_chunks?: RetrievedChunk[];
  token_usage?: TokenUsage | null;
  retrieval_backend?: RetrievalBackend;
  allow_web_fallback?: boolean;
  comparison_id?: string;
  total_latency_ms?: number;
  retrieval_latency_ms?: number;
  hits?: Array<Record<string, unknown>>;
  data_version?: string;
  retrieval_config_version?: string;
  projection_version?: string;
  index_built_at?: number | null;
  comparison_status?: 'completed' | 'cancelled' | 'error' | string;
}

export interface RagStep {
  key?: string;
  group?: string | null;
  label: string;
  icon?: string;
  kind?: string;
  tool_name?: string;
  summary?: string;
  technical_detail?: unknown;
  detail?: string;
  status?: string;
  percent?: number;
  message?: string;
}

export interface GroupedRagStep {
  group: string | null;
  label: string | null;
  steps: RagStep[];
  collapsed: boolean;
}

export interface TokenUsage {
  completion_tokens_estimated: number;
  completion_chars?: number;
  input_tokens?: number | null;
  output_tokens?: number | null;
  total_tokens?: number | null;
  source?: 'estimated' | 'provider' | 'mixed' | string;
  final?: boolean;
  model_rounds?: number;
}

export interface ChoicePromptOption {
  key: 'A' | 'B' | 'C' | string;
  label: string;
  send_text?: string;
  custom?: boolean;
  candidate_id?: string;
  techniques?: string[];
  ingredients?: string[];
  evidence?: string;
  difference?: string;
  risk?: string;
}

export interface FollowupSuggestion {
  key: string;
  label: string;
  send_text: string;
  source?: string;
}

export interface ChoicePrompt {
  id: string;
  type: string;
  question: string;
  options: ChoicePromptOption[];
  refreshable?: boolean;
  refresh_label?: string | null;
  pending_type?: string;
  pending_payload?: Record<string, unknown>;
}

export interface Message {
  text: string;
  isUser: boolean;
  isThinking?: boolean;
  ragTrace?: RagTrace | null;
  ragSteps?: RagStep[];
  _groupedSteps?: GroupedRagStep[];
  tokenUsage?: TokenUsage | null;
  choicePrompt?: ChoicePrompt | null;
  followups?: FollowupSuggestion[];
  selectedChoiceKey?: string | null;
}

export interface ChatSession {
  session_id: string;
  title?: string;
  message_count: number;
  updated_at: string;
  retrieval_backend?: RetrievalBackend;
}

export type RetrievalBackend = 'kg' | 'excel_hybrid';

export interface RetrievalBackendStatus {
  backend: RetrievalBackend;
  label: string;
  ready: boolean;
  data_version: string;
  projection_version?: string;
  retrieval_config_version?: string;
  built_at?: number | null;
  record_count?: number | null;
  index_dir?: string;
  build_command?: string;
}
