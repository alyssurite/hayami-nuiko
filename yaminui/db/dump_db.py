from pathlib import Path

# parse json
import msgspec

# logging
import structlog

# working with database
from sqlalchemy.orm import Session

# database engine
from yaminui.db import ENGINE

# database models
from yaminui.db.models import ArtWork, Channel, Post, User

# get logger
log = structlog.get_logger(__name__)


def row2dict(row) -> dict:
    """Convert table rows to dictionary

    Args:
        row (_type_): a row of table

    Returns:
        dict: row as dictionary
    """
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


def dumper(table, filename: str) -> None:
    """Helper function for dumping tables into files

    Args:
        table (_type_): Table name for exporting
        filename (str): name for file to dump Table in
    """
    log.info("Dumping %s...", table.__class__)
    dst = Path(".dump")
    with Session(ENGINE) as s:
        (dst / filename).with_suffix(".json").write_text(
            msgspec.json.format(
                msgspec.json.encode(
                    [row2dict(obj) for obj in s.query(table)], enc_hook=str
                ),
                indent=4,
            )
        )


def dump_db() -> None:
    """Dump database as it is"""
    log.info("Dumping all the tables...")
    dumper(User, "users")
    dumper(Channel, "channels")
    dumper(Post, "posts")
    dumper(ArtWork, "artworks")
    log.info("Done!")
