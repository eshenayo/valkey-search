"""Bulk deletes on ALGORITHM SVS_VAMANA.

A compaction blocks its index and takes every slot deleted in SVS, and a fork
waits for a running one on the main thread, so the module passes deletes to
SVS a batch at a time and queues the rest (INFO `svs_deletes_waiting`). These
tests delete most of an index in one burst, as a key expiry wave or a bulk
cleanup would, and check that searches never return a deleted key, that the
queue drains, that BGSAVE and SHUTDOWN during the burst keep the server
responsive, that a reload with deletes still queued doesn't bring them back,
and that an eviction burst behaves the same way.
"""

import struct
import threading
import time

import numpy as np
from valkey.client import Valkey

from ft_info_parser import FTInfoParser
from valkey_search_test_case import ValkeySearchTestCaseDebugMode
from valkeytestframework.conftest import resource_port_tracker
from util import waiters

DIM = 16
KEYS = 8000
DELETES = 6000  # many batches past the trigger
K = 10

# Deletes every key named in the ids string in one call, so they all queue at
# once.
DELETE_SCRIPT = (
    "local n = 0 "
    "for id in string.gmatch(ARGV[1], '%d+') do "
    "  n = n + redis.call('DEL', 'k:' .. id) "
    "end "
    "return n"
)


def _vectors(n=KEYS, seed=11):
    return np.random.default_rng(seed).standard_normal((n, DIM)).astype(
        np.float32
    )


def _load(client: Valkey, vectors) -> None:
    params = ["TYPE", "FLOAT32", "DIM", str(DIM), "DISTANCE_METRIC", "L2"]
    client.execute_command(
        "FT.CREATE", "idx", "ON", "HASH", "PREFIX", "1", "k:",
        "SCHEMA", "v", "VECTOR", "SVS_VAMANA", str(len(params)), *params,
    )
    pipe = client.pipeline(transaction=False)
    for i, v in enumerate(vectors):
        pipe.hset(f"k:{i}", "v", v.tobytes())
        if i % 1000 == 999:
            pipe.execute()
    pipe.execute()
    waiters.wait_for_equal(lambda: _num_docs(client), len(vectors),
                           timeout=60)


def _num_docs(client: Valkey) -> int:
    return FTInfoParser(client.execute_command("FT.INFO", "idx")).num_docs


def _deleted_slots(client: Valkey) -> int:
    index = FTInfoParser(
        client.execute_command("FT.INFO", "idx")
    ).attributes[0]["index"]
    return int(index["algorithm"].get("deleted_slots", 0))


def _waiting(client: Valkey) -> int:
    return int(client.info("SEARCH")["search_svs_deletes_waiting"])


def _bulk_delete(client: Valkey, ids) -> int:
    return client.eval(DELETE_SCRIPT, 0, " ".join(str(i) for i in ids))


def _knn_keys(client: Valkey, vector) -> list:
    reply = client.execute_command(
        "FT.SEARCH", "idx", f"*=>[KNN {K} @v $q]", "PARAMS", "2", "q",
        vector.tobytes(), "NOCONTENT", "DIALECT", "2",
    )
    return [k.decode() for k in reply[1:]]


def _check_searches(client: Valkey, vectors, deleted: set, live: int,
                    queries=40) -> None:
    """KNN searches return min(K, live) keys, none of them deleted."""
    for q in range(queries):
        keys = _knn_keys(client, vectors[(q * 97) % len(vectors)])
        assert len(keys) == min(K, live), keys
        bad = [k for k in keys if k in deleted]
        assert not bad, f"deleted keys in results: {bad}"


def _wait_drained(client: Valkey) -> None:
    """The queue empties and passes bring the deleted slots under a batch."""
    waiters.wait_for_true(lambda: _waiting(client) == 0, timeout=120)
    waiters.wait_for_true(lambda: _deleted_slots(client) < 1024, timeout=120)


class _PingLatency:
    """PINGs every 10 ms from its own connection; records the slowest.

    A failed PING fails the test when the block exits.
    """

    def __init__(self, client: Valkey):
        self._client = client
        self._stop = threading.Event()
        self.max_s = 0.0
        self.error = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop.is_set():
            t = time.monotonic()
            try:
                self._client.ping()
            except Exception as e:
                self.error = e
                return
            self.max_s = max(self.max_s, time.monotonic() - t)
            time.sleep(0.01)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(timeout=10)
        if exc[0] is None and self.error is not None:
            raise AssertionError(f"PING failed: {self.error!r}")


