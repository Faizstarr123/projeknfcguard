"""database.py - All MySQL access for NFCGuard goes through this file."""

import logging
from contextlib import contextmanager

from mysql.connector import Error, pooling

import config

logger = logging.getLogger("nfcguard.database")

_pool = None


class DatabaseError(Exception):
    """Raised when something goes wrong with the database."""


def _get_pool():
    """Create the connection pool the first time it is needed."""
    global _pool
    if _pool is None:
        try:
            _pool = pooling.MySQLConnectionPool(
                pool_name="nfcguard_pool",
                pool_size=config.DB_POOL_SIZE,
                host=config.DB_HOST,
                port=config.DB_PORT,
                user=config.DB_USER,
                password=config.DB_PASSWORD,
                database=config.DB_NAME,
                charset="utf8mb4",
                time_zone=config.DB_TIME_ZONE,
                autocommit=False,
            )
        except Error as err:
            logger.error("Could not create connection pool: %s", err)
            raise DatabaseError(
                "Cannot connect to the database. Check that MySQL is running "
                "and that the DB_* values in your .env file are correct."
            ) from err
    return _pool


@contextmanager
def get_db():
    """
    Give a connection, then commit if all went well or roll back on error.

    Usage:
        with get_db() as conn:
            cur = conn.cursor(dictionary=True)
            cur.execute("SELECT ...", (value,))
    """
    try:
        conn = _get_pool().get_connection()
    except Error as err:
        logger.error("Could not get a connection: %s", err)
        raise DatabaseError("Database is busy or unavailable.") from err

    try:
        yield conn
        conn.commit()
    except Error as err:
        conn.rollback()
        logger.error("Database error: %s", err)
        raise DatabaseError(f"Database error: {err.msg}") from err
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()  # returns the connection to the pool


def fetch_all(query: str, params: tuple | None = None) -> list[dict]:
    """Run a SELECT and return all rows as a list of dictionaries."""
    with get_db() as conn:
        cur = conn.cursor(dictionary=True)
        try:
            cur.execute(query, params or ())
            return cur.fetchall()
        finally:
            cur.close()


def fetch_one(query: str, params: tuple | None = None) -> dict | None:
    """Run a SELECT and return the first row (or None)."""
    with get_db() as conn:
        cur = conn.cursor(dictionary=True)
        try:
            cur.execute(query, params or ())
            return cur.fetchone()
        finally:
            cur.close()


def execute(query: str, params: tuple | None = None) -> tuple[int, int]:
    """
    Run an INSERT / UPDATE / DELETE.
    Returns (rows_affected, last_inserted_id).
    """
    with get_db() as conn:
        cur = conn.cursor()
        try:
            cur.execute(query, params or ())
            return cur.rowcount, cur.lastrowid
        finally:
            cur.close()