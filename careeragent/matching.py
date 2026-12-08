import re
from dataclasses import asdict, dataclass

from .config import Preferences
from .jobs import city_key, normalize
from .knowledge import Profile, redact_contact
from .llm import JSONModel, LLMError

ALIASES = {
    "机器人开发": ("机器人", "robotics", "ROS", "ROS2", "机械臂"),
    "强化学习运动控制": ("强化学习", "运动控制", "locomotion", "Isaac Lab", "MuJoCo"),
    "机器人算法": ("SLAM", "路径规划", "机器人算法", "运动规划", "定位建图", "传感器融合"),
    "嵌入式开发": ("嵌入式", "STM32", "RTOS", "单片机", "embedded"),
    "机器人产品经理": ("机器人产品", "机器人产品经理"),
}
SKILL_TERMS = (
    "Python", "C++", "ROS2", "ROS", "Linux", "STM32", "FreeRTOS", "PyTorch",
    "MuJoCo", "Isaac Lab", "SLAM", "强化学习", "运动控制", "产品调研",
)


def contains(text: str, word: str) -> bool:
    if word.isascii() and word.replace(" ", "").isalnum():
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", text, re.I))
    return word.casefold() in text.casefold()


def resume_directions(profile: Profile, directions: tuple[str, ...]) -> list[str]:
    text = "\n".join(asdict(profile).values())
    counts = {
        direction: sum(1 for term in set((direction, *ALIASES.get(direction, ()))) if contains(text, term))
        for direction in directions
    }
    return sorted((direction for direction in directions if counts[direction]), key=counts.get, reverse=True)[:3]


def hard_filters(job: dict, pref: Preferences) -> tuple[list[str], list[str]]:
    rejects, unknown = [], []
    if pref.cities:
        if not job["city"]:
            unknown.append("缺少城市")
        elif city_key(job["city"]) not in {city_key(city) for city in pref.cities}:
            rejects.append("城市不符合偏好")
    if pref.strict_area and pref.areas:
        if not job["area"]:
            unknown.append("缺少工作区域或地点")
        elif not any(contains(job["area"], item) for item in pref.areas):
            if normalize(job["area"]).removesuffix("区") in {"南山", "深圳", "待定", "未知"}:
                unknown.append("工作区域需核实到具体地点")
            else:
                rejects.append("工作区域不符合偏好")
    title, description = job["title"], job["jd"]
    if pref.employment:
        if job["employment"]:
            if not any(contains(job["employment"], item) for item in pref.employment):
                rejects.append("求职类型不符合偏好")
        elif not any(contains(title, item) for item in pref.employment):
            if any(item in title for item in ("正式", "全职", "社招", "劳务派遣")):
                rejects.append("求职类型不符合偏好")
            else:
                unknown.append("缺少明确的求职类型")
    if pref.education:
        degree = job["education"]
        if not degree:
            advanced = re.search(r"(?:学历要求[:：]?\s*|仅限|须为|要求)(硕士|博士)", description)
            if advanced:
                degree = advanced.group(1)
            elif not any(contains(description, item) for item in pref.education):
                unknown.append("学历要求待核对")
        if degree and not any(contains(degree, item) for item in pref.education):
            rejects.append("学历条件不符合偏好")
    if pref.student_only and any(
        item in description or item in title for item in (
            "仅限应届", "仅招应届", "仅应届毕业生", "不招在校", "不接受在校", "须已毕业", "仅限已毕业",
        )
    ):
        rejects.append("岗位明确排除在校生")
    for word in pref.excluded_keywords:
        if contains(f"{title}\n{description}", word):
            rejects.append(f"命中排除词 {word}")
    return rejects, unknown


@dataclass(frozen=True)
class Match:
    state: str
    score: int
    reason: str
    direction: str
    source: str
    flags: tuple[str, ...]


def profile_evidence(resumes: list[dict], limit: int = 4) -> list[dict]:
    return [
        {
            "directions": [redact_contact(tag)[:80] for tag in row["directions"][:8]],
            **{
                key: redact_contact(row["profile"].get(key, ""))[:700]
                for key in ("education", "projects", "internships", "skills")
            },
        }
        for row in resumes[:limit]
    ]


def validate_model(data: dict, choices: tuple[str, ...]) -> tuple[int, str, str, tuple[str, ...]]:
    score, reason, direction = data.get("score"), data.get("reason"), data.get("direction", "")
    concerns = data.get("concerns", [])
    if (
        type(score) is not int or not 0 <= score <= 100 or not isinstance(reason, str) or not reason.strip()
        or not isinstance(direction, str) or (direction and direction not in choices)
        or not isinstance(concerns, list) or any(not isinstance(item, str) for item in concerns)
    ):
        raise LLMError("DeepSeek 匹配结果字段不符合预期。")
    return score, reason.strip()[:500], direction, tuple(item.strip()[:180] for item in concerns[:5])


def analyze(
    job: dict, pref: Preferences, resumes: list[dict], model: JSONModel | None = None,
    share_profile: bool = False, weights: dict[str, float] | None = None,
) -> Match:
    rejects, unknown = hard_filters(job, pref)
    if rejects:
        return Match("filtered", 0, "；".join(rejects), "", "rules", tuple(unknown))

    text = f"{job['title']}\n{job['jd']}"
    title = job["title"]
    hits = {
        direction: sum(1 + contains(title, term) for term in set((direction, *ALIASES.get(direction, ())))
                       if contains(text, term))
        for direction in pref.directions
    }
    direction = max(hits, key=hits.get) if any(hits.values()) else ""
    skills = " ".join(row["profile"].get("skills", "") for row in resumes)
    overlap = [term for term in SKILL_TERMS if contains(text, term) and contains(skills, term)]
    area_hit = any(contains(job["area"], area) for area in pref.areas)
    score = 23 + (34 + min(16, hits[direction] * 3) if direction else (20 if not pref.directions else 0))
    score += min(14, 3 * len(overlap)) + (8 if area_hit else 0)
    reasons = [f"岗位关键词指向{direction}" if direction else "暂无明确的目标方向关键词"]
    if overlap:
        reasons.append("简历技能交集 " + "、".join(overlap))
    if area_hit:
        reasons.append("地点命中偏好")
    reason, source, concerns = "；".join(reasons), "rules", ()
    if model:
        try:
            analysis = model.complete(
                '依据条件和 JD 评估 0-100 分，以中文给理由。方向只能取 preferences.directions 或空字符串。'
                '考虑简历证据，缺少资料时明确标注。json 格式 {"score": 70, "reason": "...", '
                '"direction": "", "concerns": ["..."]}。',
                {
                    "job": {
                        key: redact_contact(job[key])[:7000]
                        for key in ("title", "company", "city", "area", "employment", "education", "jd")
                    },
                    "preferences": asdict(pref),
                    "experience": profile_evidence(resumes) if share_profile else [],
                },
            )
            score, reason, direction, concerns = validate_model(analysis, pref.directions)
            source = "deepseek"
        except LLMError:
            source = "fallback"
            concerns = ("DeepSeek 暂不可用，已采用本地规则评分。",)
    adjustment = round((weights or {}).get(direction, 0))
    if adjustment:
        reason += f"；历史反馈调整 {adjustment:+d} 分"
    score = max(0, min(100, score + adjustment))
    state = "review" if unknown else "recommended" if score >= pref.min_score else "below_threshold"
    return Match(state, score, reason, direction, source, tuple(unknown) + concerns)
