import type {
  AnalyticsViewModel,
  ShellViewModel,
  SystemHealthViewModel,
  TailoringViewModel,
  V1ActivityViewModel,
  V1ApplicationDetailViewModel,
  V1ApplicationsViewModel,
  V1CompaniesViewModel,
  V1HomeViewModel,
  V1MetaViewModel,
  V1NeedsYouViewModel,
  V1SetupViewModel,
} from '@/types';

const applicationKey = 'a'.repeat(64);

export function metaModel(
  overrides: Partial<V1MetaViewModel> = {},
): V1MetaViewModel {
  return {
    version: 1,
    jobpipe_version: '0.0.0-test',
    mode: 'flat',
    approval: 'github',
    actions_enabled: false,
    capabilities: {
      drop: false,
      retry: false,
      reconcile: false,
      hold: false,
      unhold: false,
      run: false,
      approve_merge: false,
    },
    config_path_label: 'config.yaml',
    data_dir_label: 'state',
    last_refresh: '2026-12-28T09:00:00Z',
    timezone: 'UTC',
    ...overrides,
  };
}

export function enabledMetaModel(
  capabilities: Partial<Record<string, boolean>> = {},
): V1MetaViewModel {
  return metaModel({
    actions_enabled: true,
    capabilities: {
      drop: true,
      retry: true,
      reconcile: true,
      hold: true,
      unhold: true,
      run: true,
      approve_merge: true,
      ...capabilities,
    },
  });
}

export function shellView(currentPath = '/jobs/'): ShellViewModel {
  const tabs = [
    ['Home', '/jobs/', 'Home'],
    ['Needs You', '/jobs/needs-you/', 'Needs'],
    ['Applications', '/jobs/applications/', 'Apps'],
    ['Companies', '/jobs/companies/', 'Companies'],
    ['Setup & Health', '/jobs/setup/', 'Setup'],
    ['Advanced', '/jobs/advanced/', 'Advanced'],
  ] as const;
  const path = currentPath.replace(/\/$/, '') || '/jobs/';
  let currentHref: string = '/jobs/';
  if (path.startsWith('/jobs/applications'))
    currentHref = '/jobs/applications/';
  else if (path === '/jobs/needs-you') currentHref = '/jobs/needs-you/';
  else if (path === '/jobs/companies') currentHref = '/jobs/companies/';
  else if (path === '/jobs/setup') currentHref = '/jobs/setup/';
  else if (
    path === '/jobs/advanced' ||
    path === '/jobs/analytics' ||
    path === '/jobs/tailoring' ||
    path === '/jobs/system-health'
  )
    currentHref = '/jobs/advanced/';
  return {
    navigation: {
      aria_label: 'Dashboard pages',
      items: tabs.map(([label, href, phone_label]) => ({
        label,
        href,
        phone_label,
        current: href === currentHref,
        badge: href === '/jobs/needs-you/' ? 2 : null,
      })),
    },
    sync: {
      summary: 'Everything up to date',
      short_summary: 'All up to date',
      aria_label: 'Setup status: Everything up to date',
      health_href: '/jobs/setup/',
      health_label: 'Setup & Health',
      sources: [],
    },
  };
}

export function homeModel(): V1HomeViewModel {
  return {
    pipeline_status: { state: 'needs_setup', label: 'Needs setup' },
    setup_summary: {
      state: 'needs_fixing',
      label: 'Needs setup',
      passed: 4,
      warnings: 1,
      failed: 2,
    },
    funnel: [
      {
        stage: 'Found',
        key: 'found',
        icon: 'search',
        count: 5,
        href: '/jobs/applications/?stage=found',
      },
      {
        stage: 'Tailored',
        key: 'tailored',
        icon: 'wand-sparkles',
        count: 2,
        href: '/jobs/applications/?stage=tailored',
      },
      {
        stage: 'Applying',
        key: 'applying',
        icon: 'send',
        count: 1,
        href: '/jobs/applications/?stage=applying',
      },
      {
        stage: 'Applied',
        key: 'applied',
        icon: 'circle-check',
        count: 4,
        href: '/jobs/applications/?stage=applied',
      },
      {
        stage: 'Interview',
        key: 'interview',
        icon: 'users',
        count: 1,
        href: '/jobs/applications/?stage=interview',
      },
      {
        stage: 'Offer',
        key: 'offer',
        icon: 'handshake',
        count: 1,
        href: '/jobs/applications/?stage=offer',
      },
      {
        stage: 'Rejected',
        key: 'rejected',
        icon: 'circle-x',
        count: 3,
        href: '/jobs/applications/?stage=rejected',
      },
      {
        stage: 'Dropped',
        key: 'dropped',
        icon: 'skip-forward',
        count: 6,
        href: '/jobs/applications/?stage=dropped',
      },
    ],
    needs_you_count: 2,
    recent_activity: [
      {
        id: 'activity-1',
        type: 'queue',
        at: '2026-12-28T09:00:00Z',
        title: 'Application submitted',
        detail: 'Acme & Co · Backend Intern',
        application_key: applicationKey,
        href: `/jobs/applications/${applicationKey}`,
      },
    ],
    today: {
      recorded_sent: 1,
      recorded_sent_display: '1',
      recorded_sent_state: 'complete',
      goal: 5,
      goal_display: '5',
      goal_state: 'complete',
      ready: 2,
      ready_display: '2',
      ready_state: 'complete',
    },
    links: {
      needs_you: '/jobs/needs-you/',
      setup: '/jobs/setup/',
      advanced: '/jobs/advanced/',
    },
  };
}

