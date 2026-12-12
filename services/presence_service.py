"""services/presence_service.py - Short-term memory of PIR motion and recognised faces.

The ESP32 reports motion, and Laptop 1 reports recognised faces.
Both facts are only valid for a few seconds, so they are kept in memory
(no database table). If backend.py restarts, the memory is empty again,
which is safe: students simply scan again.
"""

import threading
import time

import config

_lock = threading.Lock()
_last_motion: float = 0.0           # time.monotonic() of the last PIR event
_faces: dict[str, dict] = {}        # student_id -> {"at": monotonic, "score": float}


def _now() -> float:
    return time.monotonic()


# ---------------------------------------------------------------
# PIR motion
# ---------------------------------------------------------------

def record_motion() -> None:
    global _last_motion
    with _lock:
        _last_motion = _now()


def motion_age() -> float | None:
    """Seconds since the last motion, or None if there was none yet."""
    with _lock:
        if _last_motion == 0.0:
            return None
        return _now() - _last_motion


def has_recent_motion() -> bool:
    age = motion_age()
    return age is not None and age <= config.PIR_WINDOW_SECONDS


# ---------------------------------------------------------------
# Faces
# ---------------------------------------------------------------

def record_face(student_id: str, score: float) -> None:
    with _lock:
        _faces[student_id] = {"at": _now(), "score": score}


def _purge_old_faces() -> None:
    """Caller must hold the lock."""
    limit = _now() - config.FACE_WINDOW_SECONDS
    for sid in [s for s, f in _faces.items() if f["at"] < limit]:
        del _faces[sid]


def face_state(student_id: str) -> str:
    """
    Describe the faces seen recently, from the point of view of one card owner:
      "match"    - the owner's face was seen in the last FACE_WINDOW_SECONDS
      "mismatch" - only OTHER students' faces were seen
      "none"     - no face was seen at all
    """
    with _lock:
        _purge_old_faces()
        if student_id in _faces:
            return "match"
        return "mismatch" if _faces else "none"


def consume_face(student_id: str) -> None:
    """Use up a face after a successful scan so it cannot be reused."""
    with _lock:
        _faces.pop(student_id, None)


# ---------------------------------------------------------------
# Camera and debugging
# ---------------------------------------------------------------

def snapshot() -> dict:
    """What the backend currently remembers (used by /api/presence)."""
    with _lock:
        _purge_old_faces()
        now = _now()
        age = None if _last_motion == 0.0 else round(now - _last_motion, 1)
        faces = {
            sid: {"seconds_ago": round(now - f["at"], 1), "score": f["score"]}
            for sid, f in _faces.items()
        }
    return {
        "motion_seconds_ago": age,
        "motion_recent": age is not None and age <= config.PIR_WINDOW_SECONDS,
        "faces": faces,
    }