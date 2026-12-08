from .boss import BOSS
from .zhilian import ZHILIAN

PLATFORMS = {platform.key: platform for platform in (BOSS, ZHILIAN)}
