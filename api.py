"""FastAPI application exposing production allocation operations."""
from pathlib import Path
from typing import List
import json
from fastapi import FastAPI, UploadFile, File, HTTPException, Query
from pydantic import BaseModel
from allocation_service import run_allocation

BASE_DIR = Path(__file__).resolve().parent
app = FastAPI()


def _resolve_path(relative_path: str, expected_root: Path) -> Path:
    """Return an absolute path ensuring it stays within ``expected_root``.

    Args:
        relative_path: User provided path relative to the repository root.
        expected_root: Directory that the resulting path must reside in.
    """
    candidate = (BASE_DIR / relative_path).resolve()
    try:
        candidate.relative_to(BASE_DIR)
    except ValueError:
        raise HTTPException(status_code=400, detail="path must be relative to workspace")
    try:
        candidate.relative_to(expected_root.resolve())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"path must be within {expected_root.name}/")
    return candidate


@app.post("/inputs/{kind}")
async def upload_input_file(
    kind: str,
    file: UploadFile = File(...),
    path: str = Query(..., description="Destination path relative to workspace"),
    overwrite: bool = False,
) -> dict:
    """Upload an input file for items, plants or settings."""
    if kind not in {"items", "plants", "settings"}:
        raise HTTPException(status_code=400, detail="invalid input kind")
    destination = _resolve_path(path, BASE_DIR / "inputs")
    if destination.exists() and not overwrite:
        raise HTTPException(status_code=409, detail="file already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    content = await file.read()
    with destination.open("wb") as fh:
        fh.write(content)
    return {"path": str(destination.relative_to(BASE_DIR))}


@app.get("/inputs")
def list_input_files(overwrite: bool = False) -> dict:  # overwrite retained for API consistency
    """List existing uploaded input files."""
    inputs_dir = BASE_DIR / "inputs"
    files: List[str] = []
    if inputs_dir.exists():
        for path in inputs_dir.rglob("*"):
            if path.is_file():
                files.append(str(path.relative_to(BASE_DIR)))
    return {"files": files}


class RunRequest(BaseModel):
    items_file: str
    plants_file: str
    settings_file: str
    output_file: str
    overwrite: bool = False


@app.post("/run")
def execute_run(req: RunRequest) -> dict:
    """Run the allocation optimizer using previously uploaded files."""
    items_path = _resolve_path(req.items_file, BASE_DIR)
    plants_path = _resolve_path(req.plants_file, BASE_DIR)
    settings_path = _resolve_path(req.settings_file, BASE_DIR)
    output_path = _resolve_path(req.output_file, BASE_DIR / "outputs")
    if output_path.exists() and not req.overwrite:
        raise HTTPException(status_code=409, detail="output file already exists")
    run_allocation(
        items_file=items_path,
        plants_file=plants_path,
        settings_file=settings_path,
        output_file=output_path,
    )
    return {"output_file": str(output_path.relative_to(BASE_DIR))}


@app.get("/outputs")
def list_output_files(overwrite: bool = False) -> dict:  # overwrite retained for API consistency
    """List existing output files."""
    outputs_dir = BASE_DIR / "outputs"
    files: List[str] = []
    if outputs_dir.exists():
        for path in outputs_dir.rglob("*"):
            if path.is_file():
                files.append(str(path.relative_to(BASE_DIR)))
    return {"files": files}


@app.get("/outputs/{file_path:path}")
def get_output_file(file_path: str, overwrite: bool = False) -> dict:  # overwrite retained for API consistency
    """Return the content of an existing output JSON file."""
    path = _resolve_path(file_path, BASE_DIR / "outputs")
    if not path.exists():
        raise HTTPException(status_code=404, detail="file not found")
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)
