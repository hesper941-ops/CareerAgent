import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, fields
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .platforms import PLATFORMS
from .storage import Database, utc_now

JOB_FIELDS = ("title", "company", "city", "area", "employment", "education", "jd")
LOCAL_SOURCE = "manual"
TRACKING = {"ka", "securityid", "tracking", "sessionid", "ref", "source", "spm", "position", "lid"}


def normalize(value: str) -> str:
    return "".join(
        char for char in unicodedata.normalize("NFKC", value).casefold() if char.isalnum()
    )


def city_key(city: str) -> str:
    return normalize(city).removesuffix("市")


def area_key(area: str, city: str) -> str:
    base = normalize(area)
    city_name = city_key(city)
    if city_name:
        base = base.removeprefix(city_name + "市").removeprefix(city_name)
    return re.sub(r"^(南山|福田|宝安|龙岗|罗湖|龙华|盐田|光明|坪山)区", r"\1", base)


def company_key(company: str) -> str:
    value = normalize(company)
    for suffix in ("股份有限公司", "有限责任公司", "有限公司"):
        if value.endswith(suffix) and len(value) - len(suffix) >= 2:
            return value.removesuffix(suffix)
    return value


def source_key(platform: str, url: str) -> str:
    host = urlsplit(url)
    path = host.path.rstrip("/")
    if platform == "boss":
        identifier = re.fullmatch(r"/job_detail/([\w-]+)(?:\.html)?", path, re.I)
    else:
        identifier = re.search(r"/((?:CC|JR)[\w-]+)(?:\.html?)?$", path, re.I)
    if identifier:
        return identifier.group(1)
    if path in {"", "/web/user", "/login", "/recommend", "/job", "/joblist", "/web/geek/jobs"}:
        raise ValueError("请使用单个岗位的详情链接。")
    params = sorted(
        (key, value) for key, value in parse_qsl(host.query, keep_blank_values=True)
        if key.casefold() not in TRACKING and not key.casefold().startswith("utm_")
    )
    return urlunsplit((host.scheme, host.netloc, path, urlencode(params), ""))


def platform_for_url(url: str) -> str:
    for key, platform in PLATFORMS.items():
        try:
            platform.check_url(url)
            source_key(key, url)
        except ValueError:
            continue
        return key
    raise ValueError("请填写 BOSS 直聘或智联招聘的岗位详情链接。")


@dataclass(frozen=True)
class JobInput:
    platform: str
    url: str
    title: str
    company: str
    city: str = ""
    area: str = ""
    employment: str = ""
    education: str = ""
    jd: str = ""

    @classmethod
    def parse(cls, raw: dict) -> "JobInput":
        names = {field.name for field in fields(cls)}
        if not isinstance(raw, dict) or raw.keys() - names:
            raise ValueError("岗位应为预定字段组成的对象。")
        data = {key: raw.get(key, "") for key in names}
        if any(not isinstance(value, str) for value in data.values()):
            raise ValueError("岗位字段应为文本。")
        data = {key: value.strip() for key, value in data.items()}
        if not normalize(data["title"]) or not company_key(data["company"]):
            raise ValueError("请填写岗位名称和公司名称。")
        if data["platform"] == LOCAL_SOURCE:
            if data["url"]:
                raise ValueError("带官网链接的岗位应选择对应平台。")
        elif platform_for_url(data["url"]) != data["platform"]:
            raise ValueError("岗位链接与所选平台不一致。")
        for key, value in data.items():
            if len(value) > {"jd": 16000, "url": 2500}.get(key, 240):
                raise ValueError(f"岗位字段 {key} 超出长度限制。")
        return cls(**data)

    @property
    def signature(self) -> str:
        if not self.city:
            return ""
        title = re.sub(r"\s*[(（【\[]\s*实习\s*[)）】\]]\s*$", "实习", self.title)
        return "|".join((company_key(self.company), normalize(title), city_key(self.city)))


