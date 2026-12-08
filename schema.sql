-- Clinic Appointment Scheduling: schema (idempotent: safe to re-run)
-- Needs PostgreSQL 11+. btree_gist lets the overlap constraint mix "=" on provider_id with "&&" on time ranges.
-- If this errors on Supabase: Dashboard -> Database -> Extensions -> enable btree_gist.

CREATE EXTENSION IF NOT EXISTS btree_gist;

-- ---------------------------------------------------------------- users
CREATE TABLE IF NOT EXISTS users (
    id            SERIAL PRIMARY KEY,
    email         TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    name          TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('front_desk', 'provider')),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_idx ON users (lower(email));

-- --------------------------------------------------------- appointments
-- One table for the whole lifecycle: a slot is an 'open' appointment; booking updates the SAME row.
CREATE TABLE IF NOT EXISTS appointments (
    id                  SERIAL PRIMARY KEY,
    provider_id         INTEGER NOT NULL REFERENCES users(id),
    start_time          TIMESTAMPTZ NOT NULL,
    end_time            TIMESTAMPTZ NOT NULL,
    status              TEXT NOT NULL DEFAULT 'open'
                        CHECK (status IN ('open','requested','confirmed','checked_in','completed','no_show','cancelled')),
    patient_name        TEXT,
    patient_contact     TEXT,
    cancellation_reason TEXT,
    archived_at         TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT appointments_time_order CHECK (end_time > start_time),
    -- Anything booked must carry a patient name (open slots and cancelled open slots may not).
    CONSTRAINT appointments_patient_required CHECK (status IN ('open','cancelled') OR patient_name IS NOT NULL),
    -- DB-level backstop for the "cancel needs a reason" rule (the service layer gives the friendly 400).
    CONSTRAINT appointments_cancel_reason CHECK (
        status <> 'cancelled' OR length(btrim(coalesce(cancellation_reason, ''))) > 0),
    -- A provider cannot have two live slots that overlap. Archived and cancelled slots are ignored,
    -- so they never block rebooking that time. Ranges are [start, end): back-to-back slots are fine.
    CONSTRAINT appointments_no_overlap EXCLUDE USING gist (
        provider_id WITH =,
        tstzrange(start_time, end_time) WITH &&
    ) WHERE (archived_at IS NULL AND status <> 'cancelled')
);
CREATE INDEX IF NOT EXISTS appointments_provider_start_idx ON appointments (provider_id, start_time);
CREATE INDEX IF NOT EXISTS appointments_start_idx          ON appointments (start_time);
CREATE INDEX IF NOT EXISTS appointments_status_idx         ON appointments (status);
-- Keeps the unconfirmed-alert query cheap.
CREATE INDEX IF NOT EXISTS appointments_requested_idx      ON appointments (start_time)
    WHERE status = 'requested' AND archived_at IS NULL;

-- ------------------------------------------------------- staff_messages
CREATE TABLE IF NOT EXISTS staff_messages (
    id             SERIAL PRIMARY KEY,
    sender_id      INTEGER NOT NULL REFERENCES users(id),
    recipient_id   INTEGER NOT NULL REFERENCES users(id),
    appointment_id INTEGER REFERENCES appointments(id) ON DELETE SET NULL,
    subject        TEXT NOT NULL CHECK (length(btrim(subject)) > 0),
    body           TEXT NOT NULL CHECK (length(btrim(body)) > 0),
    read_at        TIMESTAMPTZ,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS staff_messages_recipient_idx ON staff_messages (recipient_id, read_at, created_at DESC);
CREATE INDEX IF NOT EXISTS staff_messages_sender_idx    ON staff_messages (sender_id, created_at DESC);

-- ------------------------------------------------ appointment_care_team
-- Supporting providers (many-to-many). The owning provider stays in appointments.provider_id.
CREATE TABLE IF NOT EXISTS appointment_care_team (
    appointment_id INTEGER NOT NULL REFERENCES appointments(id),
    provider_id    INTEGER NOT NULL REFERENCES users(id),
    assigned_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (appointment_id, provider_id)
);
CREATE INDEX IF NOT EXISTS care_team_provider_idx ON appointment_care_team (provider_id);

-- ---------------------------------------------------------- visit_notes
CREATE TABLE IF NOT EXISTS visit_notes (
    id             SERIAL PRIMARY KEY,
    appointment_id INTEGER NOT NULL REFERENCES appointments(id),
    author_id      INTEGER NOT NULL REFERENCES users(id),
    content        TEXT NOT NULL CHECK (length(btrim(content)) > 0),
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS visit_notes_appt_idx ON visit_notes (appointment_id, created_at);

-- --------------------------------------------------- appointment_events
-- Append-only timeline. Convention used by seed.py and the services:
--   event_type 'slot_created'    metadata {provider_id, start_time, end_time}
--   event_type 'status_changed'  metadata {from, to, reason?, ...}
--   (later sessions add 'care_team_added', 'note_added', ... )
CREATE TABLE IF NOT EXISTS appointment_events (
    id             BIGSERIAL PRIMARY KEY,
    appointment_id INTEGER NOT NULL REFERENCES appointments(id),
    actor_id       INTEGER REFERENCES users(id),
    event_type     TEXT NOT NULL,
    metadata       JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS events_appt_idx ON appointment_events (appointment_id, created_at, id);

-- Immutability enforced by the database too, not just by having no UPDATE/DELETE routes.
CREATE OR REPLACE FUNCTION forbid_event_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'appointment_events is append-only: % is not allowed', TG_OP;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS appointment_events_immutable ON appointment_events;
CREATE TRIGGER appointment_events_immutable
    BEFORE UPDATE OR DELETE ON appointment_events
    FOR EACH ROW EXECUTE FUNCTION forbid_event_mutation();

DROP TRIGGER IF EXISTS appointment_events_no_truncate ON appointment_events;
CREATE TRIGGER appointment_events_no_truncate
    BEFORE TRUNCATE ON appointment_events
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_event_mutation();

-- ----------------------------------------------------- alert_dismissals
CREATE TABLE IF NOT EXISTS alert_dismissals (
    id             SERIAL PRIMARY KEY,
    appointment_id INTEGER NOT NULL REFERENCES appointments(id),
    dismissed_by   INTEGER NOT NULL REFERENCES users(id),
    dismissed_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    window_tier    TEXT NOT NULL CHECK (window_tier IN ('24h', '1h')),
    UNIQUE (appointment_id, window_tier)
);
