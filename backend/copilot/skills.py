#
# Skills: playbooks in skills/*.md that the copilot loads when a task calls for one. Adding a file
# adds a skill. Each starts with a small header:
#
#   ---
#   name: fix-from-calls
#   description: When a call or a pattern in calls went wrong and the agent should be changed.
#   ---
#

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

SKILLS_DIR = Path(__file__).parent / "skills"


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    text: str


def load_skills(directory: Path = SKILLS_DIR) -> dict[str, Skill]:
    skills = [_parse(p) for p in sorted(directory.glob("*.md"))]
    return {s.name: s for s in skills}


def _parse(path: Path) -> Skill:
    _, header, text = path.read_text().split("---\n", 2)
    fields = dict(line.split(":", 1) for line in header.strip().splitlines())
    return Skill(name=fields["name"].strip(), description=fields["description"].strip(), text=text.strip())
