import pytest
from pathlib import Path
import psycopg2
from src import database


@pytest.fixture(scope="session")
def pg(tmp_path_factory):
    pgserver = pytest.importorskip("pgserver")
    server = pgserver.get_server(tmp_path_factory.mktemp("postgres") / "data")
    try:
        with psycopg2.connect(server.get_uri()) as conn, conn.cursor() as cur:
            for sql in sorted(Path("database/flyway/sql/migrations").glob("V*.sql")):
                # Embedded Postgres omits the timezone database. Leave server settings alone.
                cur.execute(
                    "\n".join(
                        line
                        for line in sql.read_text(encoding="utf8").splitlines()
                        if not line.startswith("ALTER DATABASE postgres SET timezone")
                    )
                )
        conn.close()
        yield server.get_uri()
    finally:
        server.cleanup()


@pytest.fixture
def store(pg, monkeypatch):
    def connect():
        return psycopg2.connect(
            pg, options="-c search_path=volleyball_uploader,pg_catalog"
        )

    monkeypatch.setattr(database, "connect", connect)
    with database.transaction() as cur:
        cur.execute("TRUNCATE uploads, playlists, events, discovery_scans CASCADE")
    return database
