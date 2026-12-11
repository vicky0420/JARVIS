import json
import re
from datetime import datetime, timezone
from pathlib import Path


SKILLS_DIR = Path(__file__).resolve().parent / "saved"


def _ensure_directory():
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)


def _normalize_name(name: str) -> str:
    """Convert a skill name into a safe filename."""
    name = name.strip().lower()
    name = re.sub(r"[^a-z0-9_-]+", "_", name)
    name = name.strip("_-")

    if not name:
        raise ValueError("Please provide a valid skill name.")

    return name


def _skill_path(name: str) -> Path:
    return SKILLS_DIR / f"{_normalize_name(name)}.json"


def save_skill(name: str, description: str, steps: list) -> dict:
    """Validate and save a reusable workflow."""
    _ensure_directory()

    if not isinstance(steps, list):
        raise ValueError("Skill steps must be provided as a list.")

    skill = {
        "name": name.strip(),
        "description": description.strip(),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "version": 1,
        "status": "draft",
        "steps": steps,
    }

    path = _skill_path(name)

    with path.open("w", encoding="utf-8") as file:
        json.dump(skill, file, indent=2, ensure_ascii=False)

    return skill


def load_skill(name: str) -> dict:
    """Load a saved workflow by name."""
    path = _skill_path(name)

    if not path.is_file():
        raise FileNotFoundError(f"No saved skill named '{name}' was found.")

    with path.open("r", encoding="utf-8") as file:
        skill = json.load(file)

    if not isinstance(skill, dict) or not isinstance(
        skill.get("steps"), list
    ):
        raise ValueError("The saved skill file has an invalid format.")

    return skill


def list_skills() -> list:
    """Return all saved workflows."""
    _ensure_directory()
    skills = []

    for path in sorted(SKILLS_DIR.glob("*.json")):
        try:
            with path.open("r", encoding="utf-8") as file:
                skill = json.load(file)

            if isinstance(skill, dict):
                skills.append({
                    "name": skill.get("name", path.stem),
                    "description": skill.get("description", ""),
                    "status": skill.get("status", "draft"),
                    "step_count": len(skill.get("steps", [])),
                    "filename": path.name,
                })
        except (OSError, json.JSONDecodeError):
            continue

    return skills


def delete_skill(name: str) -> bool:
    """Delete a saved workflow."""
    path = _skill_path(name)

    if not path.is_file():
        return False

    path.unlink()
    return True