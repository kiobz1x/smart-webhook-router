"""Configuração do banco de dados SQLite com SQLAlchemy."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Classe base para modelos ORM."""


def _ensure_sqlite_directory(database_url: str) -> None:
    """Garante que o diretório do arquivo SQLite exista antes de conectar."""
    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        return

    raw_path = database_url[len(prefix) :]
    if raw_path in ("", ":memory:") or raw_path.startswith("file:"):
        return

    db_path = Path(raw_path)
    if db_path.parent and str(db_path.parent) not in ("", "."):
        db_path.parent.mkdir(parents=True, exist_ok=True)


def create_db_engine(database_url: str) -> Engine:
    """Cria a engine SQLAlchemy configurada para SQLite ou outro banco."""
    _ensure_sqlite_directory(database_url)
    connect_args: dict[str, object] = {}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    return create_engine(database_url, connect_args=connect_args, future=True)


settings = get_settings()
engine: Engine = create_db_engine(settings.database_url)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)


def init_db(target_engine: Engine | None = None) -> None:
    """Cria as tabelas no banco caso ainda não existam."""
    # Importação local para garantir que os modelos estejam registrados no metadata.
    from app import models as _models  # noqa: F401

    Base.metadata.create_all(bind=target_engine or engine)


def get_db() -> Generator[Session, None, None]:
    """Dependência FastAPI que fornece uma sessão de banco por requisição."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db_connection(db: Session) -> bool:
    """Executa uma consulta leve para validar conectividade com o banco."""
    try:
        db.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
