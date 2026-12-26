"""Read-only artifact preview serving from shared `careops_artifacts` volume."""

from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse

router = APIRouter(prefix="/api/v1/artifacts", tags=["artifacts"])

ARTIFACT_ROOT = Path("/data/artifacts").resolve()
ALLOWED_FILENAMES = frozenset({"thermal.png", "rgb.png"})


@router.get("/{incident_id}/{filename}")
async def get_artifact(incident_id: UUID, filename: str) -> FileResponse:
    if filename not in ALLOWED_FILENAMES:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artifact filename not allowed.",
        )
    target = (ARTIFACT_ROOT / str(incident_id) / filename).resolve()
    if not str(target).startswith(str(ARTIFACT_ROOT)) or not target.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artifact not found.",
        )
    return FileResponse(target, media_type="image/png")

