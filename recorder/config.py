"""Settings from environment variables, optionally read from a .env file (one KEY=VALUE per line)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path) -> bool:
    """Copy KEY=VALUE lines from `path` into os.environ. Real environment variables win. True if the file was read."""
    if not path.is_file():
        return False
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)
    return True


@dataclass(frozen=True)
class Settings:
    base: str
    phone: str
    password: str
    cookie: str
    database_url: str
    jsonl_dir: Path | None

    @property
    def has_session(self) -> bool:
        return bool(self.cookie or (self.phone and self.password))


def load(env_file: Path | None = None) -> Settings:
    candidates = [env_file] if env_file else [Path.cwd() / ".env", PROJECT_DIR / ".env"]
    for candidate in candidates:
        if load_dotenv(candidate):
            break
    env = os.environ.get
    jsonl = env("RECORDER_JSONL_DIR", "").strip()
    return Settings(
        base=(env("BEHULU_BASE") or "https://behulusport.com").strip().rstrip("/"),
        phone=env("BEHULU_PHONE", "").strip(),
        password=env("BEHULU_PASSWORD", ""),
        cookie=env("BEHULU_COOKIE", "").strip(),
        database_url=env("DATABASE_URL", "").strip(),
        jsonl_dir=Path(jsonl) if jsonl else None,
    )
