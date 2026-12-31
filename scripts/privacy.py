"""Check the exact staged tree before publishing; never echo matched private data."""

import re
import subprocess
import sys
from pathlib import Path

PRIVATE = {
    "memory.json",
    "config.toml",
    "models.json",
    "bridge.json",
    "session.json",
    "notas.md",
    "libreta.md",
    "environment.json",
    "service.json",
    ".env",
    "manifest.json",
}
PATTERNS = {
    "directorio personal": r"/home/(?!demo\b|user\b|example\b|runner\b)[\w.-]+",
    "dispositivo concreto": r"\b(?:alsa_input\.usb-|alsa_output\.pci-|DP-\d+\b|HDMI-A-\d+\b)",
    "modelo de hardware": r"(?i)\b(?:RTX\s*\d{4}|Ryzen\s+\d\s+\w*\d{4}|Radeon\s+RX\s*\d{4}|i[3579]-\d{4})",
    "identificador privado": r"\b(?:ses_|mem_)[A-Za-z0-9]{12,}\b",
    "credencial": r"(?:github_pat_|ghp_|sk-)[A-Za-z0-9_-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "identidad en el agente": r"asistente personal de [A-Z][a-z]+ en ",
}


def check(name, data):
    path = Path(name)
    if (
        path.name in PRIVATE
        or path.name.startswith(".env.")
        or "past_sesions" in path.parts
        or path.suffix in {".sqlite3", ".db", ".sqlite", ".wav", ".raw", ".key", ".pem", ".p12", ".pfx"}
        or re.search(r"\.(?:db|sqlite3?)-(?:wal|shm|journal)$", path.name)
        or re.search(r"(?:^|/)scripts/[^/]+/v\d+\.json$", name)
    ):
        yield "archivo privado"
    for reason, rule in PATTERNS.items():
        if re.search(rule, data):
            yield reason


def main():
    names = subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")
    failed = False
    for name in filter(None, names):
        data = subprocess.check_output(["git", "show", ":" + name]).decode(errors="replace")
        for reason in check(name, data):
            failed = True
            print(f"Revisar {name}: {reason}", file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
