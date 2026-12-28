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

export interface ShellViewModel {
  readonly navigation: {
    readonly aria_label: string;
    readonly items: readonly {
      readonly label: string;
      readonly href: string;
      readonly phone_label: string;
      readonly current: boolean;
      readonly badge: number | null;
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

export interface V1Action {
  readonly id: string;
  readonly label: string;
  readonly href: string | null;
}

export interface V1MetaViewModel {
  readonly version: number;
  readonly jobpipe_version: string;
  readonly mode: string;
  readonly approval: string;
  readonly actions_enabled: boolean;
  readonly capabilities: Readonly<Record<string, boolean>>;
  readonly csrf_token?: string;
  readonly config_path_label?: string | null;
  readonly data_dir_label?: string | null;
  readonly last_refresh?: string | null;
  readonly timezone?: string;
}

export interface V1ActivityItem {
  readonly id: string;
  readonly type: string;
  readonly at: string | null;
  readonly title: string;
  readonly detail: string;
  readonly application_key: string | null;
  readonly href: string | null;
}

export interface V1ActivityAction {
  readonly timestamp: string | null;
  readonly actor: string;
  readonly action: string;
  readonly target: string;
  readonly ok: boolean;
  readonly error_code: string | null;
  readonly note: string | null;
  readonly idempotency_key: string | null;
}

export interface V1ActivityViewModel {
  readonly items: readonly V1ActivityItem[];
  readonly next_cursor: string | null;
  readonly total: number;
  readonly filters: {
    readonly type: string;
    readonly since: string | null;
  };
  readonly actions?: readonly V1ActivityAction[];
}

export interface V1HomeViewModel {
  readonly pipeline_status: {
    readonly state: string;
    readonly label: string;
  };
  readonly setup_summary: {
    readonly state: string;
    readonly label: string;
    readonly passed: number;
    readonly warnings: number;
    readonly failed: number;
  };
  readonly funnel: readonly {
    readonly stage: string;
    readonly key: string;
    readonly icon: StatusIcon;
    readonly count: number;
    readonly href: string;
  }[];
  readonly needs_you_count: number;
  readonly recent_activity: readonly V1ActivityItem[];
  readonly today: {
    readonly recorded_sent: number | null;
    readonly recorded_sent_display: string;
    readonly recorded_sent_state: string;
    readonly goal: number | null;
    readonly goal_display: string;
    readonly goal_state: string;
    readonly ready: number | null;
    readonly ready_display: string;
    readonly ready_state: string;
  };
  readonly links: {
    readonly needs_you: string;
    readonly setup: string;
    readonly advanced: string;
  };
}

export interface V1NeedsYouItem {
  readonly id: string;
  readonly kind: string;
  readonly severity: string;
  readonly application_key: string | null;
  readonly company: string;
  readonly role: string;
  readonly title: string;
  readonly plain_reason: string;
  readonly reason_code: string;
  readonly since: string | null;
  readonly age_label: string;
  readonly primary_action: V1Action;
  readonly secondary_actions: readonly V1Action[];
  readonly links: {
    readonly application: string | null;
    readonly posting: string | null;
    readonly pr: string | null;
  };
}

export interface V1NeedsYouViewModel {
  readonly items: readonly V1NeedsYouItem[];
  readonly next_cursor: string | null;
  readonly total: number;
}

export interface V1Hold {
  readonly active: boolean;
  readonly banned: boolean;
  readonly until: string | null;
  readonly reason: string | null;
}

export interface V1ApplicationRow {
  readonly key: string | null;
  readonly company: string;
  readonly role: string;
  readonly stage: string;
  readonly stage_label: string;
  readonly stage_icon: StatusIcon;
  readonly needs_you: boolean;
  readonly next_step: string;
  readonly last_update: string | null;
  readonly hold: V1Hold;
  readonly source: string;
  readonly href: string | null;
}

export interface V1BoardLane {
  readonly key: string;
  readonly stage: string;
  readonly label: string;
  readonly icon: StatusIcon;
  readonly count: number;
  readonly rows: readonly V1ApplicationRow[];
}

export interface V1ApplicationsViewModel {
  readonly rows: readonly V1ApplicationRow[];
  readonly total: number;
  readonly page: number;
  readonly pages: number;
  readonly view: 'table' | 'board';
  readonly filters: {
    readonly q: string;
    readonly stage: string;
    readonly company: string | null;
    readonly sort: string;
    readonly dir: 'asc' | 'desc';
    readonly view: 'table' | 'board';
    readonly stages: readonly {
      readonly key: string;
      readonly label: string;
      readonly count: number;
    }[];
  };
  readonly board_lanes: readonly V1BoardLane[];
}

export interface V1ApplicationDetailViewModel {
  readonly title: string;
  readonly pr_number?: number | null;
  readonly merge_ready?: boolean;
  readonly identity: {
    readonly key: string;
    readonly company: string;
    readonly role: string;
    readonly application_key: string;
    readonly source: string;
  };
  readonly stage: string;
  readonly stage_label: string;
  readonly stage_icon: StatusIcon;
  readonly stage_meaning: string | null;
  readonly next_actions: readonly V1Action[];
  readonly timeline: readonly {
    readonly at: string | null;
    readonly label: string;
    readonly detail: string;
  }[];
  readonly resume: {
    readonly files: readonly string[];
    readonly packet_path_label: string | null;
    readonly review_note: string | null;
  };
  readonly links: {
    readonly application: string | null;
    readonly posting: string | null;
    readonly pr: string | null;
  };
  readonly policy: {
    readonly hold: boolean;
    readonly banned: boolean;
    readonly active: boolean;
    readonly until: string | null;
    readonly reason: string | null;
    readonly skipped: boolean;
    readonly skip_reason: string | null;
  };
  readonly advanced: {
    readonly raw_stage_code: string | null;
    readonly queue_rows: readonly {
      readonly status: string;
      readonly attempt_state: string;
      readonly blocker_code: string;
      readonly enqueued_at: string | null;
      readonly claimed_at: string | null;
      readonly submitted_at: string | null;
      readonly updated_at: string | null;
    }[];
    readonly attempt_state: string | null;
    readonly blocker_code: string | null;
    readonly event_codes: readonly string[];
    readonly provenance: string | null;
  };
}

export interface V1CompanyHold {
  readonly id: string;
  readonly company: string;
  readonly aliases: readonly string[];
  readonly host: string | null;
  readonly action: string;
  readonly until: string | null;
  readonly permanent: boolean;
  readonly reason: string;
  readonly active: boolean;
  readonly origin: string;
  readonly affected_count: number;
}

export interface V1Skip {
  readonly id: string;
  readonly company: string;
  readonly role: string;
  readonly link: string | null;
  readonly pr_number: number | null;
  readonly skipped_at: string | null;
  readonly skip_kind: string | null;
  readonly reason: string;
  readonly revisit_if: string | null;
}

export interface V1Deadline {
  readonly id: string;
  readonly due: string | null;
  readonly what: string;
  readonly where: string;
}

export interface V1CompaniesViewModel {
  readonly view: string;
  readonly holds: readonly V1CompanyHold[];
  readonly skips: readonly V1Skip[];
  readonly deadlines: readonly V1Deadline[];
  readonly counts: {
    readonly holds: number;
    readonly skips: number;
    readonly deadlines: number;
  };
  readonly source_status: {
    readonly gates: string;
    readonly skips: string;
    readonly deadlines: string;
    readonly automerge: string;
  };
}

export interface V1SetupCheck {
  readonly id: string;
  readonly label: string;
  readonly status: 'pass' | 'warn' | 'fail' | string;
  readonly message: string | null;
  readonly hint: string | null;
  readonly technical: string | null;
}

export interface V1SetupViewModel {
  readonly groups: readonly {
    readonly id: string;
    readonly label: string;
    readonly checks: readonly V1SetupCheck[];
  }[];
  readonly summary: {
    readonly passed: number;
    readonly failed: number;
    readonly warnings: number;
  };
  readonly pipeline: {
    readonly lanes: readonly {
      readonly id?: string;
      readonly label?: string;
      readonly last_result?: string | null;
      readonly last_run?: string | null;
      readonly next_run?: string | null;
    }[];
  };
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
    readonly raw_id?: string | null;
  }[];
  readonly empty_label: string;
}
