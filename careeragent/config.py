import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from dotenv import dotenv_values

PROJECT = Path(__file__).resolve().parent.parent
DEFAULT_MODEL = "deepseek-flash"
DEFAULT_API = "https://api.deepseek.com"


def load_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except yaml.YAMLError as exc:
        raise ValueError(f"{path.name} 的 YAML 格式有误。") from exc
    if value is None:
        return {}
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{path.name} 应为键值映射。")
    return value


def save_yaml(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, encoding="utf-8", mode="w", delete=False
    ) as temp:
        yaml.safe_dump(value, temp, allow_unicode=True, sort_keys=False)
    try:
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


@dataclass(frozen=True)
class Paths:
    home: Path

    @classmethod
    def local(cls) -> "Paths":
        return cls(Path(os.environ.get("CAREERAGENT_HOME", str(PROJECT))).resolve())

    @property
    def data(self) -> Path:
        return self.home / "data"

    @property
    def db(self) -> Path:
        return self.data / "careeragent.sqlite3"

    @property
    def preferences(self) -> Path:
        return self.home / "config" / "preferences.yaml"

    @property
    def api(self) -> Path:
        return self.home / "config" / "deepseek.local.yaml"


@dataclass(frozen=True)
class Preferences:
    cities: tuple[str, ...]
    areas: tuple[str, ...]
    strict_area: bool
    employment: tuple[str, ...]
    education: tuple[str, ...]
    student_only: bool
    directions: tuple[str, ...]
    excluded_keywords: tuple[str, ...]
    min_score: int

    @classmethod
    def from_dict(cls, values: dict) -> "Preferences":
        unknown = values.keys() - cls.__dataclass_fields__.keys()
        if unknown:
            raise ValueError("未知偏好字段 " + "、".join(sorted(unknown)))
        entries = {}
        for key in ("cities", "areas", "employment", "education", "directions", "excluded_keywords"):
            value = values.get(key, [])
            if not isinstance(value, (tuple, list)) or not all(isinstance(x, str) for x in value):
                raise ValueError(f"{key} 应为文本列表。")
            entries[key] = tuple(dict.fromkeys(item.strip() for item in value if item.strip()))
        for key in ("strict_area", "student_only"):
            value = values.get(key, False)
            if type(value) is not bool:
                raise ValueError(f"{key} 应为 true 或 false。")
            entries[key] = value
        score = values.get("min_score", 55)
        if type(score) is not int or not 0 <= score <= 100:
            raise ValueError("min_score 应为 0 到 100 的整数。")
        return cls(**entries, min_score=score)

    @classmethod
    def load(cls, paths: Paths) -> "Preferences":
        default = load_yaml(PROJECT / "config" / "preferences.example.yaml")
        return cls.from_dict(default | load_yaml(paths.preferences))

    def save(self, paths: Paths) -> None:
        save_yaml(paths.preferences, asdict(self))


@dataclass(frozen=True)
class DeepSeekSettings:
    model: str = DEFAULT_MODEL
    base_url: str = DEFAULT_API
    api_key: str = field(default="", repr=False)
    enabled: bool = False
    share_profile: bool = False

    def __post_init__(self):
        if not all(isinstance(value, str) for value in (self.model, self.base_url, self.api_key)):
            raise ValueError("模型、Base URL 和 API Key 应为文本。")
        if type(self.enabled) is not bool or type(self.share_profile) is not bool:
            raise ValueError("API 启用和资料共享设置应为布尔值。")
        if not self.model.strip():
            raise ValueError("请输入 DeepSeek 模型名称。")
        object.__setattr__(self, "model", self.model.strip())
        object.__setattr__(self, "api_key", self.api_key.strip())
        base = self.base_url.strip().rstrip("/")
        parts = urlsplit(base)
        safe_loopback = parts.hostname in {"127.0.0.1", "::1", "localhost"}
        if (
            not parts.hostname or parts.username is not None or parts.password is not None
            or parts.fragment or parts.query or "\\" in base or any(char.isspace() for char in base)
            or (parts.scheme != "https" and not (parts.scheme == "http" and safe_loopback))
        ):
            raise ValueError("DeepSeek Base URL 应为 HTTPS 或本机 HTTP 地址。")
        try:
            parts.port
        except ValueError as exc:
            raise ValueError("DeepSeek Base URL 的端口无效。") from exc
        object.__setattr__(self, "base_url", base)

    @classmethod
    def load(cls, paths: Paths) -> "DeepSeekSettings":
        local = load_yaml(paths.api)
        env_file = dotenv_values(paths.home / ".env", interpolate=False)

        def value(key: str, default: str) -> str:
            env_key = f"DEEPSEEK_{key.upper()}"
            return os.environ.get(env_key) or env_file.get(env_key) or local.get(key, default)

        return cls(
            model=value("model", DEFAULT_MODEL),
            base_url=value("base_url", DEFAULT_API),
            api_key=value("api_key", ""),
            enabled=local.get("enabled", False),
            share_profile=local.get("share_profile", False),
        )

    def save(self, paths: Paths, local_key: str) -> None:
        save_yaml(paths.api, asdict(self) | {"api_key": local_key})
