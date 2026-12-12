"""Race regression using the disposable PostgreSQL suite, not a runtime DB."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest


@pytest.mark.parametrize("seed", [False, True])
def test_older_observation_cannot_overwrite_a_concurrent_winner(pg, seed):
    import database
    import scanner_engine as engine

    if seed:
        with database.get_db_connection() as conn:
            engine.store_quote(conn.cursor(), "TEST", 100, "2026-01-02T15:00:00Z", "seed")

    attempting_write = Event()

    def lagging_writer():
        with database.get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute("SET LOCAL lock_timeout = '5s'")
            execute = cur.execute

            def observed_execute(sql, params=None):
                if sql.lstrip().upper().startswith(("INSERT", "UPDATE")):
                    attempting_write.set()
                return execute(sql, params)

            cur.execute = observed_execute
            return engine.store_quote(cur, "TEST", 101, "2026-01-02T15:01:00Z", "older")

    with ThreadPoolExecutor(max_workers=1) as pool:
        with database.get_db_connection() as winner:
            written = engine.store_quote(winner.cursor(), "TEST", 102, "2026-01-02T15:02:00Z", "newer")
            pending = pool.submit(lagging_writer)
            assert attempting_write.wait(timeout=10), "competing writer never reached mutation"
        changed = pending.result(timeout=10)

    with database.get_db_connection() as conn:
        row = conn.execute("SELECT price, source FROM scanner_quotes WHERE ticker=?", ("TEST",)).fetchone()
        assert (row["price"], row["source"]) == (102, "newer")
    assert written is True
    assert changed is False
