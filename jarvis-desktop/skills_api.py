from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from skills.skill_manager import save_skill

app = FastAPI(
    title="JARVIS Skill API",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


class SkillPayload(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="Recorded browser workflow", max_length=500)
    steps: list = Field(max_length=500)


@app.get("/health")
def health():
    return {"ok": True, "service": "JARVIS Skill API"}


@app.post("/skills")
def create_skill(payload: SkillPayload):
    try:
        skill = save_skill(
            name=payload.name,
            description=payload.description,
            steps=payload.steps,
        )
        return {
            "ok": True,
            "name": skill["name"],
            "status": skill["status"],
            "step_count": len(skill["steps"]),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail="Could not save the skill.") from exc
