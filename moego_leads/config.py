"""Load config.yaml, locations, and environment variables."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from dotenv import load_dotenv


def project_root() -> Path:
    override = os.environ.get("MOEGO_LEADS_ROOT")
    if override:
        return Path(override).resolve()
    cwd = Path.cwd()
    for candidate in (cwd, *cwd.parents):
        if (candidate / "config.yaml").exists() and (candidate / "moego_leads").is_dir():
            return candidate
    return cwd


class Config:
    def __init__(self, root: Path, data: dict) -> None:
        self.root = root
        self.data = data
        load_dotenv(root / ".env")
        identity = data.get("identity") or {}
        self.contact_email = (
            os.environ.get("CONTACT_EMAIL") or identity.get("contact_email") or ""
        ).strip()
        politeness = data.get("politeness") or {}
        template = politeness.get("user_agent_template") or "MoeGoLeads/0.1 (+mailto:{email})"
        self.user_agent = template.format(email=self.contact_email or "unset")
        self.serpapi_key = (
            os.environ.get("SERPAPI_API_KEY") or os.environ.get("SERPAPI_KEY") or ""
        ).strip()
        self.brave_key = (os.environ.get("BRAVE_SEARCH_API_KEY") or "").strip()
        self.hunter_key = (os.environ.get("HUNTER_API_KEY") or "").strip()

    @classmethod
    def load(cls, path: Path | None = None) -> Config:
        root = project_root()
        config_path = path or (root / "config.yaml")
        data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        return cls(config_path.parent, data)

    def path_for(self, key: str, default: str) -> Path:
        storage = self.data.get("storage") or {}
        raw = storage.get(key) or default
        path = Path(raw)
        if not path.is_absolute():
            path = self.root / path
        return path

    @property
    def database_path(self) -> Path:
        return self.path_for("database", "data/leads.sqlite")

    @property
    def raw_dir(self) -> Path:
        return self.path_for("raw_dir", "data/raw")

    @property
    def export_dir(self) -> Path:
        return self.path_for("export_dir", "data/exports")

    def section(self, name: str) -> dict:
        value = self.data.get(name) or {}
        if not isinstance(value, dict):
            return {}
        return value

    def locations(self) -> dict[str, list[str]]:
        discover = self.section("discover")
        relative = discover.get("locations_file") or "locations.yaml"
        path = self.root / relative
        loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        locations: dict[str, list[str]] = {}
        for code, cities in loaded.items():
            locations[str(code).upper()] = [str(city) for city in (cities or [])]
        return locations

    def seeds_path(self) -> Path:
        discover = self.section("discover")
        return self.root / (discover.get("seeds_file") or "seeds.txt")

    def search_provider(self) -> str | None:
        choice = str(self.section("discover").get("search_provider") or "auto").lower()
        if choice == "serpapi":
            return "serpapi" if self.serpapi_key else None
        if choice == "brave":
            return "brave" if self.brave_key else None
        if self.serpapi_key:
            return "serpapi"
        if self.brave_key:
            return "brave"
        return None

    def product(self) -> dict:
        return self.section("product")

    def score_weights(self) -> dict:
        return self.section("score")
