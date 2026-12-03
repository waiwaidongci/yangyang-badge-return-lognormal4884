CREATE TABLE staff (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE,
    active boolean NOT NULL DEFAULT true
);
CREATE TABLE sessions (
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    session_id text NOT NULL,
    desk text NOT NULL,
    return_wave text NOT NULL,
    items_returned integer NOT NULL,
    elapsed_seconds double precision NOT NULL,
    departed_seconds double precision,
    departed_source text CHECK (departed_source IN ('sighting','backfill')),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (dataset_id, session_id),
    CHECK (departed_seconds IS NULL OR departed_seconds >= elapsed_seconds),
    CHECK ((departed_seconds IS NULL) = (departed_source IS NULL))
);
CREATE INDEX sessions_lookup ON sessions (session_id);
CREATE TABLE leave_records (
    id uuid PRIMARY KEY,
    dataset_id uuid NOT NULL,
    session_id text NOT NULL,
    departed_seconds double precision NOT NULL,
    request_key text,
    created_by uuid NOT NULL REFERENCES users(id),
    received_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (dataset_id, session_id) REFERENCES sessions(dataset_id, session_id),
    UNIQUE (dataset_id, session_id),
    UNIQUE (created_by, request_key)
);
CREATE TABLE review_tasks (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id),
    dataset_id uuid NOT NULL,
    session_id text NOT NULL,
    desk text NOT NULL,
    return_wave text NOT NULL,
    walkthrough text NOT NULL,
    flagged_sessions integer NOT NULL,
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','watching','completed')),
    opened_by uuid REFERENCES users(id),
    opened_at timestamptz,
    completed_at timestamptz,
    final_dwell_seconds double precision,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, session_id),
    FOREIGN KEY (dataset_id, session_id) REFERENCES sessions(dataset_id, session_id),
    CHECK ((state = 'pending') = (opened_at IS NULL)),
    CHECK ((state = 'completed') = (completed_at IS NOT NULL))
);
CREATE INDEX review_tasks_watching ON review_tasks (dataset_id, session_id) WHERE state = 'watching';
CREATE TABLE insert_orders (
    id uuid PRIMARY KEY,
    dataset_id uuid NOT NULL,
    session_id text NOT NULL,
    staff_id uuid NOT NULL REFERENCES staff(id),
    release_id uuid NOT NULL REFERENCES runs(id),
    elapsed_seconds double precision NOT NULL,
    appointment_in_seconds double precision NOT NULL,
    accept_probability double precision NOT NULL,
    threshold double precision NOT NULL,
    accepted boolean NOT NULL,
    basis jsonb NOT NULL,
    request_key text,
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (dataset_id, session_id) REFERENCES sessions(dataset_id, session_id),
    UNIQUE (created_by, request_key)
);
CREATE TABLE appointments (
    id uuid PRIMARY KEY,
    order_id uuid NOT NULL UNIQUE REFERENCES insert_orders(id),
    dataset_id uuid NOT NULL,
    session_id text NOT NULL,
    owner_staff_id uuid NOT NULL REFERENCES staff(id),
    assignee_staff_id uuid REFERENCES staff(id),
    due_at timestamptz NOT NULL,
    state text NOT NULL DEFAULT 'scheduled' CHECK (state IN ('scheduled','kept','reassigned','missed')),
    decided_at timestamptz,
    decision jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (dataset_id, session_id) REFERENCES sessions(dataset_id, session_id),
    CHECK ((state = 'scheduled') = (decided_at IS NULL))
);
CREATE INDEX appointments_due ON appointments (state, due_at) WHERE state = 'scheduled';
-- A colleague covers at most one reassigned appointment at a time.
CREATE UNIQUE INDEX appointments_single_cover ON appointments (assignee_staff_id) WHERE state = 'reassigned';
