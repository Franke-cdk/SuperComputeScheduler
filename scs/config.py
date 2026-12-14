from __future__ import annotations

import hashlib
import secrets
import re
import copy
from pathlib import Path

from .common import Problem, atomic_json, positive, read_json, state_lock


def defaults():
    return {
        "schema": 1,
        "capacity": {"cpu": 2, "ram_mb": 2048, "gpu": 0, "vram_mb": 0, "scratch_mb": 1024},
        "licenses": {"demo": 2, "matlab": 0, "comsol": 0, "fdtd": 0, "mode": 0},
        "policy": {"retention_seconds": 86400, "upload_ttl_seconds": 3600, "tick_seconds": 0.25,
                   "max_job_seconds": 3600, "max_files": 256, "max_interactive_sessions": 2},
        "users": {},
        "adapters": {
            "model-editor": {"enabled": True, "backend": "model-editor", "version": "demo-1", "licenses": {"demo": 1},
                             "toolboxes": [], "interactive": True, "interactive_only": True, "gui_backend": "example",
                             "solve_software": "model-solve", "gui_save": "api"},
            "model-solve": {"enabled": True, "backend": "model-solve", "version": "demo-1", "licenses": {"demo": 1}, "toolboxes": []},
            "mock": {"enabled": True, "backend": "mock", "version": "demo-1", "licenses": {"demo": 1}, "toolboxes": []},
            "python-demo": {"enabled": True, "backend": "python-demo", "version": "demo-1", "licenses": {}, "toolboxes": []},
            "neural-demo": {"enabled": True, "backend": "neural-demo", "version": "demo-1", "category": "training", "licenses": {}, "toolboxes": []},
            "pytorch-train": {"enabled": False, "backend": "python", "version": "configure-me", "category": "training",
                              "executable_env": "SCS_TRAIN_PYTHON_EXE", "licenses": {}, "toolboxes": []},
            "tensorflow-train": {"enabled": False, "backend": "python", "version": "configure-me", "category": "training",
                                 "executable_env": "SCS_TRAIN_PYTHON_EXE", "licenses": {}, "toolboxes": []},
            "python-trusted": {"enabled": False, "backend": "python", "version": "configure-me", "executable_env": "SCS_PYTHON_EXE", "licenses": {}, "toolboxes": []},
            "matlab": {"enabled": False, "backend": "matlab", "version": "configure-me", "executable_env": "SCS_MATLAB_EXE",
                       "licenses": {"matlab": 1}, "toolboxes": [], "toolbox_licenses": {}, "interactive": False,
                       "gui_backend": "matlab-engine", "gui_executable_env": "SCS_MATLAB_ENGINE_PYTHON", "gui_save": "api"},
            "comsol": {"enabled": False, "backend": "comsol", "version": "configure-me", "executable_env": "SCS_COMSOL_EXE",
                       "licenses": {"comsol": 1}, "toolboxes": [], "interactive": False,
                       "gui_backend": "external-file", "gui_executable_env": "SCS_COMSOL_GUI_EXE", "gui_save": "manual"},
            "fdtd": {"enabled": False, "backend": "fdtd", "version": "configure-me", "executable_env": "SCS_LUMERICAL_PYTHON",
                     "licenses": {"fdtd": 1}, "toolboxes": [], "env_names": ["SCS_LUMAPI_DIR"], "interactive": False,
                     "gui_backend": "lumerical", "gui_executable_env": "SCS_LUMERICAL_PYTHON", "gui_save": "api"},
            "mode": {"enabled": False, "backend": "mode", "version": "configure-me", "executable_env": "SCS_LUMERICAL_PYTHON",
                     "licenses": {"mode": 1}, "toolboxes": [], "env_names": ["SCS_LUMAPI_DIR"], "interactive": False,
                     "gui_backend": "lumerical", "gui_executable_env": "SCS_LUMERICAL_PYTHON", "gui_save": "api"},
        },
    }


def validate(config):
    for key in ("cpu", "ram_mb", "gpu", "vram_mb", "scratch_mb"):
        positive(config["capacity"][key], key, 0)
    for count in config["licenses"].values():
        positive(count, "license", 0)
    for key in ("retention_seconds", "upload_ttl_seconds", "max_job_seconds", "max_files"):
        positive(config["policy"][key], key)
    positive(config["policy"].get("max_interactive_sessions", 2), "max_interactive_sessions")
    tick = config["policy"]["tick_seconds"]
    if type(tick) not in (int, float) or not 0.1 <= tick <= 10:
        raise Problem("invalid_tick_seconds")
    for user in config["users"].values():
        for key in ("max_running", "scratch_mb", "weight"):
            positive(user[key], key)
        positive(user["priority"], "priority", 0, 100)
        if user["role"] not in {"user", "admin"}:
            raise Problem("invalid_role")
    return config


def initialize(root: Path):
    if (root / "config.json").exists():
        raise Problem("already_initialized")
    config = defaults()
    for name, role in (("demo", "user"), ("admin", "admin")):
        token = secrets.token_urlsafe(32)
        config["users"][name] = {"token_sha256": hashlib.sha256(token.encode()).hexdigest(), "role": role,
                                  "max_running": 2, "scratch_mb": 512, "weight": 1, "priority": 0}
        atomic_json(root / ("client.json" if role == "user" else "admin.json"),
                    {"url": "http://localhost:8765", "token": token})
    atomic_json(root / "config.json", config)


def load(root):
    return validate(read_json(root / "config.json"))


def provision(root, alias, rotate=False):
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,40}", alias):
        raise Problem("invalid_user_alias")
    with state_lock(root):
        config = load(root)
        exists = alias in config["users"]
        if exists and not rotate:
            raise Problem("user_exists_use_rotate", 409)
        if exists and config["users"][alias]["role"] != "user":
            raise Problem("cannot_rotate_admin_with_this_command", 403)
        token = secrets.token_urlsafe(32)
        user = dict(config["users"][alias]) if exists else {
            "role": "user", "max_running": 1, "scratch_mb": 512, "weight": 1, "priority": 0}
        user["token_sha256"] = hashlib.sha256(token.encode()).hexdigest()
        config["users"][alias] = user
        path = root / "connections" / (alias + ".json")
        endpoint = read_json(root / "client.json")["url"]
        atomic_json(path, {"url": endpoint, "token": token})
        atomic_json(root / "config.json", validate(config))
        return path


def upgrade(root):
    """Offline additive migration; never replace existing budgets, tokens or paths."""
    with state_lock(root):
        config = load(root)
        if config.get("pool"):
            return []
        template = defaults()
        added = []
        for key, value in template["adapters"].items():
            if key not in config["adapters"]:
                config["adapters"][key] = copy.deepcopy(value)
                added.append(key)
        by_backend = {a["backend"]: a for a in template["adapters"].values() if a.get("gui_backend")}
        for adapter in config["adapters"].values():
            gui = by_backend.get(adapter["backend"], {})
            for key in ("interactive", "gui_backend", "gui_executable_env", "gui_save"):
                if key in gui:
                    adapter.setdefault(key, gui[key])
        config["policy"].setdefault("max_interactive_sessions", 2)
        atomic_json(root / "config.json", validate(config))
        return added
