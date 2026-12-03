-- Frozen schema 3 before the 2.4 workspace upgrade.

CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE sources(id TEXT PRIMARY KEY, label TEXT NOT NULL, root TEXT NOT NULL, identity TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE snapshots(id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id), state TEXT NOT NULL, backend TEXT NOT NULL, started TEXT NOT NULL, completed TEXT, fingerprint TEXT, provenance TEXT NOT NULL, counts TEXT NOT NULL DEFAULT '{}');
CREATE TABLE nodes(id INTEGER PRIMARY KEY, snapshot_id TEXT NOT NULL REFERENCES snapshots(id), parent INTEGER REFERENCES nodes(id), name TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('file','directory','link','special')), size INTEGER NOT NULL DEFAULT 0 CHECK(size>=0), mtime_ns INTEGER, ctime_ns INTEGER, mode INTEGER, device TEXT, inode TEXT, attributes INTEGER NOT NULL DEFAULT 0, eligible INTEGER NOT NULL CHECK(eligible IN (0,1)), extension TEXT NOT NULL DEFAULT '', class TEXT NOT NULL DEFAULT 'unknown', sha256 TEXT, inferred INTEGER NOT NULL DEFAULT 0, total_bytes INTEGER NOT NULL DEFAULT 0, total_files INTEGER NOT NULL DEFAULT 0, total_cost INTEGER NOT NULL DEFAULT 0, text_bytes INTEGER NOT NULL DEFAULT 0, digest BLOB, UNIQUE(snapshot_id,parent,name));
CREATE UNIQUE INDEX node_root ON nodes(snapshot_id) WHERE parent IS NULL;
CREATE INDEX node_children ON nodes(parent,kind,name);
CREATE INDEX node_scan ON nodes(snapshot_id,kind,eligible);
CREATE TABLE issues(id INTEGER PRIMARY KEY, snapshot_id TEXT NOT NULL REFERENCES snapshots(id), node_id INTEGER, path TEXT NOT NULL, severity TEXT NOT NULL, code TEXT NOT NULL, detail TEXT NOT NULL);
CREATE INDEX issue_scan ON issues(snapshot_id);
CREATE TABLE plans(id TEXT PRIMARY KEY, label TEXT NOT NULL, created TEXT NOT NULL, policy TEXT NOT NULL, fingerprint TEXT NOT NULL, parent_plan TEXT, state TEXT NOT NULL, counts TEXT NOT NULL, provenance TEXT NOT NULL);
CREATE TABLE plan_sources(plan_id TEXT NOT NULL REFERENCES plans(id), snapshot_id TEXT NOT NULL REFERENCES snapshots(id), namespace TEXT NOT NULL, PRIMARY KEY(plan_id,snapshot_id), UNIQUE(plan_id,namespace));
CREATE TABLE packages(plan_id TEXT NOT NULL REFERENCES plans(id), id TEXT NOT NULL, logical_id TEXT NOT NULL, snapshot_id TEXT NOT NULL REFERENCES snapshots(id), kind TEXT NOT NULL, anchor TEXT NOT NULL, reason TEXT NOT NULL, codec TEXT NOT NULL, level INTEGER NOT NULL, logical_bytes INTEGER NOT NULL, estimated_bytes INTEGER NOT NULL, file_count INTEGER NOT NULL, dir_count INTEGER NOT NULL, status TEXT NOT NULL, PRIMARY KEY(plan_id,id));
CREATE TABLE members(plan_id TEXT NOT NULL, node_id INTEGER NOT NULL REFERENCES nodes(id), package_id TEXT NOT NULL, PRIMARY KEY(plan_id,node_id), FOREIGN KEY(plan_id,package_id) REFERENCES packages(plan_id,id));
CREATE INDEX package_members ON members(plan_id,package_id,node_id);
CREATE TABLE builds(id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES plans(id), path TEXT NOT NULL UNIQUE, state TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE destinations(id TEXT PRIMARY KEY, label TEXT NOT NULL, path TEXT NOT NULL, kind TEXT NOT NULL, identity TEXT NOT NULL, capacity INTEGER, max_file INTEGER, reserve INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE replicas(id TEXT PRIMARY KEY, build_id TEXT, destination_id TEXT, path TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE operations(id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL, arguments TEXT NOT NULL, result TEXT, error TEXT);
CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE measurements(id TEXT PRIMARY KEY,plan_id TEXT NOT NULL,package_id TEXT NOT NULL,created TEXT NOT NULL,report TEXT NOT NULL);
CREATE TABLE legacy_refs(kind TEXT NOT NULL, legacy_id TEXT NOT NULL, new_id TEXT NOT NULL, fingerprint TEXT, PRIMARY KEY(kind,legacy_id));

CREATE TABLE volumes (
 id TEXT PRIMARY KEY REFERENCES destinations(id),
 kind TEXT NOT NULL,
 label TEXT NOT NULL,
 media_id TEXT,
 recording_format TEXT NOT NULL,
 marker_sha256 TEXT NOT NULL,
 created TEXT NOT NULL
);
CREATE TABLE volume_attachments (
 id TEXT PRIMARY KEY,
 volume_id TEXT NOT NULL REFERENCES volumes(id),
 path TEXT NOT NULL,
 identity TEXT NOT NULL,
 attached TEXT NOT NULL,
 detached TEXT
);
CREATE UNIQUE INDEX active_volume_path ON volume_attachments(path) WHERE detached IS NULL;
CREATE UNIQUE INDEX active_volume_id ON volume_attachments(volume_id) WHERE detached IS NULL;
CREATE INDEX attachment_history ON volume_attachments(volume_id,attached);
CREATE TABLE artifact_locations (
 id TEXT PRIMARY KEY,
 plan_id TEXT NOT NULL REFERENCES plans(id),
 package_id TEXT NOT NULL,
 build_id TEXT REFERENCES builds(id),
 volume_id TEXT REFERENCES volumes(id),
 root TEXT NOT NULL,
 artifact_sha256 TEXT NOT NULL,
 artifact_bytes INTEGER NOT NULL CHECK(artifact_bytes>=0),
 receipt_sha256 TEXT NOT NULL,
 footprint_bytes INTEGER NOT NULL CHECK(footprint_bytes>=0),
 observed TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('VERIFIED','HISTORICAL','RETIRED')),
 detail TEXT NOT NULL,
 UNIQUE(root,plan_id,package_id),
 FOREIGN KEY(plan_id,package_id) REFERENCES packages(plan_id,id)
);
CREATE INDEX artifact_lookup ON artifact_locations(plan_id,package_id,state);
CREATE TABLE staging_pools (
 id TEXT PRIMARY KEY,
 label TEXT NOT NULL,
 policy TEXT NOT NULL,
 created TEXT NOT NULL,
 revision INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE staging_members (
 pool_id TEXT NOT NULL REFERENCES staging_pools(id),
 volume_id TEXT NOT NULL REFERENCES volumes(id),
 root TEXT NOT NULL,
 capacity_domain TEXT NOT NULL,
 reserve INTEGER NOT NULL CHECK(reserve>=0),
 enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
 PRIMARY KEY(pool_id,volume_id),
 UNIQUE(root)
);
CREATE TABLE staging_reservations (
 id TEXT PRIMARY KEY,
 pool_id TEXT NOT NULL REFERENCES staging_pools(id),
 volume_id TEXT NOT NULL REFERENCES volumes(id),
 plan_id TEXT NOT NULL REFERENCES plans(id),
 package_id TEXT NOT NULL,
 bytes INTEGER NOT NULL CHECK(bytes>=0),
 state TEXT NOT NULL CHECK(state IN ('RESERVED','BUILDING','VERIFIED','RELEASED','FAILED')),
 created TEXT NOT NULL,
 updated TEXT NOT NULL,
 detail TEXT NOT NULL,
 FOREIGN KEY(plan_id,package_id) REFERENCES packages(plan_id,id)
);
CREATE UNIQUE INDEX active_package_reservation ON staging_reservations(pool_id,plan_id,package_id,volume_id)
 WHERE state IN ('RESERVED','BUILDING');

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

CREATE TABLE build_generations (
 build_id TEXT NOT NULL REFERENCES builds(id),
 generation INTEGER NOT NULL CHECK(generation>0),
 catalogue_sha256 TEXT NOT NULL CHECK(length(catalogue_sha256)=64),
 packages INTEGER NOT NULL CHECK(packages>=0),
 path TEXT NOT NULL,
 observed TEXT NOT NULL,
 basis TEXT NOT NULL,
 PRIMARY KEY(build_id,generation),
 UNIQUE(build_id,catalogue_sha256)
);
CREATE TABLE build_accepted_packages (
 build_id TEXT NOT NULL REFERENCES builds(id),
 package_id TEXT NOT NULL,
 receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256)=64),
 artifact_sha256 TEXT NOT NULL CHECK(length(artifact_sha256)=64),
 PRIMARY KEY(build_id,package_id)
);
CREATE TABLE replica_verification_events (
 operation_id TEXT PRIMARY KEY REFERENCES operations(id),
 replica_id TEXT NOT NULL REFERENCES replicas(id),
 created TEXT NOT NULL
);
CREATE INDEX replica_verification_lookup ON replica_verification_events(replica_id,created,operation_id);
