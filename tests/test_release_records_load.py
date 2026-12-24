"""The release records load once per process, even when the startup warmups and a first request ask at the same time."""
import threading
import time

from recipe_wrangler.services.adaptation import nutrition_adaptation as na
from recipe_wrangler.services.adaptation import simulate


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows


class _Connection:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def begin(self):
        return self

    def execute(self, statement, params=None):
        sql = str(statement)
        self.log.append(sql)
        if sql.lstrip().lower().startswith('select'):
            time.sleep(0.2)  # long enough for every thread to arrive while the first load runs
            return _Result([{'collection': 'c', 'candidate_id': 'x', 'label': 'Pasta', 'dataset': 'd', 'v': {}, 'f': {}}])
        return _Result([])


class _Engine:
    def __init__(self, log):
        self.log = log

    def connect(self):
        return _Connection(self.log)


def test_concurrent_callers_share_one_load(monkeypatch):
    log = []
    monkeypatch.setattr('recipe_wrangler.utils.nutrition_postgres.get_engine', lambda: _Engine(log))
    monkeypatch.setattr(na, '_RECORDS', {})
    results = []
    threads = [threading.Thread(target=lambda: results.append(na.release_records('r1'))) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(1 for sql in log if sql.lstrip().lower().startswith('select')) == 1
    assert len(results) == 4 and all(r is results[0] for r in results)


def test_the_load_uses_the_configured_timeout(monkeypatch):
    log = []
    monkeypatch.setattr('recipe_wrangler.utils.nutrition_postgres.get_engine', lambda: _Engine(log))
    monkeypatch.setattr(na, '_RECORDS', {})
    monkeypatch.setattr(na, 'RECORDS_TIMEOUT_S', 300)
    na.release_records('r2')
    assert "SET LOCAL statement_timeout='300s'" in log


def test_usage_counts_once_for_concurrent_callers(monkeypatch):
    calls = []

    def slow_count(release_id):
        calls.append(release_id)
        time.sleep(0.2)
        return {'x': 1}

    # The warmup and the background loader count through load_usage, one at a
    # time; requests never wait on it (they get NotReady, see test_adaptation_bounds).
    monkeypatch.setattr(simulate, '_USAGE', {})
    monkeypatch.setattr(simulate, '_count_usage', slow_count)
    threads = [threading.Thread(target=simulate.load_usage, args=('r1',)) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert calls == ['r1']
    assert simulate.usage('r1') == {'x': 1}
