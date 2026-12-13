"""Temp storage for one lab process. Auth headers stay in memory and are never written."""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from tempfile import mkdtemp

from janus.lab.constants import TTL_SECONDS


class LabStore:
    def __init__(self) -> None:
        self.root = Path(mkdtemp(prefix="janus-lab-"))
        self.root.chmod(0o700)
        self.uploads: dict[str, dict] = {}
        self.runs: dict[str, dict] = {}
        self.secrets: dict[str, str] = {}
        self.cancel: dict[str, threading.Event] = {}
        self.lock = threading.Lock()

    def new_id(self) -> str:
        return uuid.uuid4().hex[:16]

    def sweep(self) -> None:
        cutoff = time.time() - TTL_SECONDS
        with self.lock:
            dead = [
                key
                for key, record in self.uploads.items()
                if not record.get("saved") and record.get("created", time.time()) < cutoff
            ]
        for key in dead:
            self.delete_upload(key)

    def put_upload(self, record: dict) -> dict:
        record.setdefault("created", time.time())
        record.setdefault("saved", False)
        with self.lock:
            self.uploads[record["id"]] = record
        return record

    def upload(self, upload_id: str) -> dict | None:
        self.sweep()
        with self.lock:
            record = self.uploads.get(upload_id)
            return None if record is None else record

    def delete_upload(self, upload_id: str) -> None:
        with self.lock:
            record = self.uploads.pop(upload_id, None)
            self.secrets.pop(upload_id, None)
            run_ids = [key for key, run in self.runs.items() if run.get("upload_id") == upload_id]
            for key in run_ids:
                self.runs.pop(key, None)
                self.cancel.pop(key, None)
        if record:
            record.pop("frame", None)
            record.pop("model_object", None)

    def set_secret(self, upload_id: str, header: str | None) -> None:
        with self.lock:
            if header:
                self.secrets[upload_id] = header
            else:
                self.secrets.pop(upload_id, None)

    def secret(self, upload_id: str) -> str | None:
        with self.lock:
            return self.secrets.get(upload_id)


STORE = LabStore()
