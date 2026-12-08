import hashlib
import io
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from .storage import Database, utc_now

MAX_RESUME_BYTES = 12 * 1024 * 1024
SECTIONS = {
    "education": ("教育经历", "教育背景", "教育", "学历", "education"),
    "projects": ("项目经历", "项目经验", "项目", "projects"),
    "internships": ("实习经历", "实习经验", "实习", "工作经历", "internships", "experience"),
    "skills": ("专业技能", "技能清单", "技能", "技术栈", "skills"),
}


@dataclass(frozen=True)
class Profile:
    education: str = ""
    projects: str = ""
    internships: str = ""
    skills: str = ""
    other: str = ""


def extract_resume(filename: str, data: bytes) -> Profile:
    if not data or len(data) > MAX_RESUME_BYTES:
        raise ValueError("简历应非空且不超过 12 MB。")
    ext = Path(filename).suffix.lower()
    try:
        if ext in (".txt", ".md"):
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("gb18030")
        elif ext == ".docx":
            from docx import Document

            doc = Document(io.BytesIO(data))
            paragraphs = [p.text for p in doc.paragraphs]
            cells = [cell.text for table in doc.tables for row in table.rows for cell in row.cells]
            text = "\n".join(paragraphs + cells)
        elif ext == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data), strict=False)
            if reader.is_encrypted or len(reader.pages) > 40:
                raise ValueError("请上传可读取且不超过 40 页的 PDF。")
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        else:
            raise ValueError("简历支持 PDF、DOCX、TXT 或 Markdown。")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("无法解析简历文件，请检查文件格式。") from exc
    if not text.strip():
        raise ValueError("未提取到文字。扫描版 PDF 请先转换为可选中文字的版本。")
    groups = {"other": [], **{name: [] for name in SECTIONS}}
    current = "other"
    for line in filter(None, (line.strip() for line in text.splitlines())):
        heading, _, detail = re.sub(r"^#+\s*|^[一二三四五六七八九十0-9]+[、.．]\s*", "", line).replace(
            "：", ":"
        ).partition(":")
        section = next((key for key, names in SECTIONS.items() if heading.strip().casefold() in names), None)
        if section:
            current = section
            if detail.strip():
                groups[current].append(detail.strip())
        else:
            groups[current].append(line)
    return Profile(**{key: "\n".join(lines) for key, lines in groups.items()})


def redact_contact(text: str) -> str:
    text = re.sub(r"(?i)[\w.+-]+@[\w.-]+\.[a-z]{2,}", "[邮箱]", text)
    text = re.sub(r"(?<!\d)(?:\+?86[- ]?)?1[3-9](?:[- ]?\d){9}(?!\d)", "[手机]", text)
    text = re.sub(r"(?<!\d)\d{17}[\dXx](?!\d)", "[证件号]", text)
    return re.sub(r"(?im)\b(?:微信号|微信|姓名|住址)\s*[:：]\s*[^\n]+", "[个人信息]", text)


class Knowledge:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def decode(row: dict) -> dict:
        return row | {"profile": json.loads(row["profile"]), "directions": json.loads(row["directions"])}

    def add(
        self, label: str, filename: str, content: bytes, directions: list[str],
        *, recommend: Callable[[Profile], list[str]] | None = None,
    ) -> dict:
        label = label.strip()
        if not label or len(label) > 100:
            raise ValueError("简历名称应为 1 到 100 个字符。")
        filename = Path(filename.replace("\\", "/")).name
        digest = hashlib.sha256(content).hexdigest()
        profile = extract_resume(filename, content)
        supplied = directions or (recommend(profile) if recommend else [])
        tags = list(dict.fromkeys(tag.strip() for tag in supplied if tag.strip()))
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM resumes WHERE label=? AND digest=?", (label, digest)
            ).fetchone()
            if existing:
                resume_id = existing["id"]
            else:
                version = conn.execute(
                    "SELECT COALESCE(MAX(version), 0) + 1 FROM resumes WHERE label=?", (label,)
                ).fetchone()[0]
                cursor = conn.execute(
                    """INSERT INTO resumes (label, version, filename, digest, content, profile,
                                             directions, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (label, version, filename, digest, content, json.dumps(asdict(profile), ensure_ascii=False),
                     json.dumps(tags, ensure_ascii=False), utc_now()),
                )
                resume_id = cursor.lastrowid
        return self.get(resume_id)

    def set_directions(self, resume_id: int, directions: list[str]) -> None:
        tags = list(dict.fromkeys(tag.strip() for tag in directions if tag.strip()))
        with self.db.transaction() as conn:
            if not conn.execute(
                "UPDATE resumes SET directions=? WHERE id=?",
                (json.dumps(tags, ensure_ascii=False), resume_id),
            ).rowcount:
                raise ValueError("简历版本不存在。")

    def get(self, resume_id: int) -> dict:
        row = self.db.one("SELECT * FROM resumes WHERE id=?", (resume_id,))
        if row is None:
            raise ValueError("简历版本不存在。")
        return self.decode(row)

    def versions(self, latest: bool = False) -> list[dict]:
        clause = (
            "WHERE version=(SELECT MAX(s.version) FROM resumes s WHERE s.label=r.label)" if latest else ""
        )
        rows = self.db.all(
            "SELECT id, label, version, filename, profile, directions, created_at "
            f"FROM resumes r {clause} ORDER BY label, version DESC"
        )
        return [self.decode(row) for row in rows]
