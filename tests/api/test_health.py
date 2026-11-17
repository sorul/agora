from pathlib import Path

from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings


def test_health_reports_ok_and_creates_database(tmp_path: Path) -> None:
  settings = Settings(_env_file=None, data_dir=tmp_path / 'data')
  app = create_app(settings)

  with TestClient(app) as client:
    response = client.get('/api/health')

  assert response.status_code == 200
  assert response.json() == {'status': 'ok'}
  assert settings.database_path.exists()


def test_unknown_route_returns_404(tmp_path: Path) -> None:
  app = create_app(Settings(_env_file=None, data_dir=tmp_path))

  with TestClient(app) as client:
    assert client.get('/api/missing').status_code == 404
