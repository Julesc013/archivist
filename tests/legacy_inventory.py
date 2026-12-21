"""Build a test-only schema 4/5 inventory using the frozen physical layout."""

from pathlib import Path


def legacy_nodes(db, version):
    assert version in (4, 5)
    sql = (Path(__file__).parent / "fixtures/workspace-v3.sql").read_text()
    ddl = sql[sql.index("CREATE TABLE nodes") : sql.index("CREATE TABLE issues")]
    db.execute("PRAGMA foreign_keys=OFF")
    db.execute(ddl.split(";")[0].replace("CREATE TABLE nodes(", "CREATE TABLE previous_nodes("))
    db.execute("""
        INSERT INTO previous_nodes
        SELECT n.id,k.snapshot_id,n.parent,n.name,n.kind,n.size,n.mtime_ns,n.ctime_ns,n.mode,
               n.device,n.inode,n.attributes,n.eligible,n.extension,n.class,
               CASE WHEN n.sha256 IS NOT NULL THEN lower(hex(n.sha256)) END,
               n.inferred,n.total_bytes,n.total_files,n.total_cost,n.text_bytes,n.digest
        FROM nodes n JOIN observation_keys k ON k.id=n.snapshot_key
    """)
    db.execute("DROP TABLE nodes")
    db.execute("DROP TABLE observation_keys")
    db.execute("ALTER TABLE previous_nodes RENAME TO nodes")
    for index in ddl.split(";")[1:]:
        if index.strip():
            db.execute(index)
    if version == 4:
        db.execute("DROP TABLE shared_packages")
    db.execute("PRAGMA user_version=" + str(version))
    db.commit()
