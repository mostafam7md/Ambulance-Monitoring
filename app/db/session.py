from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import BASE_DIR, get_settings


def _absolute_sqlite_url(url: str) -> str:
    """sqlite:///./data/app.db would otherwise depend on the current directory."""
    parsed = make_url(url)
    db = parsed.database
    if parsed.get_backend_name() == "sqlite" and db and db != ":memory:" and not Path(db).is_absolute():
        return parsed.set(database=str((BASE_DIR / db).resolve())).render_as_string(hide_password=False)
    return url


def _ensure_sqlite_dir(url: str) -> None:
    db = make_url(url).database
    if db and db != ":memory:":
        Path(db).parent.mkdir(mode=0o700, parents=True, exist_ok=True)  # patient data + secret hashes


def install_sqlite_pragmas(engine: AsyncEngine, busy_timeout_ms: int) -> None:
    """Applied on every new DBAPI connection."""

    @event.listens_for(engine.sync_engine, "connect")
    def _on_connect(dbapi_conn, _record):  # noqa: ANN001
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        cur.close()


def create_engine(url: str | None = None) -> AsyncEngine:
    settings = get_settings()
    url = _absolute_sqlite_url(url or settings.database_url)
    _ensure_sqlite_dir(url)
    engine = create_async_engine(url, echo=settings.sql_echo)
    install_sqlite_pragmas(engine, settings.sqlite_busy_timeout_ms)
    return engine


engine = create_engine()
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request."""
    async with SessionLocal() as session:
        yield session
