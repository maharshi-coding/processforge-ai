from __future__ import annotations

import pytest

from processforge.api.app import create_app
from processforge.api.service import ProcessForgeService
from processforge.config import Settings
from processforge.persistence.store import ProjectStore
from processforge.security.paths import Workspace


@pytest.fixture
def settings(tmp_path):
    # Point the model endpoint at an unused loopback port so the suite uses the
    # deterministic offline planner and never depends on a live Ollama server or a
    # particular model. Keeps tests fast and reproducible regardless of which model
    # is installed (a real model is exercised separately by the eval scripts).
    return Settings(home=tmp_path, ollama_host="http://127.0.0.1:1")


@pytest.fixture
def store(settings):
    return ProjectStore(Workspace(settings.workspace_root))


@pytest.fixture
def workspace(tmp_path):
    """A clean :class:`Workspace` jail rooted at a temp dir (for document imports)."""
    return Workspace(tmp_path / "ws")


@pytest.fixture
def service(store, settings):
    return ProcessForgeService(store=store, settings=settings)


@pytest.fixture
def client(service):
    from fastapi.testclient import TestClient

    return TestClient(create_app(service))
