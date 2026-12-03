-- Frozen workspace schema from Archivist 2.2.0, e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6.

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
CREATE TABLE destinations(id TEXT PRIMARY KEY, label TEXT NOT NULL, path TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, identity TEXT NOT NULL, capacity INTEGER, max_file INTEGER, reserve INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE replicas(id TEXT PRIMARY KEY, build_id TEXT, destination_id TEXT, path TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE operations(id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL, arguments TEXT NOT NULL, result TEXT, error TEXT);
CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE measurements(id TEXT PRIMARY KEY,plan_id TEXT NOT NULL,package_id TEXT NOT NULL,created TEXT NOT NULL,report TEXT NOT NULL);
CREATE TABLE legacy_refs(kind TEXT NOT NULL, legacy_id TEXT NOT NULL, new_id TEXT NOT NULL, fingerprint TEXT, PRIMARY KEY(kind,legacy_id));
