"""Tunable settings for the crawler."""

# Claude model used to classify candidates.
CLAUDE_MODEL = "claude-haiku-5-5"

# Bump when the classifier prompt or schema changes meaningfully. Stored
# classifications from an older version are redone on the next runs (still
# capped by MAX_CLASSIFY). Entries without a version count as version 1.
CLASSIFIER_VERSION = 1

# How far back to look for newly created repos on each run.
LOOKBACK_DAYS = 14

# Minimum stars for a brand-new repo to be considered at all.
MIN_STARS_NEW = 5

# Max results kept per search query. Results are paged 100 at a time
# (GitHub stops at 1000); each extra page is one more search call.
PER_QUERY = 300

# Max new candidates sent to Claude per run (keeps cost predictable).
MAX_CLASSIFY = 120

# Max tracked repos re-checked for star growth per run.
MAX_RECHECK = 300

# A tracked repo is "Rising" when, since it was last shown, it gained at least
# RISING_MIN_GAIN stars AND either grew by RISING_MIN_RATIO (0.5 = +50%) or
# gained RISING_HIGH_GAIN stars. The second path lets bigger repos with
# steady growth qualify without needing to grow by half.
RISING_MIN_GAIN = 10
RISING_MIN_RATIO = 0.5
RISING_HIGH_GAIN = 50

# OpenPortsGames (crawler/openports.py): new catalogue repos classified per
# weekly run (each costs two GitHub API calls and one Claude call), and
# candidates whose stars are refreshed per run. The OpenPortsGames workflow
# clears a bigger backlog.
OPG_MAX_CLASSIFY = 200
OPG_MAX_RECHECK = 150

# GitHub search qualifiers. "{since}" is replaced with the lookback date.
SEARCH_QUERIES = [
    "topic:sdl2 created:>{since}",
    "topic:sdl created:>{since}",
    "topic:game-engine created:>{since}",
    "topic:emulator created:>{since}",
    "topic:decompilation created:>{since}",
    "topic:decomp created:>{since}",
    "topic:reverse-engineering topic:game created:>{since}",
    "topic:reimplementation created:>{since}",
    "topic:game language:C created:>{since}",
    "topic:game language:C++ created:>{since}",
    "topic:game language:Rust created:>{since}",
    "topic:love2d created:>{since}",
    "topic:godot topic:game created:>{since}",
    "decompilation in:name,description created:>{since}",
    "reimplementation in:name,description created:>{since}",
    "\"source port\" in:name,description created:>{since}",
    "emulator in:name,description created:>{since}",
    "SDL2 game in:name,description created:>{since}",
]
