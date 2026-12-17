import pytest

from careeragent.config import Paths, Preferences


@pytest.fixture
def configured_preferences(tmp_path):
    prefs = Preferences.from_dict({
        "cities": ["深圳"],
        "areas": ["科技园", "大冲"],
        "strict_area": True,
        "employment": ["实习"],
        "education": ["本科"],
        "student_only": True,
        "directions": ["机器人算法", "强化学习运动控制", "嵌入式开发"],
    })
    prefs.save(Paths(tmp_path))
    return prefs
