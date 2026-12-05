"""общие настройки api-тестов на временной базе sqlite."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

_runtime_dir = Path(tempfile.mkdtemp(prefix="sverkadoc-tests-"))
os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("STORAGE_DIR", str(_runtime_dir / "uploads"))


@pytest.fixture()
def client():
    """создаёт отдельный клиент без postgres и сети."""
    from fastapi.testclient import TestClient

    from app.database import Base, engine
    from app.main import app

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as test_client:
        yield test_client
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def project_id(client) -> str:
    response = client.post("/api/v1/projects", json={"name": "КЖ пилот"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.fixture()
def blank_pdf() -> bytes:
    """создаёт векторный pdf без текстового слоя прямо в тесте."""
    fitz = pytest.importorskip("fitz")
    document = fitz.open()
    document.new_page()
    try:
        return document.tobytes()
    finally:
        document.close()


@pytest.fixture()
def text_pdf() -> bytes:
    """создаёт простой векторный pdf с текстовым слоем."""
    fitz = pytest.importorskip("fitz")
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "FM-1 | Foundation plate | Concrete B25 | 3000x2000x300 | 2 | pcs")
    try:
        return document.tobytes()
    finally:
        document.close()
