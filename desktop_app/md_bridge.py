# -*- coding: utf-8 -*-
"""Bridge for the molecular dynamics page.

MD runs inside the separate conda environment ``envs\\md_env`` (OpenMM +
OpenFF + PDBFixer + mdtraj); the frozen exe ships no MD stack. The worker
``data/md/md_worker.py`` streams JSON-line events that this module forwards
to the GUI. Stopping is graceful: a ``md.stop`` flag file is written and the
worker stops at the next 50 ps chunk boundary.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from app_config import RUNTIME_DIR, portable_env_root

MD_FILES = ("md_worker.py",)

# Trajectory frame interval: 10 ps for short runs (≤10 ns), then 1 frame per
# "ns" of duration so every duration yields at most ~1000 frames.
MIN_FRAME_PS = 10.0
MAX_FRAMES = 1000


def frame_interval_ps(ns: float) -> float:
    """Frame interval in ps for a production run of ``ns`` nanoseconds."""
    return max(MIN_FRAME_PS, float(ns))


def frame_count_estimate(ns: float) -> int:
    """Approximate number of trajectory frames written for ``ns``."""
    ns = max(0.05, float(ns))
    return max(1, int(round(ns * 1000.0 / frame_interval_ps(ns))))


class MdError(RuntimeError):
    """User-facing MD failure."""


def md_dir() -> Path:
    """Directory holding the bundled MD worker script."""
    return RUNTIME_DIR / "md"


def worker_script() -> Path:
    return md_dir() / "md_worker.py"


def env_python() -> Path:
    return portable_env_root() / "md_env" / "python.exe"


def missing_requirements() -> list[str]:
    """Return human-readable names of missing runtime pieces (empty = ready)."""
    out: list[str] = []
    py = env_python()
    if not py.is_file():
        out.append(f"MD 环境（{py}）")
    for name in MD_FILES:
        if not (md_dir() / name).is_file():
            out.append(f"MD 脚本 {name}")
    return out


def _worker_env() -> dict:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env.pop("PYTHONPATH", None)
    return env


def run_md(receptor: str, ligand: str, out_dir: str, ns: float,
           seed: int = 42, save_trajectory: bool = True,
           ligand_template: str = "",
           on_event=None, should_stop=None) -> dict:
    """Run the MD worker and stream events. Returns the final done payload."""
    missing = missing_requirements()
    if missing:
        raise MdError("MD 依赖未就绪：" + "、".join(missing))
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    stop_file = out_path / "md.stop"
    try:
        if stop_file.exists():
            stop_file.unlink()
    except OSError:
        pass
    cmd = [str(env_python()), "-u", str(worker_script()),
           "--receptor", str(receptor), "--ligand", str(ligand),
           "--out", str(out_dir), "--ns", str(float(ns)),
           "--seed", str(int(seed)), "--stop-file", str(stop_file)]
    if ligand_template and Path(ligand_template).is_file():
        cmd += ["--ligand-template", str(ligand_template)]
    if save_trajectory:
        cmd.append("--save-trajectory")
    creation = 0
    if sys.platform == "win32":
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            cwd=str(md_dir()), env=_worker_env(), creationflags=creation)
    except OSError as exc:
        raise MdError(f"无法启动 MD 环境：{exc}") from exc

    done_payload: dict | None = None
    error_msg: str | None = None
    stderr_lines: list[str] = []
    stop_written = False
    stop_at: float | None = None
    try:
        for line in proc.stdout:
            if should_stop is not None and should_stop() and not stop_written:
                try:
                    stop_file.write_text("stop", encoding="utf-8")
                except OSError:
                    pass
                stop_written = True
                stop_at = time.monotonic()
                if on_event:
                    on_event({"event": "log",
                              "msg": "已发出停止请求，将在当前 50 ps 块结束后停止..."})
            if (stop_at is not None and proc.poll() is None
                    and time.monotonic() - stop_at > 180):
                proc.kill()
            text = line.strip()
            if not text:
                continue
            try:
                evt = json.loads(text)
            except ValueError:
                if on_event:
                    on_event({"event": "log", "msg": text[:300]})
                continue
            if not isinstance(evt, dict):
                continue
            if evt.get("event") == "done":
                done_payload = evt
            elif evt.get("event") == "error":
                error_msg = str(evt.get("msg", "MD 运行失败"))
            if on_event:
                on_event(evt)
        try:
            _, err = proc.communicate(timeout=30)
        except Exception:  # noqa: BLE001
            err = ""
        if err:
            stderr_lines = [ln for ln in str(err).splitlines() if ln.strip()][-6:]
    finally:
        if proc.poll() is None:
            proc.kill()
    if error_msg:
        raise MdError(error_msg)
    if proc.returncode != 0 or done_payload is None:
        tail = " | ".join(stderr_lines)[-400:]
        raise MdError(
            f"MD 进程异常退出（代码 {proc.returncode}）" + (f"：{tail}" if tail else ""))
    return done_payload