class Jobs:
    def __init__(self, db: Database):
        self.db = db

    def import_batch(self, raw_jobs: list[dict]) -> list[int]:
        if not isinstance(raw_jobs, list) or not 1 <= len(raw_jobs) <= 200:
            raise ValueError("每批可导入 1 到 200 条人工整理的岗位。")
        jobs = [JobInput.parse(raw) for raw in raw_jobs]
        with self.db.transaction() as conn:
            return [self._import(conn, item) for item in jobs]

    @staticmethod
    def _import(conn, item: JobInput) -> int:
        key = (
            hashlib.sha256(json.dumps(
                [normalize(item.title), company_key(item.company), city_key(item.city),
                 area_key(item.area, item.city), item.jd], ensure_ascii=False,
            ).encode()).hexdigest()
            if item.platform == LOCAL_SOURCE else source_key(item.platform, item.url)
        )
        timestamp = utc_now()
        source = conn.execute(
            "SELECT job_id FROM job_sources WHERE platform=? AND source_key=?", (item.platform, key)
        ).fetchone()
        row = None
        if source:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (source["job_id"],)).fetchone()
        elif item.signature:
            candidates = conn.execute(
                """SELECT * FROM jobs j WHERE signature=? AND NOT EXISTS (
                       SELECT 1 FROM job_sources s WHERE s.job_id=j.id AND s.platform=?
                   )""",
                (item.signature, item.platform),
            )
            area = area_key(item.area, item.city)
            matches = [
                candidate for candidate in candidates
                if area and area_key(candidate["area"], candidate["city"]) == area
            ]
            if len(matches) == 1:
                row = matches[0]
        payload = tuple(getattr(item, field) for field in JOB_FIELDS)
        if row is None:
            cursor = conn.execute(
                """INSERT INTO jobs (signature, title, company, city, area, employment, education, jd, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (item.signature, *payload, timestamp),
            )
            job_id = cursor.lastrowid
        else:
            job_id = row["id"]
            values = tuple(
                new if new and (source or not row[field]) else row[field]
                for new, field in zip(payload, JOB_FIELDS, strict=True)
            )
            signature = item.signature or row["signature"]
            if values != tuple(row[field] for field in JOB_FIELDS) or signature != row["signature"]:
                conn.execute(
                    """UPDATE jobs SET signature=?, title=?, company=?, city=?, area=?, employment=?,
                                       education=?, jd=?, revision=revision+1, updated_at=? WHERE id=?""",
                    (signature, *values, timestamp, job_id),
                )
        conn.execute(
            """INSERT INTO job_sources (job_id, platform, source_key, url, imported_at) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(platform, source_key) DO UPDATE SET url=excluded.url, imported_at=excluded.imported_at""",
            (job_id, item.platform, key, item.url, timestamp),
        )
        return job_id

    def attach_source(self, job_id: int, url: str) -> None:
        url = url.strip()
        platform = platform_for_url(url)
        key = source_key(platform, url)
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT job_id FROM job_sources WHERE platform=? AND source_key=?", (platform, key)
            ).fetchone()
            if existing and existing["job_id"] != job_id:
                raise ValueError("该链接已属于另一条岗位。请在原岗位继续处理，以防重复投递。")
            if not conn.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone():
                raise ValueError("岗位不存在。")
            conn.execute(
                """INSERT INTO job_sources (job_id, platform, source_key, url, imported_at) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(platform, source_key) DO UPDATE SET url=excluded.url, imported_at=excluded.imported_at""",
                (job_id, platform, key, url, utc_now()),
            )

    def get(self, job_id: int) -> dict:
        row = self.db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
        if row is None:
            raise ValueError("岗位不存在。")
        return row

    def sources(self, job_id: int) -> list[dict]:
        return self.db.all(
            "SELECT id, platform, url FROM job_sources WHERE job_id=? ORDER BY id", (job_id,)
        )

    def catalog(self) -> list[dict]:
        return self.db.all(
            """SELECT j.*, a.state, a.score, a.reason, a.direction, a.source, a.flags, a.input_key,
                      a.created_at AS analyzed_at
               FROM jobs j LEFT JOIN analyses a ON a.job_id=j.id AND a.revision=j.revision
               ORDER BY a.score DESC, j.id DESC"""
        )

    def save_analysis(self, job_id: int, revision: int, input_key: str, result) -> bool:
        with self.db.transaction() as conn:
            current = conn.execute("SELECT revision FROM jobs WHERE id=?", (job_id,)).fetchone()
            if current is None or current["revision"] != revision:
                return False
            conn.execute(
                """INSERT INTO analyses (job_id, revision, input_key, state, score, reason, direction, source,
                                         flags, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(job_id) DO UPDATE SET revision=excluded.revision, input_key=excluded.input_key,
                       state=excluded.state, score=excluded.score, reason=excluded.reason, direction=excluded.direction,
                       source=excluded.source, flags=excluded.flags, created_at=excluded.created_at""",
                (job_id, revision, input_key, result.state, result.score, result.reason, result.direction,
                 result.source, json.dumps(result.flags, ensure_ascii=False), utc_now()),
            )
        return True
