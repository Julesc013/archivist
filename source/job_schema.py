"""Schema-only durable execution contract; imported by workspace migrations."""

JOB_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
 id TEXT PRIMARY KEY,
 protocol INTEGER NOT NULL DEFAULT 1 CHECK(protocol=1),
 action TEXT NOT NULL,
 arguments TEXT NOT NULL,
 settings_revision INTEGER,
 settings_origins TEXT NOT NULL,
 intent_digest TEXT NOT NULL,
 idempotency_key TEXT UNIQUE,
 state TEXT NOT NULL CHECK(state IN
  ('QUEUED','RUNNING','WAITING','PAUSED','CANCELLED','INTERRUPTED','FAILED','COMPLETE')),
 control TEXT CHECK(control IN ('PAUSE','CANCEL')),
 created TEXT NOT NULL,
 updated TEXT NOT NULL,
 completed TEXT,
 attempt_count INTEGER NOT NULL DEFAULT 0,
 control_generation INTEGER NOT NULL DEFAULT 1 CHECK(control_generation>=1),
 local_authority INTEGER NOT NULL DEFAULT 1 CHECK(local_authority IN (0,1)),
 progress TEXT NOT NULL DEFAULT '{}',
 result TEXT,
 error TEXT,
 wait_reason TEXT
);
CREATE INDEX IF NOT EXISTS jobs_state_created ON jobs(state,created,id);
CREATE TABLE IF NOT EXISTS job_attempts (
 id TEXT PRIMARY KEY,
 job_id TEXT NOT NULL REFERENCES jobs(id),
 ordinal INTEGER NOT NULL,
 owner TEXT NOT NULL,
 state TEXT NOT NULL,
 started TEXT NOT NULL,
 completed TEXT,
 error TEXT,
 UNIQUE(job_id,ordinal)
);
CREATE TABLE IF NOT EXISTS job_steps (
 id INTEGER PRIMARY KEY,
 job_id TEXT NOT NULL REFERENCES jobs(id),
 attempt_id TEXT NOT NULL REFERENCES job_attempts(id),
 ordinal INTEGER NOT NULL,
 phase TEXT NOT NULL,
 unit TEXT NOT NULL,
 total INTEGER,
 done INTEGER NOT NULL DEFAULT 0,
 state TEXT NOT NULL,
 started TEXT NOT NULL,
 updated TEXT NOT NULL,
 UNIQUE(attempt_id,ordinal)
);
CREATE TABLE IF NOT EXISTS job_events (
 cursor INTEGER PRIMARY KEY AUTOINCREMENT,
 job_id TEXT NOT NULL REFERENCES jobs(id),
 attempt_id TEXT REFERENCES job_attempts(id),
 created TEXT NOT NULL,
 kind TEXT NOT NULL,
 data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS job_events_job_cursor ON job_events(job_id,cursor);
CREATE INDEX IF NOT EXISTS job_steps_attempt ON job_steps(attempt_id,ordinal);
CREATE TABLE IF NOT EXISTS job_control_receipts (
 request_id TEXT PRIMARY KEY,
 job_id TEXT NOT NULL REFERENCES jobs(id),
 generation INTEGER NOT NULL,
 request TEXT NOT NULL CHECK(request IN ('PAUSE','CANCEL')),
 created TEXT NOT NULL,
 audited TEXT NOT NULL
);
"""