export function needsYouModel(): V1NeedsYouViewModel {
  return {
    items: [
      {
        id: 'ney-1',
        kind: 'approve',
        severity: 'medium',
        application_key: applicationKey,
        company: 'Acme & Co',
        role: 'Backend Intern',
        title: 'Resume is ready for your approval',
        plain_reason:
          'Review the resume, then merge its pull request to approve it.',
        reason_code: 'ready_to_approve',
        since: '2026-12-27T09:00:00Z',
        age_label: '1 day old',
        primary_action: {
          id: 'open_pr',
          label: 'Open review pull request',
          href: 'https://github.com/example-user/resume/pull/11',
        },
        secondary_actions: [
          {
            id: 'open_application',
            label: 'Open application',
            href: `/jobs/applications/${applicationKey}`,
          },
        ],
        links: {
          application: `/jobs/applications/${applicationKey}`,
          posting: null,
          pr: 'https://github.com/example-user/resume/pull/11',
        },
      },
      {
        id: 'ney-2',
        kind: 'confirm',
        severity: 'high',
        application_key: null,
        company: 'Beta Ltd',
        role: 'QA Intern',
        title: 'Confirm whether this application was sent',
        plain_reason:
          'A submission may have gone through, but there is no confirmation.',
        reason_code: 'outcome_unknown',
        since: null,
        age_label: 'Age unknown',
        primary_action: {
          id: 'mark_sent',
          label: 'Check and confirm',
          href: null,
        },
        secondary_actions: [{ id: 'drop', label: 'Drop', href: null }],
        links: {
          application: null,
          posting: 'https://example.invalid/jobs/beta',
          pr: null,
        },
      },
    ],
    next_cursor: null,
    total: 2,
  };
}

export function applicationsModel(): V1ApplicationsViewModel {
  const appliedRow = {
    key: applicationKey,
    company: 'Acme & Co',
    role: 'Backend Intern',
    stage: 'applied',
    stage_label: 'Applied',
    stage_icon: 'circle-check' as const,
    needs_you: true,
    next_step: 'Waiting for you',
    last_update: '2026-12-27T09:00:00Z',
    hold: { active: false, banned: false, until: null, reason: null },
    source: 'Company site',
    href: `/jobs/applications/${applicationKey}`,
  };
  const foundRow = {
    key: 'b'.repeat(64),
    company: 'Beta Ltd',
    role: 'QA Intern',
    stage: 'found',
    stage_label: 'Found',
    stage_icon: 'search' as const,
    needs_you: false,
    next_step: 'On hold until 2027-01-01',
    last_update: null,
    hold: {
      active: true,
      banned: false,
      until: '2027-01-01',
      reason: 'Hiring freeze',
    },
    source: 'Job board',
    href: `/jobs/applications/${'b'.repeat(64)}`,
  };
  return {
    rows: [appliedRow, foundRow],
    total: 2,
    page: 1,
    pages: 1,
    view: 'table',
    filters: {
      q: '',
      stage: 'all',
      company: null,
      sort: 'applied_date',
      dir: 'desc',
      view: 'table',
      stages: [
        { key: 'all', label: 'All stages', count: 2 },
        { key: 'found', label: 'Found', count: 1 },
        { key: 'tailored', label: 'Tailored', count: 0 },
        { key: 'applying', label: 'Applying', count: 0 },
        { key: 'applied', label: 'Applied', count: 1 },
        { key: 'interview', label: 'Interview', count: 0 },
        { key: 'offer', label: 'Offer', count: 0 },
        { key: 'rejected', label: 'Rejected', count: 0 },
        { key: 'dropped', label: 'Dropped', count: 0 },
      ],
    },
    board_lanes: [
      {
        key: 'found',
        stage: 'Found',
        label: 'Found',
        icon: 'search',
        count: 1,
        rows: [foundRow],
      },
      {
        key: 'tailored',
        stage: 'Tailored',
        label: 'Tailored',
        icon: 'wand-sparkles',
        count: 0,
        rows: [],
      },
      {
        key: 'applying',
        stage: 'Applying',
        label: 'Applying',
        icon: 'send',
        count: 0,
        rows: [],
      },
      {
        key: 'applied',
        stage: 'Applied',
        label: 'Applied',
        icon: 'circle-check',
        count: 1,
        rows: [appliedRow],
      },
      {
        key: 'interview',
        stage: 'Interview',
        label: 'Interview',
        icon: 'users',
        count: 0,
        rows: [],
      },
      {
        key: 'offer',
        stage: 'Offer',
        label: 'Offer',
        icon: 'handshake',
        count: 0,
        rows: [],
      },
      {
        key: 'rejected',
        stage: 'Rejected',
        label: 'Rejected',
        icon: 'circle-x',
        count: 0,
        rows: [],
      },
      {
        key: 'dropped',
        stage: 'Dropped',
        label: 'Dropped',
        icon: 'skip-forward',
        count: 0,
        rows: [],
      },
    ],
  };
}

