# Read configuration from environment variables.
import os

# Cache objects so that we do not recreate them
# for every incoming HTTP request.
from functools import lru_cache

# Type annotation for functions that use yield.
from collections.abc import Generator

# Import SQLAlchemy's database connection utilities.
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, URL

# Import ORM and session management utilities.
from sqlalchemy.orm import (
    DeclarativeBase,
    Session,
    sessionmaker
)


class Base(DeclarativeBase):
    """
    Parent class for our SQLAlchemy database models.

    Every database model, such as IncidentModel,
    will inherit from this class.
    """

    pass


def get_database_url() -> URL:
    """
    Build the PostgreSQL connection URL using
    environment variables.

    Credentials are not hardcoded in the source code.
    """

    return URL.create(

        # Use PostgreSQL with the Psycopg 3 driver.
        drivername="postgresql+psycopg",

        # Read the database username.
        username=os.environ["POSTGRES_USER"],

        # Read the database password.
        password=os.environ["POSTGRES_PASSWORD"],

        # Inside Kubernetes, postgres is our Service name.
        host=os.getenv("POSTGRES_HOST", "postgres"),

        # Default PostgreSQL network port.
        port=int(os.getenv("POSTGRES_PORT", "5432")),

        # Name of the database.
        database=os.environ["POSTGRES_DB"]
    )


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """
    Create and reuse a database engine.

    The engine manages database connections and
    maintains a connection pool.
    """

    return create_engine(

        # PostgreSQL connection information.
        get_database_url(),

        # Check whether a pooled connection is still
        # usable before giving it to the application.
        pool_pre_ping=True,

        # Keep up to three regular connections
        # available in the connection pool.
        pool_size=3,

        # Allow two additional temporary connections
        # when normal connections are occupied.
        max_overflow=2,

        # Do not wait indefinitely for a connection
        # to become available in the pool.
        pool_timeout=10,

        # Limit how long establishing a new database
        # connection can take.
        connect_args={
            "connect_timeout": 5
        },

        # Avoid printing every SQL statement.
        # SQL statements can contain sensitive information.
        echo=False,

        # Hide SQL parameter values from SQLAlchemy logs
        # and statement error representations.
        hide_parameters=True
    )


@lru_cache(maxsize=1)
def get_session_factory():
    """
    Create a reusable factory for database sessions.

    A session represents a unit of database work.
    """

    return sessionmaker(

        # Associate sessions with our database engine.
        bind=get_engine(),

        # Use the standard SQLAlchemy Session class.
        class_=Session,

        # Do not automatically expire model attributes
        # after a transaction is committed.
        expire_on_commit=False
    )


def get_db() -> Generator[Session, None, None]:
    """
    Provide a database session to FastAPI endpoints.

    The session is closed when request processing
    finishes, even if an exception occurs.
    """

    # Create a new session for this unit of work.
    with get_session_factory()() as session:

        # Provide the session to the calling function.
        yield session

    # Exiting the context manager closes the session
    # and releases its connection back to the pool.