"""Small, process-safe SQLite store for publishing workflows.

Business commands own resource schemas and validation policy.  Candidates,
validation attempts and revisions are immutable entries; only ``kind='meta'``
may be replaced explicitly.  Store PDF bytes in blobs, not sidecar files, so
resource changes, artifacts and the operation receipt share one transaction.

``execute`` serializes writers with BEGIN IMMEDIATE.  After a committed process
loses its response, an identical operation returns the original receipt.  A
callback can use a nested transaction, catch a business error after that nested
transaction rolls back, and return a deterministic failure receipt.  Uncaught
exceptions roll back the entire operation, including its receipt.

SQLite's DELETE journal and FULL synchronization apply to the database only.
No atomicity is claimed for external exports, unreliable network filesystems,
manual database modification, or hardware that does not honor durable writes.
Use one Store connection per thread/process; never share one across a fork.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any, Callable, Iterator


class StoreError(Exception):
    """A stable storage error for the command layer to map to JSON diagnostics."""

    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def _check_json(value: Any) -> None:
    if value is None or type(value) in (str, bool, int, float):
        return
    if type(value) is list:
        for item in value:
            _check_json(item)
        return
    if type(value) is dict and all(type(key) is str for key in value):
        for item in value.values():
            _check_json(item)
        return
    raise ValueError("Only JSON values with string object keys are supported")


def canonical_json(value: Any) -> str:
    """Stable UTF-8 JSON representation; rejects NaN and non-JSON values."""
    try:
        _check_json(value)
        result = json.dumps(value, sort_keys=True, separators=(",", ":"),
                            ensure_ascii=False, allow_nan=False)
        result.encode("utf-8")
        return result
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise StoreError("INVALID_JSON", str(exc)) from exc


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def request_hash(request: dict) -> str:
    return sha256(canonical_json(request).encode("utf-8"))


def _identifier(value: str, label: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise StoreError("INVALID_IDENTIFIER", f"{label} must be a nonempty string")
    return value


def _object_json(value: dict, label: str) -> str:
    if not isinstance(value, dict):
        raise StoreError("INVALID_JSON", f"{label} must be a JSON object")
    return canonical_json(value)


def _db_error(exc: sqlite3.Error) -> StoreError:
    number = getattr(exc, "sqlite_errorcode", None)
    busy = number is not None and number & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
    return StoreError("STORE_BUSY" if busy else "STORE_DATABASE_ERROR", str(exc),
                      {"sqlite_error": getattr(exc, "sqlite_errorname", None)})


class Store:
    """Open a local SQLite database file (not a directory).

    All mutators are atomic on their own and can be grouped in ``transaction``.
    ``execute`` is the preferred operation boundary, returning ``(response,
    replayed)``.  The response is an exact JSON round trip of the saved receipt.
    """

    def __init__(self, path: str | Path, *, timeout: float = 60.0):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._savepoint = 0
        self._closed = False
        try:
            self._connection = sqlite3.connect(str(self.path), timeout=timeout,
                                               isolation_level=None)
            self._connection.row_factory = sqlite3.Row
            self._connection.execute(f"PRAGMA busy_timeout={max(0, int(timeout * 1000))}")
            mode = self._connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
            if mode.lower() != "delete":
                raise StoreError("STORE_JOURNAL_MODE", "DELETE journal mode is required")
            self._connection.execute("PRAGMA synchronous=FULL")
            with self.transaction():
                version = self._sql("PRAGMA user_version").fetchone()[0]
                if version not in (0, 1):
                    raise StoreError("STORE_SCHEMA_VERSION", "Unsupported store schema",
                                     {"version": version, "supported": 1})
                self._sql("""CREATE TABLE IF NOT EXISTS entries (
                    kind TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL,
                    payload_hash TEXT NOT NULL, PRIMARY KEY (kind, id))""")
                self._sql("""CREATE TABLE IF NOT EXISTS blobs (
                    digest TEXT PRIMARY KEY NOT NULL, data BLOB NOT NULL)""")
                self._sql("""CREATE TABLE IF NOT EXISTS ledger (
                    operation_id TEXT PRIMARY KEY NOT NULL, request_hash TEXT NOT NULL,
                    request TEXT NOT NULL, response TEXT NOT NULL,
                    response_hash TEXT NOT NULL)""")
                self._sql("PRAGMA user_version=1")
        except BaseException as exc:
            if hasattr(self, "_connection"):
                self._connection.close()
            self._closed = True
            if isinstance(exc, sqlite3.Error):
                raise _db_error(exc) from exc
            raise

    def __enter__(self) -> Store:
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def close(self) -> None:
        """Close the connection, rolling back any uncommitted transaction."""
        if not self._closed:
            self._connection.close()
            self._closed = True

    def _sql(self, query: str, parameters: tuple = ()) -> sqlite3.Cursor:
        if self._closed:
            raise StoreError("STORE_CLOSED", "Store is closed")
        try:
            return self._connection.execute(query, parameters)
        except sqlite3.Error as exc:
            raise _db_error(exc) from exc

    @contextmanager
    def transaction(self) -> Iterator[Store]:
        """An immediate write transaction, or a rollback-safe nested savepoint."""
        if self._closed:
            raise StoreError("STORE_CLOSED", "Store is closed")
        nested = self._connection.in_transaction
        self._savepoint += 1
        name = f"store_savepoint_{self._savepoint}"
        self._sql(f"SAVEPOINT {name}" if nested else "BEGIN IMMEDIATE")
        try:
            yield self
            self._sql(f"RELEASE SAVEPOINT {name}" if nested else "COMMIT")
        except BaseException:
            if self._connection.in_transaction:
                if nested:
                    self._sql(f"ROLLBACK TO SAVEPOINT {name}")
                    self._sql(f"RELEASE SAVEPOINT {name}")
                else:
                    self._sql("ROLLBACK")
            raise

    @staticmethod
    def _decode(payload: str, expected: str, label: str) -> dict:
        try:
            if not isinstance(payload, str) or not isinstance(expected, str):
                raise ValueError("Stored JSON and digest must be text")
            if sha256(payload.encode("utf-8")) != expected:
                raise ValueError("Stored digest does not match bytes")
            value = json.loads(payload)
            if not isinstance(value, dict) or canonical_json(value) != payload:
                raise ValueError("Stored payload is not a canonical JSON object")
            return value
        except (ValueError, TypeError, UnicodeError, StoreError) as exc:
            raise StoreError("STORE_INTEGRITY_ERROR", f"Corrupt {label}") from exc

    def get(self, kind: str, id: str) -> dict | None:
        _identifier(kind, "kind")
        _identifier(id, "id")
        row = self._sql("SELECT payload, payload_hash FROM entries WHERE kind=? AND id=?",
                        (kind, id)).fetchone()
        return None if row is None else self._decode(row[0], row[1], f"entry {kind}/{id}")

    def put(self, kind: str, id: str, payload: dict, *, mutable: bool = False) -> str:
        """Insert an immutable resource; identical insertion is a no-op.

        Replacement requires both ``kind='meta'`` and ``mutable=True``.
        No delete API is provided, including for mutable metadata.
        """
        _identifier(kind, "kind")
        _identifier(id, "id")
        encoded = _object_json(payload, "payload")
        if mutable and kind != "meta":
            raise StoreError("IMMUTABLE_RESOURCE", "Only meta entries can be mutable")
        with self.transaction():
            previous = self.get(kind, id)
            if previous is not None:
                if canonical_json(previous) == encoded:
                    return id
                if not mutable:
                    raise StoreError("IMMUTABLE_RESOURCE", "Resource already has a different payload",
                                     {"kind": kind, "id": id})
                self._sql("UPDATE entries SET payload=?, payload_hash=? WHERE kind=? AND id=?",
                          (encoded, sha256(encoded.encode("utf-8")), kind, id))
            else:
                self._sql("INSERT INTO entries(kind,id,payload,payload_hash) VALUES(?,?,?,?)",
                          (kind, id, encoded, sha256(encoded.encode("utf-8"))))
        return id

    def put_blob(self, data: bytes) -> str:
        if not isinstance(data, bytes):
            raise StoreError("INVALID_BLOB", "Blob must be bytes")
        digest = sha256(data)
        with self.transaction():
            previous = self.get_blob(digest)
            if previous is None:
                self._sql("INSERT INTO blobs(digest,data) VALUES(?,?)", (digest, data))
            elif previous != data:
                raise StoreError("STORE_INTEGRITY_ERROR", "Blob digest collision")
        return digest

    def get_blob(self, digest: str) -> bytes | None:
        _identifier(digest, "digest")
        row = self._sql("SELECT data FROM blobs WHERE digest=?", (digest,)).fetchone()
        if row is None:
            return None
        data = row[0]
        if not isinstance(data, bytes) or sha256(data) != digest:
            raise StoreError("STORE_INTEGRITY_ERROR", "Blob does not match its digest",
                             {"digest": digest})
        return data

    def _receipt(self, operation_id: str) -> tuple[dict, dict] | None:
        _identifier(operation_id, "operation_id")
        row = self._sql("SELECT request,request_hash,response,response_hash FROM ledger "
                        "WHERE operation_id=?", (operation_id,)).fetchone()
        if row is None:
            return None
        return (self._decode(row[0], row[1], f"request {operation_id}"),
                self._decode(row[2], row[3], f"receipt {operation_id}"))

    def lookup_receipt(self, operation_id: str) -> dict | None:
        """Look up the saved response without requiring the original request."""
        receipt = self._receipt(operation_id)
        return None if receipt is None else receipt[1]

    def get_receipt(self, operation_id: str, request: dict) -> dict | None:
        encoded = _object_json(request, "request")
        receipt = self._receipt(operation_id)
        if receipt is None:
            return None
        if canonical_json(receipt[0]) != encoded:
            raise StoreError("OPERATION_ID_CONFLICT", "Operation ID was used with a different request",
                             {"operation_id": operation_id})
        return receipt[1]

    def record_receipt(self, operation_id: str, request: dict, response: dict) -> None:
        """Save a receipt; use an outer transaction to include resource changes."""
        encoded_request = _object_json(request, "request")
        encoded_response = _object_json(response, "response")
        with self.transaction():
            previous = self.get_receipt(operation_id, request)
            if previous is not None:
                if canonical_json(previous) != encoded_response:
                    raise StoreError("IMMUTABLE_RECEIPT", "Operation receipt cannot be replaced",
                                     {"operation_id": operation_id})
                return
            self._sql("INSERT INTO ledger(operation_id,request_hash,request,response,response_hash) "
                      "VALUES(?,?,?,?,?)", (operation_id, sha256(encoded_request.encode("utf-8")),
                                            encoded_request, encoded_response,
                                            sha256(encoded_response.encode("utf-8"))))

    def execute(self, operation_id: str, request: dict,
                callback: Callable[[Store], dict]) -> tuple[dict, bool]:
        """Execute once, atomically storing callback writes and its exact response."""
        # Freeze before invoking application code, which may mutate its request.
        frozen_request = json.loads(_object_json(request, "request"))
        with self.transaction():
            previous = self.get_receipt(operation_id, frozen_request)
            if previous is not None:
                return previous, True
            response = json.loads(_object_json(callback(self), "response"))
            self.record_receipt(operation_id, frozen_request, response)
        return response, False
