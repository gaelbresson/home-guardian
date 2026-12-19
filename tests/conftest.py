import os, sys, tempfile, importlib
from pathlib import Path
import pytest
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

@pytest.fixture()
def client(monkeypatch):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("HG_DATA", d)
    monkeypatch.setenv("HG_MASTER_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("HG_TESTING", "1")
    for m in [m for m in list(sys.modules) if m == "app" or m.startswith("app.")]:
        del sys.modules[m]
    from fastapi.testclient import TestClient
    from app import main, auth
    with TestClient(main.app, base_url="http://hg.test") as c:
        c.hgauth = auth
        yield c
