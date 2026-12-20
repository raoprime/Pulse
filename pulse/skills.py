"""GitHub-style Markdown Skills loader & matcher for Pulse Desktop Agent.

Each skill lives in `skills/<name>.md` with lightweight YAML-like frontmatter:
---
name: chrome-browser
triggers: chrome, browser, youtube, google, tab, website, search, url
apps: chrome, msedge, brave
description: Fast keyboard-first control for web browsers
---
<concise step-by-step instructions & shortcuts>
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from dataclasses import dataclass
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"


@dataclass
class Skill:
    name: str
    description: str
    triggers: list[str]
    apps: list[str]
    body: str
    path: Path


def _parse_skill_file(path: Path) -> Skill | None:
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except Exception:
        return None
    if not raw:
        return None

    name = path.stem
    description = ""
    triggers: list[str] = []
    apps: list[str] = []
    body = raw

    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            header, body = parts[1], parts[2].strip()
            for line in header.splitlines():
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                k = k.strip().lower()
                v = v.strip()
                if k == "name" and v:
                    name = v
                elif k == "description":
                    description = v
                elif k == "triggers":
                    triggers = [t.strip().lower() for t in v.split(",") if t.strip()]
                elif k == "apps":
                    apps = [a.strip().lower() for a in v.split(",") if a.strip()]

    return Skill(
        name=name,
        description=description,
        triggers=triggers,
        apps=apps,
        body=body,
        path=path,
    )


class SkillRegistry:
    """Loads `.md` skills from `skills/` and matches the best ones for a goal."""

    def __init__(self, skills_dir: Path | None = None) -> None:
        self.skills_dir = skills_dir or SKILLS_DIR
        self._skills: list[Skill] = []
        self.reload()

    def reload(self) -> int:
        self._skills = []
        if not self.skills_dir.exists():
            return 0
        for p in sorted(self.skills_dir.glob("*.md")):
            sk = _parse_skill_file(p)
            if sk is not None:
                self._skills.append(sk)
        return len(self._skills)

    def list_skills(self) -> list[dict[str, str]]:
        return [
            {"name": s.name, "description": s.description, "file": s.path.name}
            for s in self._skills
        ]

    def match(self, goal: str, active_window: str = "", top_k: int = 2) -> list[Skill]:
        text = f"{goal} {active_window}".lower()
        tokens = set(re.findall(r"[a-z0-9_+-]+", text))
        aliases = {"watsapp":"whatsapp", "whatsap":"whatsapp", "bhejna":"message",
                   "dhundo":"search", "dhundho":"search", "khojo":"search",
                   "gaana":"music", "awaaz":"volume", "kholna":"open"}
        tokens.update({aliases[t] for t in tokens if t in aliases})
        scored: list[tuple[int, Skill]] = []
        for sk in self._skills:
            score = 0
            for trig in sk.triggers:
                if " " in trig:
                    if trig in text:
                        score += 4
                elif trig in tokens:
                    score += 3
                elif len(trig) >= 5 and any(abs(len(t)-len(trig)) <= 2 and
                        SequenceMatcher(None, trig, t).ratio() >= .83 for t in tokens):
                    score += 1
            for app in sk.apps:
                if app in text:
                    score += 3
            if score > 0:
                scored.append((score, sk))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [sk for _, sk in scored[:top_k]]

    def format_prompt_block(self, goal: str, active_window: str = "", top_k: int = 2) -> str:
        matched = self.match(goal, active_window=active_window, top_k=top_k)
        if not matched:
            return ""
        chunks = ["RELEVANT SKILLS (follow these exact shortcuts/workflows):"]
        for sk in matched:
            chunks.append(f"### Skill: {sk.name}\n{sk.body}")
        return "\n\n".join(chunks)
