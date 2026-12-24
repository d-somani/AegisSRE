# Import Alembic's migration execution context.
from alembic import context

# Import standard logging configuration utilities.
from logging.config import fileConfig

# Import our shared database configuration.
from app.core.database import (
    Base,
    get_database_url,
    get_engine
)

# Import our database model.

# This import registers the incidents table
# in Base.metadata.
from app.models.incident import IncidentModel
from app.models.diagnosis import DiagnosisModel
from app.models.ai_diagnosis import AIDiagnosisModel
from app.models.remediation import RemediationPlanModel

# Register the evidence table in SQLAlchemy metadata.
from app.models.evidence import EvidenceBundleModel

# Import models so their table definitions
# are registered with SQLAlchemy Base.metadata.

from app.models.investigation_job import InvestigationJobModel
from app.models.outbox_event import OutboxEventModel
# Access the Alembic configuration.
config = context.config

# Configure logging using alembic.ini.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)


# Collect metadata from all registered
# SQLAlchemy database models.
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """
    Generate SQL migration statements without
    connecting to the actual database.
    """

    context.configure(

        # Get connection configuration from
        # environment variables.
        url=get_database_url(),

        # Provide our database model metadata.
        target_metadata=target_metadata,

        # Render values directly in generated SQL.
        literal_binds=True,

        dialect_opts={
            "paramstyle": "named"
        }
    )

    # Run the migration inside a migration transaction.
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """
    Connect to PostgreSQL and apply migrations.
    """

    # Reuse the database configuration already
    # implemented in database.py.
    engine = get_engine()

    # Establish a database connection.
    with engine.connect() as connection:

        # Associate Alembic with PostgreSQL
        # and our SQLAlchemy database models.
        context.configure(
            connection=connection,
            target_metadata=target_metadata,

            # Detect changes to column data types.
            compare_type=True
        )

        # Execute the migration.
        with context.begin_transaction():
            context.run_migrations()


# Determine which execution mode Alembic is using.
if context.is_offline_mode():

    run_migrations_offline()

else:

    run_migrations_online()
