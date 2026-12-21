import sqlite3
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app.config import DATABASE_URL, BASE_DIR, PROJECT_DIR
from app.models import Base


connect_args = (
    {"check_same_thread": False}
    if DATABASE_URL.startswith("sqlite")
    else {}
)

engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False
)


def _sqlite_path():
    if not DATABASE_URL.startswith("sqlite:///"):
        return None

    raw_path = DATABASE_URL[len("sqlite:///"):]

    if raw_path == ":memory:":
        return None

    return Path(raw_path).resolve()


def _backup_before_migration(path: Path):
    if not path.exists() or path.stat().st_size == 0:
        return

    source = None
    backup = None

    try:
        source = sqlite3.connect(str(path))

        tables = {
            row[0]
            for row in source.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }

        needs_backup = False

        if "users" in tables:
            columns = {
                row[1]
                for row in source.execute("PRAGMA table_info(users)")
            }
            needs_backup |= "role" not in columns

        if "tickets" in tables:
            columns = {
                row[1]
                for row in source.execute("PRAGMA table_info(tickets)")
            }
            needs_backup |= "admin_reply" not in columns

        if needs_backup:
            folder = PROJECT_DIR / "backups" / "automatic"
            folder.mkdir(parents=True, exist_ok=True)

            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            target = folder / f"ainova_before_migration_{stamp}.db"

            backup = sqlite3.connect(str(target))
            source.backup(backup)

    except sqlite3.Error as exc:
        raise RuntimeError(
            "Could not create a safety backup before database migration"
        ) from exc

    finally:
        if backup:
            backup.close()

        if source:
            source.close()


def init_database():
    path = _sqlite_path()

    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        _backup_before_migration(path)

    Base.metadata.create_all(bind=engine)

    if not DATABASE_URL.startswith("sqlite"):
        return

    with engine.begin() as connection:
        inspector = inspect(connection)
        tables = set(inspector.get_table_names())

        if "users" in tables:
            columns = {
                column["name"]
                for column in inspector.get_columns("users")
            }

            if "role" not in columns:
                connection.execute(
                    text(
                        "ALTER TABLE users "
                        "ADD COLUMN role VARCHAR(30) "
                        "NOT NULL DEFAULT 'user'"
                    )
                )

        if "tickets" in tables:
            columns = {
                column["name"]
                for column in inspector.get_columns("tickets")
            }

            if "admin_reply" not in columns:
                connection.execute(
                    text("ALTER TABLE tickets ADD COLUMN admin_reply TEXT")
                )

            if "updated_at" not in columns:
                connection.execute(
                    text("ALTER TABLE tickets ADD COLUMN updated_at DATETIME")
                )


def get_db():
    db = SessionLocal()

    try:
        yield db
    finally:
        db.close()