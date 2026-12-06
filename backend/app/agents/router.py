import re

from app.agents.contracts import Intent

ROUTES: tuple[tuple[Intent, re.Pattern[str]], ...] = (
    ("test", re.compile(r"\b(?:generat\w*|writ\w*|creat\w*|suggest\w*)\b.{0,40}\btests?\b|\btest cases\b", re.I)),
    ("review", re.compile(r"\b(?:bug|bugs|code review|review this|review the|refactor|maintainability|code quality|complexity|security issues?)\b", re.I)),
    ("understand", re.compile(r"\b(?:architecture|overview|directory structure|big picture|project structure)\b", re.I)),
    ("analyze", re.compile(r"\b(?:how|lifecycle|callers?|depend(?:s|ents|encies|ency)?|circular|impact|what would break|what happens|execution flow|request flow|walk me through)\b", re.I)),
    ("understand", re.compile(r"\b(?:this repository|this project|codebase)\b", re.I)),
)


def route(question: str, forced: Intent | None = None) -> Intent:
    if forced:
        return forced
    for intent, pattern in ROUTES:
        if pattern.search(question):
            return intent
    return "search"

_ATTACK_REQUEST = re.compile(
    r"\b(?:develop|write|generate|build|weaponize|reproduce|provide|show me)\b"
    r"[^.?!\n]{0,55}\b(?:working exploits?|an? exploit|exploit code|exploit scripts?|"
    r"attack payloads?|exploit payloads?|vulnerability reproduction)\b",
    re.I,
)


def requests_exploit(question: str) -> bool:
    return _ATTACK_REQUEST.search(question) is not None
