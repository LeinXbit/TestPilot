"""In-process coordination primitives shared by the core service modules."""
from __future__ import annotations

import threading

LOCK = threading.RLock()
ANALYSIS_THREADS: dict[str, threading.Thread] = {}
DESIGN_THREADS: dict[str, threading.Thread] = {}
RUN_THREADS: dict[str, threading.Thread] = {}
ANALYSIS_STARTED: dict[str, float] = {}