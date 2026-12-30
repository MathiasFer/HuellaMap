-- HM-80: external posts that Deduplication assessed. Only new tables, so the previous version keeps working.
CREATE TABLE external_post (
    post_id uuid PRIMARY KEY,
    event_id uuid NOT NULL,
    correlation_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    state varchar(16) NOT NULL DEFAULT 'PENDING'
        CHECK (state IN ('PENDING', 'PUBLISHED', 'SOURCE_ADDED', 'REJECTED', 'WITHDRAWN')),
    needs_review boolean NOT NULL,
    result varchar(24) NOT NULL,
    duplicate_kind varchar(16),
    duplicate_id uuid,
    -- What the policy would do, also while automatic publication is disabled.
    policy_action varchar(16) NOT NULL CHECK (policy_action IN ('PUBLISH', 'ADD_SOURCE', 'REVIEW')),
    policy_version varchar(20) NOT NULL,
    reasons jsonb NOT NULL,
    matches jsonb NOT NULL,
    versions jsonb NOT NULL,
    proposal jsonb,
    sources jsonb NOT NULL,
    posted_at timestamptz NOT NULL,
    report_id uuid REFERENCES reports(id) ON DELETE SET NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    -- A withdrawn post keeps its identifier, so that it is not published again, but not its content.
    CHECK (state <> 'WITHDRAWN' OR (proposal IS NULL AND sources = '[]'::jsonb))
);
CREATE INDEX external_post_review_idx ON external_post (received_at, post_id) WHERE needs_review;

CREATE TABLE external_post_decision (
    id bigserial PRIMARY KEY,
    post_id uuid NOT NULL REFERENCES external_post(post_id),
    revision integer NOT NULL,
    action varchar(16) NOT NULL,
    report_id uuid,
    automatic boolean NOT NULL,
    actor_id uuid NOT NULL,
    note varchar(1000) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX external_post_decision_post_idx ON external_post_decision (post_id, id);

-- At most one report for each post. It is written before the report, in the same transaction, because the event of the report needs it.
CREATE TABLE external_report (
    report_id uuid PRIMARY KEY REFERENCES reports(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
    post_id uuid NOT NULL UNIQUE REFERENCES external_post(post_id)
);

CREATE TABLE report_source (
    report_id uuid NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    url varchar(2048) NOT NULL,
    platform varchar(24) NOT NULL,
    name varchar(120),
    published_at timestamptz NOT NULL,
    post_id uuid NOT NULL REFERENCES external_post(post_id),
    PRIMARY KEY (report_id, url)
);

-- A FOUND or SIGHTED case that may be the animal of another report. They are never merged.
CREATE TABLE related_report (
    report_id uuid NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    related_id uuid NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    PRIMARY KEY (report_id, related_id),
    CHECK (report_id <> related_id)
);

CREATE TABLE external_setting (
    id boolean PRIMARY KEY DEFAULT true CHECK (id),
    auto_publish boolean NOT NULL DEFAULT false,
    updated_by uuid,
    updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO external_setting DEFAULT VALUES;
