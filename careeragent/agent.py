import hashlib
import json
from dataclasses import asdict, dataclass

from .config import DeepSeekSettings, Paths, Preferences
from .followup import Followup
from .jobs import Jobs
from .knowledge import Knowledge
from .llm import DeepSeek, JSONModel
from .matching import Match, analyze
from .storage import Database


def get_model(settings: DeepSeekSettings) -> JSONModel | None:
    return DeepSeek(settings) if settings.enabled and settings.api_key else None


@dataclass
class AnalysisAgent:
    preferences: Preferences
    settings: DeepSeekSettings
    resumes: list[dict]
    weights: dict[str, float]
    model: JSONModel | None

    @classmethod
    def load(cls, db: Database, paths: Paths) -> "AnalysisAgent":
        settings = DeepSeekSettings.load(paths)
        return cls(
            Preferences.load(paths), settings, Knowledge(db).versions(latest=True),
            Followup(db).weights(), get_model(settings),
        )

    @property
    def input_key(self) -> str:
        data = {
            "prefs": asdict(self.preferences),
            "model": self.settings.model if self.model else None,
            "base": self.settings.base_url if self.model else None,
            "share": self.settings.share_profile,
            "resumes": [(row["id"], row["directions"]) for row in self.resumes],
            "weights": self.weights,
        }
        value = json.dumps(data, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(value.encode()).hexdigest()

    def candidates(self, jobs: Jobs, force: bool) -> list[dict]:
        rows = jobs.catalog()
        key = self.input_key
        stale = [row for row in rows if row["input_key"] != key]
        fresh = sorted(
            (row for row in rows if row["input_key"] == key),
            key=lambda row: (row["analyzed_at"], row["id"]),
        )
        return stale + [row for row in fresh if force or row["source"] == "fallback"]

    def score(self, job: dict) -> Match:
        return analyze(
            job, self.preferences, self.resumes, self.model,
            self.settings.share_profile, self.weights,
        )
