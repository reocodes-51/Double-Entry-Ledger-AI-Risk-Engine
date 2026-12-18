from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.ledger.graph_dsa import graph_tracker
from app.ledger.service import ensure_genesis_account
from app.main import app
from app.risk.detector import risk_engine


@pytest.fixture()
def test_db_session(tmp_path: Path):
    db_file = tmp_path / "test_ledger.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    graph_tracker.reset()
    risk_engine.ensure_loaded()

    with TestingSessionLocal() as session:
        ensure_genesis_account(session)
        yield session


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "api_test_ledger.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    graph_tracker.reset()
    risk_engine.ensure_loaded()

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestingSessionLocal() as s:
        ensure_genesis_account(s)

    with TestClient(app) as c:
        yield c

    app.dependency_overrides.clear()
