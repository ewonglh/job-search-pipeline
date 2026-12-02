export type StatusIcon =
  | 'badge-check'
  | 'check'
  | 'circle-alert'
  | 'circle-check'
  | 'circle-dashed'
  | 'circle-help'
  | 'circle-x'
  | 'clipboard-check'
  | 'clipboard-list'
  | 'clock'
  | 'file-code'
  | 'handshake'
  | 'loader-circle'
  | 'messages-square'
  | 'phone'
  | 'search'
  | 'send'
  | 'octagon-pause'
  | 'skip-forward'
  | 'triangle-alert'
  | 'user-search'
  | 'users'
  | 'wand-sparkles';

export interface TaskStatus {
  readonly label: string;
  readonly state: string;
  readonly icon: StatusIcon;
}

export interface ApplicationTask {
  readonly company: string;
  readonly role: string;
  readonly href: string;
  readonly link_label: string;
  readonly statuses: readonly TaskStatus[];
}

export interface UnmatchedTask {
  readonly label: string;
  readonly href: string;
  readonly link_label: string;
  readonly state: string;
  readonly icon: StatusIcon;
}

export interface StatModel {
  readonly label: string;
  readonly display: string;
  readonly value: number | null;
  readonly state: string;
  readonly value_state:
    | 'known'
    | 'partial'
    | 'stale'
    | 'unknown'
    | 'unavailable';
  readonly state_label: string | null;
  readonly note: string | null;
  readonly info: string;
  readonly info_aria_label: string;
}

export interface TodayViewModel {
  readonly title: string;
  readonly tasks: {
    readonly heading: string;
    readonly empty_text: string;
    readonly has_items: boolean;
    readonly initial: readonly ApplicationTask[];
    readonly more: readonly ApplicationTask[];
    readonly more_label: string | null;
    readonly less_label: string;
    readonly unmatched: UnmatchedTask | null;
  };
  readonly stats: {
    readonly submitted_today: StatModel;
    readonly daily_goal: StatModel;
    readonly queue: StatModel;
  };
  readonly recent: {
    readonly heading: string;
    readonly info: string;
    readonly info_aria_label: string;
    readonly has_rows: boolean;
    readonly rows: readonly {
      readonly company: string;
      readonly role: string;
      readonly href: string;
      readonly react_href: string;
      readonly link_label: string;
      readonly recorded_date: string;
      readonly display_date: string;
    }[];
  };
}

export interface ShellViewModel {
  readonly navigation: {
    readonly aria_label: string;
    readonly items: readonly {
      readonly label: string;
      readonly href: string;
      readonly phone_label: string;
      readonly current: boolean;
    }[];
  };
  readonly sync: {
    readonly summary: string;
    readonly short_summary: string;
    readonly aria_label: string;
    readonly health_href: string;
    readonly health_label: string;
    readonly sources: readonly {
      readonly name: string;
      readonly state: string;
      readonly state_label: string;
      readonly icon: StatusIcon;
      readonly age: string;
      readonly href: string;
    }[];
  };
}

export interface ApplicationListRow {
  readonly company: string;
  readonly role: string;
  readonly status: string;
  readonly status_icon: StatusIcon;
  readonly source: string;
  readonly applied_date: string | null;
  readonly recorded_label: string;
  readonly recorded_aria_label: string;
  readonly application_key: string | null;
  readonly href: string | null;
}

export interface ApplicationLane {
  readonly stage: string;
  readonly icon: StatusIcon;
  readonly aria_label: string;
  readonly rows: readonly ApplicationListRow[];
  readonly count: number;
  readonly load_more_href: string | null;
  readonly remaining: number;
}

export interface ApplicationStageFilterOption {
  readonly value: string;
  readonly label: string;
  readonly icon: StatusIcon;
  readonly count: number | null;
}

