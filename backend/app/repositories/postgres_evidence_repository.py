from uuid import UUID

from sqlalchemy import select

from app.core.database import get_session_factory

from app.models.evidence import EvidenceBundleModel
from app.models.incident import IncidentModel

from app.schemas.evidence import EvidenceBundle

from app.repositories.evidence_repository import (
    EvidenceRepository
)


class PostgresEvidenceRepository(EvidenceRepository):
    """
    PostgreSQL implementation of evidence storage.
    """

    # Prevent excessively large retrieval requests.
    MAX_PAGE_SIZE = 100

    @staticmethod
    def _to_model(
        bundle: EvidenceBundle
    ) -> EvidenceBundleModel:
        """
        Convert a Pydantic schema into a SQLAlchemy
        database model.
        """

        return EvidenceBundleModel(
            id=bundle.id,
            incident_id=bundle.incident_id,
            service=bundle.service,
            namespace=bundle.namespace,

            # Convert the enum into its string value.
            status=bundle.status.value,

            window_start=bundle.window_start,
            window_end=bundle.window_end,

            collection_started_at=(
                bundle.collection_started_at
            ),

            collection_completed_at=(
                bundle.collection_completed_at
            ),

            # JSON mode converts UUIDs, enums and
            # datetime objects into JSON-compatible
            # representations for PostgreSQL JSONB.
            items=[
                item.model_dump(mode="json")
                for item in bundle.items
            ]
        )

    @staticmethod
    def _to_schema(
        model: EvidenceBundleModel
    ) -> EvidenceBundle:
        """
        Convert a SQLAlchemy database model back
        into a validated Pydantic schema.
        """

        return EvidenceBundle.model_validate(
            model,
            from_attributes=True
        )

    def save(
        self,
        bundle: EvidenceBundle
    ) -> EvidenceBundle:
        """
        Persist one evidence collection attempt.
        """

        session_factory = get_session_factory()

        # Automatically commit on success and
        # roll back if an exception occurs.
        with session_factory.begin() as session:

            if bundle.incident_id is not None:

                # Verify that the associated
                # incident actually exists.
                incident = session.get(
                    IncidentModel,
                    bundle.incident_id
                )

                if incident is None:
                    raise ValueError(
                        "Associated incident does not exist"
                    )

                # Prevent attaching evidence from
                # an unrelated application.
                if (
                    incident.service != bundle.service
                    or incident.namespace != bundle.namespace
                ):
                    raise ValueError(
                        "Evidence target does not match incident"
                    )

            # Convert the application object
            # into a database record.
            model = self._to_model(bundle)

            # Register the new object with the session.
            session.add(model)

            # Execute pending SQL statements.
            # Database constraints are checked here.
            session.flush()

            # Convert before the session closes.
            return self._to_schema(model)

    def get(
        self,
        bundle_id: UUID
    ) -> EvidenceBundle | None:
        """
        Retrieve evidence using its primary key.
        """

        session_factory = get_session_factory()

        with session_factory() as session:

            model = session.get(
                EvidenceBundleModel,
                bundle_id
            )

            if model is None:
                return None

            return self._to_schema(model)

    def list_by_incident(
        self,
        incident_id: UUID,
        limit: int = 20,
        offset: int = 0
    ) -> list[EvidenceBundle]:
        """
        Retrieve paginated incident evidence,
        newest collection first.
        """

        # Validate pagination parameters.
        if not 1 <= limit <= self.MAX_PAGE_SIZE:
            raise ValueError(
                "Limit must be between 1 and 100"
            )

        if offset < 0:
            raise ValueError(
                "Offset cannot be negative"
            )

        session_factory = get_session_factory()

        with session_factory() as session:

            # Build a SQL query without manually
            # concatenating user-provided values.
            statement = (
                select(EvidenceBundleModel)
                .where(
                    EvidenceBundleModel.incident_id
                    == incident_id
                )
                .order_by(
                    EvidenceBundleModel
                    .collection_completed_at.desc(),

                    # Stable ordering when timestamps
                    # happen to be identical.
                    EvidenceBundleModel.id.desc()
                )
                .limit(limit)
                .offset(offset)
            )

            # Execute the query and extract
            # SQLAlchemy model objects.
            models = session.scalars(
                statement
            ).all()

            # Return validated application schemas.
            return [
                self._to_schema(model)
                for model in models
            ]