from __future__ import annotations

import pytest

from processforge.api.app import create_app
from processforge.api.service import ProcessForgeService
from processforge.config import Settings
from processforge.persistence.store import ProjectStore
from processforge.security.paths import Workspace


@pytest.fixture
def settings(tmp_path):
    return Settings(home=tmp_path)


@pytest.fixture
def store(settings):
    return ProjectStore(Workspace(settings.workspace_root))


@pytest.fixture
def service(store, settings):
    return ProcessForgeService(store=store, settings=settings)


@pytest.fixture
def client(service):
    from fastapi.testclient import TestClient

    return TestClient(create_app(service))