export interface ApplicationListViewModel {
  readonly title: string;
  readonly rows: readonly ApplicationListRow[];
  readonly total: number;
  readonly board_total: number;
  readonly count_label: string;
  readonly population_note: string | null;
  readonly selection_note: string | null;
  readonly view: 'table' | 'board';
  readonly query: {
    readonly q: string;
    readonly stage: string;
    readonly sort: string;
    readonly dir: 'asc' | 'desc';
    readonly page: number;
    readonly view: 'table' | 'board';
  };
  readonly filters: {
    readonly action: string;
    readonly search_label: string;
    readonly search_value: string;
    readonly stage_label: string;
    readonly stage_value: string;
    readonly all_stages: ApplicationStageFilterOption;
    readonly stage_groups: readonly {
      readonly label: string;
      readonly options: readonly ApplicationStageFilterOption[];
    }[];
    readonly view_label: string;
    readonly table_href: string;
    readonly board_href: string;
    readonly sort: string;
    readonly direction: 'asc' | 'desc';
    readonly company_sort_href: string;
    readonly role_sort_href: string;
    readonly company_sort_aria_label: string;
    readonly role_sort_aria_label: string;
    readonly company_sort_aria: 'ascending' | 'descending' | null;
    readonly role_sort_aria: 'ascending' | 'descending' | null;
    readonly company_sort_indicator: string | null;
    readonly role_sort_indicator: string | null;
    readonly hidden: readonly {
      readonly name: string;
      readonly value: string;
    }[];
  };
  readonly pagination: {
    readonly page: number;
    readonly pages: number;
    readonly label: string;
    readonly previous_href: string | null;
    readonly next_href: string | null;
  };
  readonly board_lanes: readonly ApplicationLane[];
  readonly board_stage_count_label: string;
  readonly board_navigation_label: string;
  readonly board_region_label: string;
  readonly board_previous_label: string;
  readonly board_next_label: string;
  readonly recorded_date_column_label: string;
  readonly recorded_date_column_info: string;
  readonly recorded_date_column_info_aria_label: string;
  readonly empty_label: string;
  readonly empty_icon: StatusIcon;
}

export interface AnalyticsStatusRow {
  readonly label: string;
  readonly count: number;
  readonly icon: StatusIcon;
  readonly href: string | null;
  readonly bar_width: number;
}

export interface AnalyticsStatusGroup {
  readonly label: string;
  readonly total: number;
  readonly total_label: string;
  readonly rows: readonly AnalyticsStatusRow[];
}

export interface AnalyticsBar {
  readonly label: string;
  readonly title: string;
  readonly count_label: string;
  readonly value: number | null;
  readonly bar_width: number;
  readonly granularity: string;
  readonly start: string | null;
  readonly end: string | null;
  readonly applications: number;
  readonly href: string | null;
}

export interface AnalyticsPoint {
  readonly x: number;
  readonly y: number | null;
  readonly label: string;
  readonly count_label: string;
  readonly value: number | null;
  readonly href: string | null;
  readonly applications: number;
}

export interface AnalyticsViewModel {
  readonly title: string;
  readonly status: {
    readonly heading: string;
    readonly all_dates_label: string;
    readonly info: string;
    readonly groups: readonly AnalyticsStatusGroup[];
    readonly overall_total: number | null;
    readonly scale_max: number;
    readonly tracker_state: string;
    readonly tracker_freshness: string;
    readonly empty_label: string;
  };
  readonly activity: {
    readonly heading: string;
    readonly query: {
      readonly period: string;
      readonly start: string | null;
      readonly end: string | null;
      readonly company: string | null;
    };
    readonly ranges: readonly {
      readonly label: string;
      readonly href: string;
      readonly current: boolean;
    }[];
    readonly custom_href: string;
    readonly start: string;
    readonly end: string;
    readonly selected_dates_label: string;
    readonly charts: readonly {
      readonly title: string;
      readonly coverage: string;
      readonly notice: string | null;
      readonly notice_href: string;
      readonly notice_link_label: string;
      readonly trend: boolean;
      readonly bars: readonly AnalyticsBar[];
      readonly points: readonly AnalyticsPoint[];
      readonly segments: readonly (readonly {
        readonly x: number;
        readonly y: number;
      }[])[];
      readonly scale_max: number;
      readonly text_alternative: string;
      readonly data: readonly AnalyticsBar[];
    }[];
  };
  readonly why_counts_differ: { readonly label: string; readonly text: string };
}

