from collections.abc import Callable
from datetime import datetime

# Always time-zone aware. Passed in, so a test decides what time it is.
Clock = Callable[[], datetime]
