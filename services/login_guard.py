"""services/login_guard.py - Server-side login lockout (survives page refresh)."""

import math
import threading
import time

import streamlit as st

MAX_ATTEMPTS = 5
LOCKOUT_SECONDS = 60  # 1 minute for testing. Change to 300 (5 minutes) later.


@st.cache_resource
def _store() -> dict:
    """One shared store for the whole server (not per browser tab)."""
    return {"lock": threading.Lock(), "records": {}}


def _key(username: str) -> str:
    return (username or "").strip().lower()


def seconds_locked(username: str) -> int:
    """Return how many seconds this username is still locked (0 = not locked)."""
    store = _store()
    key = _key(username)
    with store["lock"]:
        record = store["records"].get(key)
        if record is None:
            return 0
        left = math.ceil(record["locked_until"] - time.time())
        if left > 0:
            return left
        if record["locked_until"] > 0:
            # Lock has expired, so start fresh
            del store["records"][key]
        return 0


def record_failure(username: str) -> None:
    """Count one wrong attempt. Lock the username after MAX_ATTEMPTS."""
    store = _store()
    key = _key(username)
    now = time.time()
    with store["lock"]:
        record = store["records"].setdefault(
            key, {"failed": 0, "locked_until": 0.0}
        )
        # If an old lock has already expired, start counting from zero again
        if 0 < record["locked_until"] <= now:
            record["failed"] = 0
            record["locked_until"] = 0.0

        record["failed"] += 1
        if record["failed"] >= MAX_ATTEMPTS:
            record["locked_until"] = now + LOCKOUT_SECONDS


def clear(username: str) -> None:
    """Forget failed attempts (called after a successful login)."""
    store = _store()
    with store["lock"]:
        store["records"].pop(_key(username), None)


def longest_lock() -> int:
    """Seconds left on the longest active lock (0 = nothing is locked)."""
    store = _store()
    now = time.time()
    with store["lock"]:
        left = [
            math.ceil(r["locked_until"] - now)
            for r in store["records"].values()
            if r["locked_until"] > now
        ]
    return max(left, default=0)