class TestSvsBulkDelete(ValkeySearchTestCaseDebugMode):

    def test_bulk_delete_never_returns_deleted_keys(self):
        client: Valkey = self.client
        vectors = _vectors()
        _load(client, vectors)
        ids = np.random.default_rng(3).permutation(KEYS)[:DELETES]
        deleted = {f"k:{i}" for i in ids}
        assert _bulk_delete(client, ids) == DELETES
        # While the queue drains, and after.
        _check_searches(client, vectors, deleted, KEYS - DELETES)
        _wait_drained(client)
        _check_searches(client, vectors, deleted, KEYS - DELETES)
        assert _num_docs(client) == KEYS - DELETES

    def test_bgsave_during_bulk_delete(self):
        client: Valkey = self.client
        vectors = _vectors()
        _load(client, vectors)
        ids = np.random.default_rng(4).permutation(KEYS)[:DELETES]
        deleted = {f"k:{i}" for i in ids}
        client.set_response_callback("BGSAVE", lambda r, **kw: r)
        with _PingLatency(self.server.get_new_client()) as ping:
            assert _bulk_delete(client, ids) == DELETES
            assert b"started" in client.execute_command("BGSAVE").lower()
            self.server.wait_for_save_done(client)
            _wait_drained(client)
        assert ping.max_s < 2.0, f"PING took {ping.max_s:.2f} s"
        assert client.info("persistence")["rdb_last_bgsave_status"] == "ok"
        self.server.restart(remove_rdb=False)
        client = self.server.get_new_client()
        waiters.wait_for_true(
            lambda: _num_docs(client) == KEYS - DELETES, timeout=60)
        _check_searches(client, vectors, deleted, KEYS - DELETES)
        _wait_drained(client)

    def test_debug_reload_right_after_bulk_delete(self):
        client: Valkey = self.client
        vectors = _vectors()
        _load(client, vectors)
        ids = np.random.default_rng(5).permutation(KEYS)[:DELETES]
        deleted = {f"k:{i}" for i in ids}
        assert _bulk_delete(client, ids) == DELETES
        # Saves while deletes may still be queued.
        client.execute_command("DEBUG", "RELOAD")
        waiters.wait_for_true(
            lambda: _num_docs(client) == KEYS - DELETES, timeout=60)
        _check_searches(client, vectors, deleted, KEYS - DELETES)
        _wait_drained(client)
        _check_searches(client, vectors, deleted, KEYS - DELETES)

    def test_shutdown_during_bulk_delete(self):
        client: Valkey = self.client
        vectors = _vectors()
        _load(client, vectors)
        ids = np.random.default_rng(6).permutation(KEYS)[:DELETES]
        deleted = {f"k:{i}" for i in ids}
        assert _bulk_delete(client, ids) == DELETES
        start = time.monotonic()
        try:
            client.execute_command("SHUTDOWN", "SAVE")
        except Exception:
            pass  # the connection closes as the server exits
        waiters.wait_for_true(
            lambda: self.server.server.poll() is not None, timeout=30)
        assert self.server.server.returncode == 0
        assert time.monotonic() - start < 30
        self.server.restart(remove_rdb=False)
        client = self.server.get_new_client()
        waiters.wait_for_true(
            lambda: _num_docs(client) == KEYS - DELETES, timeout=60)
        _check_searches(client, vectors, deleted, KEYS - DELETES)
        _wait_drained(client)

    def test_eviction_burst(self):
        client: Valkey = self.client
        vectors = _vectors()
        _load(client, vectors)
        used = int(client.info("memory")["used_memory"])
        client.config_set("maxmemory-policy", "allkeys-random")
        with _PingLatency(self.server.get_new_client()) as ping:
            client.config_set("maxmemory", str(int(used * 0.8)))
            # Writes run the eviction until memory is under the limit (or
            # every key is gone: SVS frees deleted slots only as it
            # compacts).
            for i in range(200):
                try:
                    client.set(f"filler:{i}", "x")
                except Exception:
                    pass
            client.config_set("maxmemory", "0")
            _wait_drained(client)
        assert ping.max_s < 2.0, f"PING took {ping.max_s:.2f} s"
        live = {
            f"k:{i}" for i in range(KEYS) if client.exists(f"k:{i}")
        }
        deleted = {f"k:{i}" for i in range(KEYS)} - live
        assert _num_docs(client) == len(live)
        if live:
            _check_searches(client, vectors, deleted, len(live))
