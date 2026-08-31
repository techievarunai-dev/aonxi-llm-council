"""
Append-only, tamper-evident audit log.

Each entry stores sha256(prev_hash + canonical_json(payload)) as its own hash,
forming a hash chain. verify_chain() recomputes every hash from record 0 and
confirms it matches what's on disk -- any edited or deleted record breaks the
chain from that point forward, which is the whole point.

Storage: newline-delimited JSON (one file per run), append-only by convention
(this module never opens the file in 'w' mode after genesis).
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from typing import Optional

GENESIS_HASH = "0" * 64


def _canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _hash_entry(prev_hash: str, payload: dict) -> str:
    return hashlib.sha256((prev_hash + _canonical(payload)).encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.exists(path):
            open(path, "a").close()

    def _last_hash(self) -> str:
        last = GENESIS_HASH
        if os.path.getsize(self.path) == 0:
            return last
        with open(self.path, "r") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                last = json.loads(line)["entry_hash"]
        return last

    def append(self, event_type: str, payload: dict) -> str:
        prev_hash = self._last_hash()
        record_body = {
            "event_id": str(uuid.uuid4()),
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "event_type": event_type,
            "prev_hash": prev_hash,
            "payload": payload,
        }
        entry_hash = _hash_entry(prev_hash, record_body)
        record = dict(record_body)
        record["entry_hash"] = entry_hash
        with open(self.path, "a") as f:
            f.write(json.dumps(record, sort_keys=True) + "\n")
        return entry_hash


def verify_chain(path: str) -> tuple[bool, Optional[int], Optional[str]]:
    """Returns (is_valid, first_bad_line_number_or_None, reason_or_None)."""
    prev_hash = GENESIS_HASH
    if not os.path.exists(path):
        return True, None, None
    with open(path, "r") as f:
        for i, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            claimed_hash = record["entry_hash"]
            body = {k: v for k, v in record.items() if k != "entry_hash"}
            if body["prev_hash"] != prev_hash:
                return False, i, "prev_hash link broken (record inserted/deleted before this line)"
            recomputed = _hash_entry(body["prev_hash"], body)
            if recomputed != claimed_hash:
                return False, i, "entry_hash mismatch (record content edited after the fact)"
            prev_hash = claimed_hash
    return True, None, None