export function applicationDetailModel(): V1ApplicationDetailViewModel {
  return {
    title: 'Acme & Co',
    identity: {
      key: applicationKey,
      company: 'Acme & Co',
      role: 'Backend Intern',
      application_key: applicationKey,
      source: 'Company site',
    },
    stage: 'interview',
    stage_label: 'Interview',
    stage_icon: 'users',
    stage_meaning: 'The tracker records an interview invitation.',
    next_actions: [
      {
        id: 'open_posting',
        label: 'Open posting',
        href: 'https://example.invalid/jobs/acme',
      },
      { id: 'retry', label: 'Retry', href: null },
    ],
    timeline: [
      {
        at: '2026-12-20T10:00:00Z',
        label: 'Recruiter message',
        detail: 'Verified',
      },
    ],
    resume: {
      files: ['resume.pdf'],
      packet_path_label: 'packets/12-2026-12-20',
      review_note: 'Tightened the project summary.',
    },
    links: {
      application: `/jobs/applications/${applicationKey}`,
      posting: 'https://example.invalid/jobs/acme',
      pr: null,
    },
    policy: {
      hold: true,
      banned: false,
      active: true,
      until: '2027-01-01',
      reason: 'Waiting on referral',
      skipped: false,
      skip_reason: null,
    },
    advanced: {
      raw_stage_code: 'interview',
      queue_rows: [
        {
          status: 'submitted',
          attempt_state: 'submitted',
          blocker_code: '',
          enqueued_at: null,
          claimed_at: null,
          submitted_at: '2026-12-20T09:00:00Z',
          updated_at: null,
        },
      ],
      attempt_state: 'submitted',
      blocker_code: null,
      event_codes: ['interview_invitation'],
      provenance: 'Tracked application record · source Company site',
    },
  };
}

export function companiesModel(): V1CompaniesViewModel {
  return {
    view: 'all',
    holds: [
      {
        id: 'hold-1',
        company: 'ByteDance',
        aliases: ['ByteDance', 'TikTok'],
        host: 'jobs.bytedance.example',
        action: 'hold',
        until: '2027-01-01',
        permanent: false,
        reason: 'Wait for the referral',
        active: true,
        origin: 'gates_yaml',
        affected_count: 2,
      },
      {
        id: 'hold-2',
        company: 'Nested Technologies',
        aliases: ['Nested Technologies'],
        host: null,
        action: 'ban',
        until: null,
        permanent: true,
        reason: 'Do not apply again',
        active: true,
        origin: 'gates_yaml',
        affected_count: 0,
      },
    ],
    skips: [
      {
        id: 'skip-1',
        company: 'Beta Ltd',
        role: 'QA Intern',
        link: 'https://example.invalid/jobs/beta',
        pr_number: 42,
        skipped_at: '2026-11-01',
        skip_kind: 'duplicate',
        reason: 'Already applied',
        revisit_if: 'Next cycle',
      },
    ],
    deadlines: [
      {
        id: 'deadline-1',
        due: '2027-01-15',
        what: 'Submit transcript',
        where: 'mail',
      },
    ],
    counts: { holds: 2, skips: 1, deadlines: 1 },
    source_status: {
      gates: 'ok',
      skips: 'ok',
      deadlines: 'ok',
      automerge: 'missing',
    },
  };
}

