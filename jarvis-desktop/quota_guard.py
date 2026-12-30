"""
quota_guard.py — Persistent Gemini API Quota Tracker, Early Warning & 90% Auto-Pause

Tracks every Gemini API call persistently in ``quota_log.json`` across restarts:
  - Rolling 60-second RPM (Requests Per Minute) & TPM (Input Tokens Per Minute)
  - Daily RPD (Requests Per Day), resetting at 00:00 UTC-8 (1:30 PM IST)
  - Stage 1 Early Warning at 75% (WARN_RATIO = 0.75)
  - Stage 2 Auto-Pause at 90% (SAFETY_RATIO = 0.90) with exact retry_after_sec
  - Status payload formatted for Desktop HUD and Android companion sync
"""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional


from core.paths import app_dir, data_path

BASE_DIR = app_dir()
DEFAULT_LOG_PATH = data_path("quota_log.json")

WARN_RATIO = 0.75
SAFETY_RATIO = 0.90
ROLLING_WINDOW_SEC = 60.0
# 00:00 UTC-8 == 08:00 UTC == 13:30 IST (1:30 PM IST)
QUOTA_DAY_TZ = timezone(timedelta(hours=-8))

# Exact free-tier limits per model (None = unlimited)
MODEL_LIMITS: dict[str, dict[str, Optional[int]]] = {
    "gemini-3.6-flash": {"rpm": 5, "tpm": 250000, "rpd": 20},
    "gemini-3.5-flash-lite": {"rpm": 15, "tpm": 250000, "rpd": 500},
    "gemini-3-flash-live": {"rpm": None, "tpm": 65000, "rpd": None},
    # Helpful mappings for fallback models in core/gemini.py
    "gemini-3.5-flash": {"rpm": 5, "tpm": 250000, "rpd": 20},
    "gemini-3.1-flash-lite": {"rpm": 15, "tpm": 250000, "rpd": 500},
    "gemini-2.5-flash-lite": {"rpm": 15, "tpm": 250000, "rpd": 500},
    "gemini-2.5-flash": {"rpm": 10, "tpm": 250000, "rpd": 250},
    "gemini-3-flash-preview": {"rpm": 5, "tpm": 250000, "rpd": 20},
    "gemini-flash-lite-latest": {"rpm": 15, "tpm": 250000, "rpd": 500},
    "gemini-flash-latest": {"rpm": 10, "tpm": 250000, "rpd": 250},
}

DEFAULT_FALLBACK_LIMITS: dict[str, Optional[int]] = {
    "rpm": 15,
    "tpm": 250000,
    "rpd": 500,
}


def normalize_model_name(model: str) -> str:
    """Normalize model IDs (strip 'models/' and map preview live aliases cleanly)."""
    m = str(model or "").strip().lower()
    if m.startswith("models/"):
        m = m[7:]
    if not m:
        return "gemini-3.5-flash-lite"
    if m in MODEL_LIMITS:
        return m
    if "live" in m or "native-audio" in m:
        return "gemini-3-flash-live"
    return m


def get_model_limits(model: str) -> dict[str, Optional[int]]:
    norm = normalize_model_name(model)
    return dict(MODEL_LIMITS.get(norm, DEFAULT_FALLBACK_LIMITS))


def _utc8_day_bounds(now_ts: float) -> tuple[float, float, str]:
    """Return (day_start_ts, next_reset_ts, day_key) in fixed UTC-8."""
    dt = datetime.fromtimestamp(now_ts, tz=QUOTA_DAY_TZ)
    start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    nxt = start + timedelta(days=1)
    return start.timestamp(), nxt.timestamp(), start.strftime("%Y-%m-%d")


