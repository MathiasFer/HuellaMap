-- Accounts are Keycloak subjects (UUID). No names, emails or roles of people are stored here.
CREATE TABLE organization (
    id uuid PRIMARY KEY,
    name varchar(120) NOT NULL,
    kind varchar(24) NOT NULL CHECK (kind IN ('SHELTER', 'RESCUE_GROUP', 'VETERINARY', 'PUBLIC_ENTITY', 'OTHER')),
    locality varchar(100) NOT NULL,
    website varchar(200),
    about varchar(1000),
    status varchar(16) NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'SUSPENDED')),
    webhook_url varchar(500),
    webhook_secret_version integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX organization_name_unique ON organization (lower(name)) WHERE status <> 'REJECTED';
CREATE INDEX organization_status ON organization (status, created_at);

CREATE TABLE membership (
    organization_id uuid NOT NULL REFERENCES organization (id),
    account_id uuid NOT NULL,
    role varchar(16) NOT NULL CHECK (role IN ('OWNER', 'MEMBER')),
    joined_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (organization_id, account_id)
);
CREATE INDEX membership_account ON membership (account_id);

-- Only the hash of the code is stored. A code works once.
CREATE TABLE invitation (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization (id),
    code_hash char(64) NOT NULL UNIQUE,
    created_by uuid NOT NULL,
    expires_at timestamptz NOT NULL,
    accepted_by uuid,
    accepted_at timestamptz
);
CREATE INDEX invitation_organization ON invitation (organization_id);

CREATE TABLE organization_decision (
    id bigserial PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES organization (id),
    old_status varchar(16) NOT NULL,
    new_status varchar(16) NOT NULL,
    actor_id uuid NOT NULL,
    reason varchar(500),
    decided_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE batch (
    organization_id uuid NOT NULL REFERENCES organization (id),
    id uuid NOT NULL,
    submitted_by uuid NOT NULL,
    sha256 char(64) NOT NULL,
    object_key varchar(200),
    status varchar(16) NOT NULL CHECK (status IN ('QUEUED', 'PROCESSING', 'COMPLETED', 'FAILED', 'CANCELLED')),
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    PRIMARY KEY (organization_id, id),
    -- The same file under another id would repeat every report.
    CONSTRAINT batch_file_unique UNIQUE (organization_id, sha256)
);

CREATE TABLE batch_row (
    organization_id uuid NOT NULL,
    batch_id uuid NOT NULL,
    row_number integer NOT NULL,
    status varchar(16) NOT NULL CHECK (status IN ('PENDING', 'CREATED', 'REJECTED')),
    report_id uuid,
    -- Field names and codes. Never the submitted text.
    errors jsonb,
    PRIMARY KEY (organization_id, batch_id, row_number),
    FOREIGN KEY (organization_id, batch_id) REFERENCES batch (organization_id, id) ON DELETE CASCADE
);

CREATE TABLE report_export (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES organization (id),
    requested_by uuid NOT NULL,
    filters jsonb NOT NULL,
    status varchar(16) NOT NULL DEFAULT 'QUEUED' CHECK (status IN ('QUEUED', 'READY', 'FAILED', 'CANCELLED', 'EXPIRED')),
    object_key varchar(200),
    items integer,
    truncated boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);
CREATE INDEX report_export_organization ON report_export (organization_id, created_at DESC);

CREATE TABLE quota_usage (
    organization_id uuid NOT NULL REFERENCES organization (id),
    day date NOT NULL,
    kind varchar(16) NOT NULL,
    used integer NOT NULL,
    PRIMARY KEY (organization_id, day, kind)
);

CREATE TABLE webhook_delivery (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES organization (id),
    event varchar(40) NOT NULL,
    body text NOT NULL,
    status varchar(16) NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'DELIVERED', 'FAILED', 'CANCELLED')),
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);

-- Pending work, written in the same transaction as the change that needs it. Claiming an item moves
-- due_at forward and increases "delivery", so an interrupted attempt repeats and an old one is ignored.
CREATE TABLE work_item (
    kind varchar(16) NOT NULL CHECK (kind IN ('BATCH', 'EXPORT', 'WEBHOOK')),
    organization_id uuid NOT NULL REFERENCES organization (id),
    target_id uuid NOT NULL,
    due_at timestamptz NOT NULL DEFAULT now(),
    delivery integer NOT NULL DEFAULT 0,
    failures integer NOT NULL DEFAULT 0,
    PRIMARY KEY (kind, organization_id, target_id)
);
CREATE INDEX work_item_due ON work_item (kind, due_at);