export function setupModel(): V1SetupViewModel {
  return {
    groups: [
      {
        id: 'installation',
        label: 'Python and installation',
        checks: [
          {
            id: 'python',
            label: 'Python',
            status: 'pass',
            message: 'Python 3.11 is installed.',
            hint: null,
            technical: 'Python 3.11',
          },
        ],
      },
      {
        id: 'resume',
        label: 'Resume repository and master resume',
        checks: [
          {
            id: 'resume_master',
            label: 'Master resume',
            status: 'fail',
            message: 'The master resume is missing.',
            hint: 'Add master/resume.tex.',
            technical: 'missing',
          },
          {
            id: 'resume_repo',
            label: 'Resume repository',
            status: 'warn',
            message: 'The repository is not configured yet.',
            hint: null,
            technical: 'not configured',
          },
        ],
      },
    ],
    summary: { passed: 1, failed: 1, warnings: 1 },
    pipeline: { lanes: [] },
  };
}

export function sourcesModel(): SystemHealthViewModel {
  return {
    title: 'System health',
    columns: ['Source', 'State', 'Last update'],
    rows: [
      {
        id: 'source-queue',
        name: 'Submission records',
        state: 'stale',
        state_label: 'Stale',
        icon: 'clock',
        age: '6 days',
        impact: 'Queue outcomes may be out of date.',
        next_step: 'Review the source.',
        provenance: [{ label: 'Source identifier', value: 'queue' }],
        raw_id: 'queue',
      },
    ],
    empty_label: 'No source health records in this snapshot.',
  };
}

export function tailoringModel(): TailoringViewModel {
  return {
    title: 'Tailoring',
    summary: 'Model and owner decisions are unknown.',
    all_decisions_unknown: true,
    freshness: [],
    review_counts: [],
    comparison: {
      available: false,
      label: 'Unavailable',
      comparable_versions: 0,
      unknown_owner: '0',
      meaning: 'Both explicit decisions are needed.',
    },
    methodology: 'Paired decisions use the same CV version.',
    evidence: {
      without_artifact_head: 'Unavailable',
      provenance: [],
      rework_reasons: [],
      identifiers_label: 'Artifact identifiers are omitted.',
    },
  };
}

export function analyticsModel(): AnalyticsViewModel {
  return {
    title: 'Analytics',
    status: {
      heading: 'Application status',
      all_dates_label: 'All dates',
      info: 'Fixture information.',
      groups: [],
      overall_total: 0,
      scale_max: 0,
      tracker_state: 'fresh',
      tracker_freshness: 'Fresh',
      empty_label: 'No status counts are available.',
    },
    activity: {
      heading: 'Submission activity',
      query: { period: 'last12weeks', start: null, end: null, company: null },
      ranges: [
        {
          label: 'Last 12 weeks',
          href: '/jobs/analytics/?period=last12weeks',
          current: true,
        },
      ],
      custom_href: '/jobs/analytics/?period=custom',
      start: '',
      end: '',
      selected_dates_label: 'Selected dates: 1 Sep 2026 to 23 Nov 2026',
      charts: [
        {
          title: 'Confirmed submissions',
          coverage: 'partial',
          notice: null,
          notice_href: '/jobs/advanced/?tab=sources#source-snapshots',
          notice_link_label: 'Review Submission snapshots source health',
          trend: false,
          bars: [],
          points: [],
          segments: [],
          scale_max: 0,
          text_alternative: 'No chart data.',
          data: [],
        },
      ],
    },
    why_counts_differ: {
      label: 'Why counts differ',
      text: 'Populations have different evidence scopes.',
    },
  };
}

export function activityModel(): V1ActivityViewModel {
  return {
    items: [
      {
        id: 'act-1',
        type: 'event',
        at: '2026-12-20T10:00:00Z',
        title: 'Interview invitation',
        detail: 'Verified · Acme & Co · Backend Intern',
        application_key: applicationKey,
        href: `/jobs/applications/${applicationKey}`,
      },
    ],
    next_cursor: null,
    total: 1,
    filters: { type: 'all', since: null },
  };
}

export function activityActionsModel(): V1ActivityViewModel {
  return {
    ...activityModel(),
    actions: [
      {
        timestamp: '2026-12-28T09:05:00Z',
        actor: 'owner@example.com',
        action: 'drop',
        target: '11',
        ok: true,
        error_code: null,
        note: 'not a fit',
        idempotency_key: 'key-2',
      },
      {
        timestamp: '2026-12-28T09:00:00Z',
        actor: 'local',
        action: 'hold',
        target: 'TikTok',
        ok: false,
        error_code: 'validation_failed',
        note: 'until date was malformed',
        idempotency_key: 'key-1',
      },
    ],
  };
}
