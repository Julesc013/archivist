"""Build a test-only schema 4/5/6 inventory using the frozen physical layout."""

from pathlib import Path


def legacy_issues(db):
    from archivist import issue_schema

    sql = (Path(__file__).parent / "fixtures/workspace-v3.sql").read_text()
    db.executescript(sql[sql.index("CREATE TABLE issues") : sql.index("CREATE TABLE plans")])
    db.execute("INSERT INTO issues " + issue_schema.ROWS)
    db.execute("DROP TABLE issue_records")
    db.execute("DROP TABLE issue_groups")
    db.commit()


def legacy_nodes(db, version):
    assert version in (4, 5, 6)
    legacy_issues(db)
    sql = (Path(__file__).parent / "fixtures/workspace-v3.sql").read_text()
    ddl = sql[sql.index("CREATE TABLE nodes") : sql.index("CREATE TABLE issues")]
    db.execute("PRAGMA foreign_keys=OFF")
    member = sql[sql.index("CREATE TABLE members(") : sql.index("CREATE TABLE builds(")]
    db.execute("ALTER TABLE members RENAME TO current_members")
    db.execute("DROP INDEX package_members")
    for statement in member.split(";"):
        if statement.strip():
            db.execute(statement)
    db.execute("""
        INSERT INTO members
        SELECT k.plan_id,n.id,k.package_id FROM current_members m
        JOIN nodes n ON n.id BETWEEN m.node_id AND m.node_id+(m.span-1)
        JOIN owner_keys k ON k.id=m.package_key AND k.plan_key=m.plan_key
    """)
    db.execute("DROP TABLE current_members")
    db.execute("DROP TABLE owner_keys")
    db.execute("DROP TABLE plan_keys")
    if version == 6:
        db.execute("PRAGMA user_version=6")
        db.commit()
        return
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