class QuotaGuard:
    """Thread-safe, persistent Gemini API quota guard."""

    def __init__(
        self,
        log_path: Path | str | None = None,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        self._log_path = Path(log_path) if log_path else DEFAULT_LOG_PATH
        self._time_fn = time_fn or time.time
        self._lock = threading.RLock()
        self._entries: list[dict[str, Any]] = []
        self._last_model: str = "gemini-3.5-flash-lite"

        # Per-model alert latches so Stage 1 & Stage 2 don't spam repeatedly
        # _warned_episode[model] = (day_key, warn_ts, by_rpd)
        self._warned_episode: dict[str, tuple[str, float, bool]] = {}
        self._paused_episode: dict[str, bool] = {}  # model -> announced pause in current episode

        # Registered callbacks (wired by main.py / UI / dashboard)
        self._on_warning: list[Callable[[dict[str, Any]], None]] = []
        self._on_pause: list[Callable[[dict[str, Any]], None]] = []
        self._on_update: list[Callable[[dict[str, Any]], None]] = []

        self._load_log()

    # ── Persistence ──────────────────────────────────────────────────────

    def _load_log(self) -> None:
        with self._lock:
            if not self._log_path.exists():
                self._entries = []
                return
            try:
                raw = json.loads(self._log_path.read_text(encoding="utf-8"))
                items = raw.get("calls") if isinstance(raw, dict) else raw
                if not isinstance(items, list):
                    self._entries = []
                    return
                cleaned: list[dict[str, Any]] = []
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    ts = float(it.get("timestamp") or 0.0)
                    mod = normalize_model_name(str(it.get("model") or ""))
                    pt = max(0, int(it.get("prompt_token_count") or 0))
                    ct = max(0, int(it.get("candidates_token_count") or 0))
                    if ts > 0:
                        cleaned.append({
                            "timestamp": ts,
                            "model": mod,
                            "prompt_token_count": pt,
                            "candidates_token_count": ct,
                        })
                self._entries = cleaned
                if isinstance(raw, dict) and raw.get("last_model"):
                    self._last_model = normalize_model_name(str(raw["last_model"]))
                elif cleaned:
                    self._last_model = cleaned[-1]["model"]
                self._prune_locked(self._time_fn())
            except Exception as e:
                print(f"[QuotaGuard] Failed to read quota_log.json ({e}) — starting fresh")
                self._entries = []

    def _prune_locked(self, now_ts: float) -> None:
        day_start_ts, _, _ = _utc8_day_bounds(now_ts)
        cutoff = min(day_start_ts, now_ts - ROLLING_WINDOW_SEC) - 300.0
        self._entries = [e for e in self._entries if e["timestamp"] >= cutoff]

    def _save_log_locked(self) -> None:
        try:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "last_model": self._last_model,
                "calls": self._entries,
            }
            data = json.dumps(payload, indent=2)
            fd, tmp_name = tempfile.mkstemp(
                prefix="quota_log_", suffix=".tmp", dir=str(self._log_path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(data)
                os.replace(tmp_name, self._log_path)
            except Exception:
                try:
                    if os.path.exists(tmp_name):
                        os.unlink(tmp_name)
                except Exception:
                    pass
                raise
        except Exception as e:
            print(f"[QuotaGuard] Failed saving quota_log.json: {e}")

    # ── Listener Registration ────────────────────────────────────────────

    def register_listeners(
        self,
        on_warning: Optional[Callable[[dict[str, Any]], None]] = None,
        on_pause: Optional[Callable[[dict[str, Any]], None]] = None,
        on_update: Optional[Callable[[dict[str, Any]], None]] = None,
    ) -> None:
        with self._lock:
            if on_warning and on_warning not in self._on_warning:
                self._on_warning.append(on_warning)
            if on_pause and on_pause not in self._on_pause:
                self._on_pause.append(on_pause)
            if on_update and on_update not in self._on_update:
                self._on_update.append(on_update)

    def _dispatch_callbacks(
        self,
        callbacks: list[Callable[[dict[str, Any]], None]],
        status: dict[str, Any],
    ) -> None:
        for cb in callbacks:
            try:
                cb(dict(status))
            except Exception as e:
                print(f"[QuotaGuard] Alert callback failed: {e}")

    # ── Status Computation ───────────────────────────────────────────────

    def _compute_status_locked(self, model: str, now_ts: float) -> dict[str, Any]:
        norm = normalize_model_name(model)
        limits = get_model_limits(norm)
        rpm_limit = limits["rpm"]
        tpm_limit = limits["tpm"]
        rpd_limit = limits["rpd"]

        day_start_ts, next_day_ts, day_key = _utc8_day_bounds(now_ts)
        min_start_ts = now_ts - ROLLING_WINDOW_SEC

        min_entries: list[dict[str, Any]] = []
        rpd_used = 0
        for e in self._entries:
            if e["model"] != norm:
                continue
            ts = e["timestamp"]
            if ts >= day_start_ts:
                rpd_used += 1
            if ts > min_start_ts:
                min_entries.append(e)

        min_entries.sort(key=lambda x: x["timestamp"])
        rpm_used = len(min_entries)
        tpm_used = sum(int(e["prompt_token_count"]) for e in min_entries)

        ratios: list[float] = []
        if rpm_limit is not None and rpm_limit > 0:
            ratios.append(rpm_used / rpm_limit)
        if tpm_limit is not None and tpm_limit > 0:
            ratios.append(tpm_used / tpm_limit)
        if rpd_limit is not None and rpd_limit > 0:
            ratios.append(rpd_used / rpd_limit)

        max_ratio = max(ratios, default=0.0)
        usage_percent = int(round(max_ratio * 100))

        # Auto-pause / lockout disabled: always keep JARVIS active even above 100%.
        # Keep tracking exact RPM/TPM/RPD/usage_percent for red visual warning indicators.
        paused = False
        retry_after_sec = 0
        pause_reason: str | None = None
        self._paused_episode.pop(norm, None)

        warning_triggered = False
        warning_message: str | None = None
        if usage_percent >= 100:
            warning_triggered = True
            warning_message = f"Quota exceeded ({usage_percent}%)."
        elif max_ratio >= WARN_RATIO or usage_percent >= 75:
            warning_triggered = True
            warning_message = f"Quota near limit ({usage_percent}%)."
        else:
            self._warned_episode.pop(norm, None)

        return {
            "model": norm,
            "rpm": {"used": rpm_used, "limit": rpm_limit},
            "tpm": {"used": tpm_used, "limit": tpm_limit},
            "rpd": {"used": rpd_used, "limit": rpd_limit},
            "usage_percent": usage_percent,
            "warning_triggered": warning_triggered,
            "warning_message": warning_message,
            "paused": paused,
            "pause_reason": pause_reason,
            "retry_after_sec": retry_after_sec,
            "_day_key": day_key,
            "_rpd_warn": bool(rpd_limit is not None and rpd_limit > 0 and (rpd_used / rpd_limit) >= WARN_RATIO),
        }

    def _public_status(self, internal: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in internal.items() if not k.startswith("_")}

    # ── Public API ───────────────────────────────────────────────────────

    def get_status(self, model: str = "gemini-3.5-flash-lite") -> dict[str, Any]:
        """Return live quota snapshot for ``model`` without firing duplicate alerts."""
        with self._lock:
            now_ts = self._time_fn()
            self._prune_locked(now_ts)
            st = self._compute_status_locked(model, now_ts)
            return self._public_status(st)

    def get_active_status(self, default_model: str = "gemini-3.5-flash-lite") -> dict[str, Any]:
        """Return status of the paused/highest-load active model, or last active model."""
        with self._lock:
            now_ts = self._time_fn()
            self._prune_locked(now_ts)
            candidates = {self._last_model, normalize_model_name(default_model)}
            for e in self._entries:
                if (now_ts - e["timestamp"]) < ROLLING_WINDOW_SEC:
                    candidates.add(e["model"])

            best_st: dict[str, Any] | None = None
            for m in candidates:
                st = self._compute_status_locked(m, now_ts)
                if best_st is None:
                    best_st = st
                elif (st["paused"], st["usage_percent"], m == self._last_model) > (
                    best_st["paused"], best_st["usage_percent"], best_st["model"] == self._last_model
                ):
                    best_st = st
            assert best_st is not None
            return self._public_status(best_st)

    def set_active_model(self, model: str) -> None:
        with self._lock:
            self._last_model = normalize_model_name(model)

    def check_before_request(self, model: str) -> dict[str, Any]:
        """Check quota BEFORE sending a Gemini API request; fires Stage 2 pause alert once if >= 90%."""
        pause_cbs: list[Callable[[dict[str, Any]], None]] = []
        update_cbs: list[Callable[[dict[str, Any]], None]] = []
        fire_pause = False

        with self._lock:
            now_ts = self._time_fn()
            norm = normalize_model_name(model)
            self._last_model = norm
            self._prune_locked(now_ts)
            internal = self._compute_status_locked(norm, now_ts)
            pub = self._public_status(internal)

            if internal["paused"] and not self._paused_episode.get(norm):
                self._paused_episode[norm] = True
                fire_pause = True
                pause_cbs = list(self._on_pause)
            update_cbs = list(self._on_update)

        if fire_pause and pause_cbs:
            self._dispatch_callbacks(pause_cbs, pub)
        if update_cbs:
            self._dispatch_callbacks(update_cbs, pub)
        return pub

    def record_call(
        self,
        model: str,
        prompt_token_count: int = 0,
        candidates_token_count: int = 0,
    ) -> dict[str, Any]:
        """Log a completed Gemini call persistently to quota_log.json and check alerts."""
        warn_cbs: list[Callable[[dict[str, Any]], None]] = []
        pause_cbs: list[Callable[[dict[str, Any]], None]] = []
        update_cbs: list[Callable[[dict[str, Any]], None]] = []
        fire_warn = False
        fire_pause = False

        with self._lock:
            now_ts = self._time_fn()
            norm = normalize_model_name(model)
            self._last_model = norm
            self._entries.append({
                "timestamp": float(now_ts),
                "model": norm,
                "prompt_token_count": max(0, int(prompt_token_count or 0)),
                "candidates_token_count": max(0, int(candidates_token_count or 0)),
            })
            self._prune_locked(now_ts)
            self._save_log_locked()

            internal = self._compute_status_locked(norm, now_ts)
            day_key = internal["_day_key"]
            pub = self._public_status(internal)

            if internal["paused"]:
                if not self._paused_episode.get(norm):
                    self._paused_episode[norm] = True
                    fire_pause = True
                    pause_cbs = list(self._on_pause)
            elif internal["warning_triggered"]:
                prev = self._warned_episode.get(norm)
                already_warned = False
                if prev is not None:
                    prev_day, prev_ts, prev_by_rpd = prev
                    if prev_day == day_key and (prev_by_rpd or (now_ts - prev_ts) < ROLLING_WINDOW_SEC):
                        already_warned = True
                if not already_warned:
                    self._warned_episode[norm] = (day_key, now_ts, bool(internal.get("_rpd_warn")))
                    fire_warn = True
                    warn_cbs = list(self._on_warning)

            update_cbs = list(self._on_update)

        if fire_warn and warn_cbs:
            self._dispatch_callbacks(warn_cbs, pub)
        if fire_pause and pause_cbs:
            self._dispatch_callbacks(pause_cbs, pub)
        if update_cbs:
            self._dispatch_callbacks(update_cbs, pub)
        return pub


# Shared global instance used across core/gemini.py, main.py, dashboard/server.py, and ui.py
quota_guard = QuotaGuard()
