# Import type annotations.
from typing import Callable
from uuid import UUID

# Import SQLAlchemy query construction.
from sqlalchemy import select

# Import PostgreSQL-specific INSERT functionality.
from sqlalchemy.dialects.postgresql import insert

# Import our database session factory.
from app.core.database import get_session_factory

# Import the database table model.
from app.models.incident import IncidentModel

# Import our existing Pydantic incident schema.
from app.schemas.incident import Incident

# Import the abstract repository contract.
from app.repositories.incident_repository import (
    IncidentRepository
)


class PostgresIncidentRepository(IncidentRepository):
    """
    Persistent incident repository backed by PostgreSQL.

    Implements the same interface as our existing
    in-memory repository.
    """

    @staticmethod
    def _to_values(incident: Incident) -> dict:
        """
        Convert a Pydantic incident into values that
        can be written to PostgreSQL.
        """

        # Preserve Python datetime and UUID objects.
        values = incident.model_dump()

        # Convert Python enums to their string values.
        values["severity"] = incident.severity.value

        values["alert_status"] = (
            incident.alert_status.value
        )

        values["status"] = incident.status.value

        return values

    @staticmethod
    def _to_schema(model: IncidentModel) -> Incident:
        """
        Convert a SQLAlchemy database object
        into our existing Pydantic incident schema.
        """

        # Read attributes directly from the ORM object.
        return Incident.model_validate(
            model,
            from_attributes=True
        )

    def upsert(
        self,
        incident: Incident,
        merge: Callable[[Incident], Incident]
    ) -> tuple[Incident, bool]:
        """
        Atomically create or update one incident.

        Return True when a new incident is created,
        otherwise return False.
        """

        session_factory = get_session_factory()

        # Open a session and a database transaction.
        #
        # Successful execution commits the transaction.
        # An exception causes an automatic rollback.
        with session_factory.begin() as session:

            # Attempt to insert the incident.
            statement = (
                insert(IncidentModel)
                .values(**self._to_values(incident))

                # If the same fingerprint and start time
                # already exist, do not create another row.
                .on_conflict_do_nothing(
                    constraint="uq_incident_occurrence"
                )

                # Return the inserted incident ID
                # if a new row was created.
                .returning(IncidentModel.id)
            )

            inserted_id = session.execute(
                statement
            ).scalar_one_or_none()

            # Insert succeeded without a conflict.
            if inserted_id is not None:

                return incident.model_copy(
                    deep=True
                ), True

            # A matching alert occurrence already exists.
            #
            # Lock its row before reading and updating it.
            query = (
                select(IncidentModel)

                .where(
                    IncidentModel.fingerprint
                    == incident.fingerprint,

                    IncidentModel.starts_at
                    == incident.starts_at
                )

                # Acquire a PostgreSQL row-level lock.
                .with_for_update()
            )

            # Retrieve the existing locked row.
            existing = session.execute(
                query
            ).scalar_one()

            # Convert the stored ORM object into
            # our business-layer Pydantic schema.
            existing_incident = self._to_schema(
                existing
            )

            # Reuse our Day 9 incident merge logic.
            updated = merge(existing_incident)

            # Convert the updated incident back
            # into database-compatible values.
            values = self._to_values(updated)

            # Apply updates to the existing ORM object.
            for name, value in values.items():

                # Never change the incident's identity
                # or original creation time.
                if name in {
                    "id",
                    "fingerprint",
                    "starts_at",
                    "created_at"
                }:
                    continue

                setattr(existing, name, value)

            # Send pending ORM changes to PostgreSQL.
            # This is not yet a committed transaction.
            session.flush()

            # Return the database-backed incident.
            result = self._to_schema(existing)

            # When execution exits the context manager,
            # the transaction commits and releases its lock.
            return result, False

    def get(
        self,
        incident_id: UUID
    ) -> Incident | None:
        """
        Retrieve an incident by its primary key.
        """

        # Create a database session.
        with get_session_factory()() as session:

            # Query using the incident's primary key.
            model = session.get(
                IncidentModel,
                incident_id
            )

            # Return None if no matching record exists.
            if model is None:
                return None

            # Convert the ORM model to our API schema.
            return self._to_schema(model)

    def list_all(self) -> list[Incident]:
        """
        Retrieve incidents, newest first.
        """

        with get_session_factory()() as session:

            # Build the database query.
            query = select(IncidentModel).order_by(
                IncidentModel.created_at.desc(),
                IncidentModel.id.desc()
            )

            # Execute the query and retrieve ORM objects.
            models = session.scalars(query).all()

            # Convert database objects into Pydantic schemas.
            return [
                self._to_schema(model)
                for model in models
            ]