export interface TailoringReviewCount {
  readonly decision: string;
  readonly model: string;
  readonly owner: string;
  readonly model_rate: string | null;
  readonly owner_rate: string | null;
}

export interface TailoringViewModel {
  readonly title: string;
  readonly summary: string;
  readonly all_decisions_unknown: boolean;
  readonly freshness: readonly {
    readonly label: string;
    readonly state: string;
    readonly state_label: string;
    readonly icon: StatusIcon;
    readonly age: string;
  }[];
  readonly review_counts: readonly TailoringReviewCount[];
  readonly comparison: {
    readonly available: boolean;
    readonly label: string;
    readonly comparable_versions: number | null;
    readonly unknown_owner: string;
    readonly meaning: string;
  };
  readonly methodology: string;
  readonly evidence: {
    readonly without_artifact_head: string;
    readonly provenance: readonly {
      readonly label: string;
      readonly count: number;
    }[];
    readonly rework_reasons: readonly {
      readonly label: string;
      readonly count: number;
    }[];
    readonly identifiers_label: string;
  };
}

export interface RunsViewModel {
  readonly title: string;
  readonly empty_label: string | null;
  readonly empty_icon: StatusIcon;
  readonly empty_href: string;
  readonly source_state: string;
  readonly source_state_label: string;
  readonly collection_status: string;
  readonly source_error: string | null;
  readonly rows: readonly {
    readonly label: string;
    readonly icon: StatusIcon;
    readonly job: string;
    readonly run_id: string;
    readonly href: string | null;
    readonly execution: string;
    readonly completion: string;
    readonly tool_trace: string;
    readonly attention: string;
    readonly business_result: string;
    readonly application_join: string;
    readonly artifact_join: string;
    readonly delivery: string;
    readonly started: string;
    readonly finished: string;
    readonly duration_ms: number | null;
  }[];
  readonly pagination: {
    readonly page: number;
    readonly pages: number;
    readonly label: string;
    readonly previous_href: string | null;
    readonly next_href: string | null;
    readonly total: number;
  };
  readonly methodology: string;
}

export interface RunDetailViewModel {
  readonly title: string;
  readonly state: 'available' | 'ambiguous' | 'unavailable';
  readonly message: string | null;
  readonly back_href: string;
  readonly identity?: string;
  readonly fields?: readonly { readonly label: string; readonly value: string }[];
  readonly joins?: readonly { readonly label: string; readonly value: string }[];
  readonly attention?: string;
  readonly tools?: readonly {
    readonly name: string;
    readonly tool_call: string;
    readonly started: string;
    readonly finished: string;
    readonly duration_ms: string;
    readonly result: string;
    readonly retry_context: string;
  }[];
}

export interface SystemHealthViewModel {
  readonly title: string;
  readonly columns: readonly string[];
  readonly rows: readonly {
    readonly id: string;
    readonly name: string;
    readonly state: string;
    readonly state_label: string;
    readonly icon: StatusIcon;
    readonly age: string;
    readonly impact: string;
    readonly next_step: string;
    readonly provenance: readonly {
      readonly label: string;
      readonly value: string;
    }[];
  }[];
  readonly empty_label: string;
}

export interface ApplicationDetailViewModel {
  readonly company: string;
  readonly role: string;
  readonly status: string;
  readonly status_meaning: string;
  readonly status_icon: StatusIcon;
  readonly status_info_aria_label: string;
  readonly stage_code: string | null;
  readonly applied_date: string | null;
  readonly stage_since: string | null;
  readonly source: string;
  readonly source_code: string;
  readonly link: string | null;
  readonly pr: string | null;
  readonly timeline: readonly string[];
  readonly next_check: string | null;
  readonly next_check_info: string | null;
  readonly next_check_info_aria_label: string;
  readonly needs_outcome_check: boolean;
  readonly needs_queue_evidence_link: boolean;
  readonly attempt_details: readonly {
    readonly status: string;
    readonly attempt_state: string;
    readonly blocker_code: string;
  }[];
  readonly event_details: readonly string[];
  readonly provenance: string;
  readonly title: string;
  readonly back_href: string;
}
