"""Conservative source/export scanner. Emits filenames and rule IDs, never matched values."""
import os
import re
from pathlib import Path

SKIP = {".git", "__pycache__", ".venv", "venv", "build", "dist"}
FORBIDDEN = {".sqlite", ".sqlite3", ".db", ".pem", ".key", ".pfx", ".p12", ".mph", ".fsp", ".lms", ".mat", ".log",
             ".pt", ".pth", ".ckpt", ".h5", ".keras", ".onnx"}


def scan(root, *, check_identity=True):
    root = Path(root).resolve()
    rules = [
        ("absolute_device_path", re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+[\\/]")),
        ("absolute_user_path", re.compile(r"/(?:home|Users|mnt|srv)/[A-Za-z0-9_.-]+")),
        ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
        ("credential_literal", re.compile(r'''(?i)["']?(?:api[_-]?key|token|password|secret)["']?\s*[:=]\s*["'][A-Za-z0-9_./+\-=]{24,}["']''')),
        ("private_network", re.compile(r"\b(?:10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)\b")),
    ]
    # Match current runtime identity only in source; never disclose it in output.
    identities = {os.environ.get("COMPUTERNAME", ""), os.environ.get("USERNAME", "")} if check_identity else set()
    identities = {x.casefold() for x in identities if len(x) >= 4 and x.casefold() not in {"user", "admin", "demo", "root"}}
    findings = []
    for directory, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if d not in SKIP]
        for name in files:
            path = Path(directory) / name
            rel = path.relative_to(root).as_posix()
            if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                findings.append({"file": rel, "rule": "link"})
                continue
            if (path.suffix.lower() in FORBIDDEN or name in {"client.json", "admin.json", "config.json", ".env", "device.json", "desktop.json"}
                    or name in {"scs-link.json", "scs_adapter.py", "sources.json"}
                    or set(path.relative_to(root).parts[:-1]) & {"links", "SCS-Results", "result-index", "desktop-jobs", "client-state", "pending"}):
                findings.append({"file": rel, "rule": "private_artifact"})
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except (UnicodeError, OSError):
                findings.append({"file": rel, "rule": "unreviewed_binary"})
                continue
            for line_no, line in enumerate(content.splitlines(), 1):
                for rule, pattern in rules:
                    if pattern.search(line):
                        findings.append({"file": rel, "line": line_no, "rule": rule})
                if any(re.search(r"(?<![\w])" + re.escape(value) + r"(?![\w])", line.casefold()) for value in identities):
                    findings.append({"file": rel, "line": line_no, "rule": "runtime_identity"})
    return findings
