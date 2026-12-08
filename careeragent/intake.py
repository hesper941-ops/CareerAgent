import hashlib
import json
import re

from .config import Paths
from .jobs import JOB_FIELDS, LOCAL_SOURCE, JobInput, Jobs, platform_for_url
from .knowledge import redact_contact
from .llm import JSONModel, LLMError
from .storage import utc_now

MAX_FEED_BYTES = 2_000_000
FIELDS = {
    "title": "岗位名称|职位名称|岗位|职位", "company": "公司名称|企业名称|公司|企业",
    "city": "城市|工作城市", "area": "工作地点|工作区域|办公地点|地点|区域",
    "employment": "求职类型|招聘类型|岗位类型|职位类型|用工类型",
    "education": "学历要求|最低学历|学历",
}
LINK = re.compile(r'https://[^\s<>"）】。；，、]+', re.I)


def parse_jd(text: str, model: JSONModel | None) -> dict:
    text = text.strip()
    if not 1 <= len(text) <= 16000:
        raise ValueError("岗位描述应为 1 到 16000 字。")
    result = {key: "" for key in JOB_FIELDS}
    for key, labels in FIELDS.items():
        match = re.search(rf"(?m)^\s*(?:{labels})\s*[:：]\s*([^\r\n]+)", text)
        if match:
            result[key] = match.group(1).strip()[:240]
    if model:
        try:
            parsed = model.complete(
                '提取招聘描述中明确已有的字段。缺少的信息用空字符串，不推测公司、地名或网址。'
                '输出 json {"title":"","company":"","city":"","area":"","employment":"","education":""}。',
                {"jd": redact_contact(LINK.sub("[链接]", text))[:9000]},
            )
            for key in FIELDS:
                value = parsed.get(key)
                if not result[key] and isinstance(value, str):
                    result[key] = value.strip()[:240]
        except LLMError:
            pass
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    first = lines[0]
    if (
        not result["title"] and len(first) <= 60 and not LINK.search(first)
        and re.search(r"工程师|实习生|助理|产品经理|intern|engineer", first, re.I)
    ):
        result["title"] = first
    if not result["company"]:
        for line in lines[:5]:
            if len(line) <= 65 and line.endswith(("有限公司", "公司", "工作室", "实验室")):
                result["company"] = line
                break
    for key, pattern in (
        ("city", r"(深圳|广州|东莞|北京|上海|杭州|成都|南京|武汉)(?:市|[·\s]|$)"),
        ("education", r"(本科及以上|硕士及以上|学历不限|本科|专科|大专|硕士|博士)"),
    ):
        match = re.search(pattern, text)
        if match and not result[key]:
            result[key] = match.group(1)
    if not result["employment"]:
        match = re.search(r"日常实习|暑期实习|在校实习|实习|全职|校招|intern", result["title"], re.I)
        if match:
            result["employment"] = match.group(0)
    result["jd"] = text
    result.update(platform=LOCAL_SOURCE, url="")
    for link in LINK.findall(text):
        url = link.rstrip(".,;)]")
        try:
            result["platform"] = platform_for_url(url)
        except ValueError:
            continue
        result["url"] = url
        break
    return result


def read_feed(content: bytes) -> list[dict]:
    if not 0 < len(content) <= MAX_FEED_BYTES:
        raise ValueError("岗位 JSON 文件应非空且不超过 2 MB。")
    try:
        rows = json.loads(content.decode("utf-8-sig"))
    except (ValueError, UnicodeError) as exc:
        raise ValueError("岗位文件应为 UTF-8 JSON。") from exc
    if not isinstance(rows, list) or not 1 <= len(rows) <= 200:
        raise ValueError("岗位文件应包含 1 到 200 条记录。")
    for row in rows:
        JobInput.parse(row)
    return rows


def collect_authorized(paths: Paths, jobs: Jobs) -> int:
    path = paths.data / "authorized_jobs.json"
    try:
        with path.open("rb") as stream:
            content = stream.read(MAX_FEED_BYTES + 1)
    except FileNotFoundError:
        return 0
    digest = hashlib.sha256(content).hexdigest()
    previous = jobs.db.one(
        "SELECT detail FROM operation_logs WHERE action='authorized_source' ORDER BY id DESC LIMIT 1"
    )
    if previous and previous["detail"].split(" ")[0] == digest:
        return 0
    rows = read_feed(content)
    count = len(set(jobs.import_batch(rows)))
    with jobs.db.transaction() as conn:
        conn.execute(
            "INSERT INTO operation_logs (action, detail, created_at) VALUES ('authorized_source', ?, ?)",
            (f"{digest} {count}", utc_now()),
        )
    return count
