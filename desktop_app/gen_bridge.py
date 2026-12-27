# -*- coding: utf-8 -*-
"""Bridge for the molecule-generation page.

The frozen exe ships no torch. Generation therefore runs in the portable env
python (``<envs>/aidd_cadd/python.exe``, which has torch + RDKit) as a
subprocess: ``data/gen/gen_worker.py`` streams JSON-line events that this
module parses and forwards to the GUI.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from app_config import RUNTIME_DIR, portable_env_root

GEN_FILES = ("gen_worker.py", "molgpt_model.py", "moses2_stoi.json",
             "guacamol2_stoi.json")


class GenerationError(RuntimeError):
    """User-facing generation failure."""


class GenerationCancelled(Exception):
    """Raised when the GUI asked the worker to stop."""


def gen_dir() -> Path:
    """Directory holding the bundled worker script + MolGPT support files."""
    return RUNTIME_DIR / "gen"


def worker_script() -> Path:
    return gen_dir() / "gen_worker.py"


def env_python() -> Path:
    return portable_env_root() / "aidd_cadd" / "python.exe"


def missing_requirements() -> list[str]:
    """Return human-readable names of missing runtime pieces (empty = ready)."""
    out: list[str] = []
    py = env_python()
    if not py.is_file():
        out.append(f"生成环境（{py}）")
    for name in GEN_FILES:
        if not (gen_dir() / name).is_file():
            out.append(f"模型配套文件 {name}")
    return out


def _worker_env() -> dict:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    # Keep the child from picking up a user site-packages / conda leakage.
    env.pop("PYTHONPATH", None)
    return env


def run_generation(model_path: str, out_dir: str, count: int, seed: int = 42,
                   on_event=None, should_stop=None) -> dict:
    """Run the MolGPT worker and stream events.

    ``on_event(event_dict)`` is called for every JSON line (log/progress/done).
    ``should_stop()`` is polled; when true the worker process is killed and
    GenerationCancelled is raised. Returns the final "done" event payload.
    """
    missing = missing_requirements()
    if missing:
        raise GenerationError("生成依赖未就绪：" + "、".join(missing))
    cmd = [str(env_python()), "-u", str(worker_script()),
           "--model", str(model_path), "--out", str(out_dir),
           "--count", str(int(count)), "--seed", str(int(seed))]
    creation = 0
    if sys.platform == "win32":
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            cwd=str(gen_dir()), env=_worker_env(), creationflags=creation)
    except OSError as exc:
        raise GenerationError(f"无法启动生成环境：{exc}") from exc

    done_payload: dict | None = None
    error_msg: str | None = None
    stderr_lines: list[str] = []
    try:
        # stderr is drained after stdout closes; the worker writes little to it.
        for line in proc.stdout:
            if should_stop is not None and should_stop():
                proc.kill()
                raise GenerationCancelled()
            text = line.strip()
            if not text:
                continue
            try:
                evt = json.loads(text)
            except ValueError:
                # Non-JSON noise (e.g. RDKit warnings) — forward as log.
                if on_event:
                    on_event({"event": "log", "msg": text[:300]})
                continue
            if not isinstance(evt, dict):
                continue
            if evt.get("event") == "done":
                done_payload = evt
            elif evt.get("event") == "error":
                error_msg = str(evt.get("msg", "生成失败"))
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
        raise GenerationError(error_msg)
    if proc.returncode != 0 or done_payload is None:
        tail = " | ".join(stderr_lines)[-400:]
        raise GenerationError(
            f"生成进程异常退出（代码 {proc.returncode}）" + (f"：{tail}" if tail else ""))
    return done_payload
