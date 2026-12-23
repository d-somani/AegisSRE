import re

from typing import Any

from kubernetes import client, config
from kubernetes.client.exceptions import ApiException
from kubernetes.config.config_exception import ConfigException
from urllib3.exceptions import HTTPError

from app.integrations.http_client import IntegrationError


class KubernetesClient:
    """
    Read-only integration for collecting
    Kubernetes infrastructure evidence.
    """

    # Restrict investigations to our demo namespace.
    ALLOWED_NAMESPACES = {"aegis-apps"}

    # Connection timeout and read timeout in seconds.
    REQUEST_TIMEOUT = (3, 10)

    def __init__(self, api_client: client.ApiClient):

        # Inject the API client instead of creating
        # credentials inside every method.
        self.api_client = api_client

        # Core Kubernetes resources.
        self.core_api = client.CoreV1Api(api_client)

        # Application workload resources.
        self.apps_api = client.AppsV1Api(api_client)

    @classmethod
    def from_environment(
        cls,
        in_cluster: bool = False
    ):
        """
        Create a client using local kubeconfig
        or an in-cluster ServiceAccount.
        """

        # Keep configuration isolated instead of
        # modifying the global SDK configuration.
        configuration = client.Configuration()

        try:

            if in_cluster:

                # Authenticate from inside Kubernetes.
                config.load_incluster_config(
                    client_configuration=configuration
                )

            else:

                # Authenticate using local kubeconfig.
                # Explicitly select our Kind cluster.
                config.load_kube_config(
                    context="kind-aegis",
                    client_configuration=configuration
                )

        except ConfigException as exc:

            raise IntegrationError(
                "Kubernetes authentication configuration failed"
            ) from exc

        # Create an independent Kubernetes API client.
        api_client = client.ApiClient(
            configuration=configuration
        )

        return cls(api_client)

    def _validate_target(
        self,
        namespace: str,
        service: str
    ) -> None:
        """
        Validate the investigation target.
        """

        # Prevent investigation outside the
        # explicitly allowed application namespace.
        if namespace not in self.ALLOWED_NAMESPACES:

            raise ValueError(
                "Namespace is not allowed"
            )

        # Restrict service names to DNS-style names.
        # This also prevents selector manipulation.
        if not re.fullmatch(
            r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
            service
        ):

            raise ValueError(
                "Invalid service name"
            )

    @staticmethod
    def _timestamp(value):
        """
        Convert SDK datetime objects into
        JSON-compatible timestamp strings.
        """

        return value.isoformat() if value else None

    def _container_state(
        self,
        state
    ) -> dict[str, Any] | None:
        """
        Normalize Kubernetes container states.
        """

        if state is None:
            return None

        if state.waiting is not None:

            return {
                "type": "waiting",
                "reason": state.waiting.reason,
                "message": state.waiting.message
            }

        if state.running is not None:

            return {
                "type": "running",
                "started_at": self._timestamp(
                    state.running.started_at
                )
            }

        if state.terminated is not None:

            return {
                "type": "terminated",
                "reason": state.terminated.reason,
                "exit_code": state.terminated.exit_code,
                "message": state.terminated.message,
                "started_at": self._timestamp(
                    state.terminated.started_at
                ),
                "finished_at": self._timestamp(
                    state.terminated.finished_at
                )
            }

        # No recognized container state was reported.
        return None

    def get_pods(
        self,
        service: str,
        namespace: str = "aegis-apps"
    ) -> list[dict[str, Any]]:
        """
        Retrieve pods belonging to an application.
        """

        self._validate_target(namespace, service)

        try:

            # Discover pods using stable labels.
            response = self.core_api.list_namespaced_pod(
                namespace=namespace,
                label_selector=f"app={service}",
                _request_timeout=self.REQUEST_TIMEOUT
            )

        except ApiException as exc:

            raise IntegrationError(
                f"Kubernetes pod query failed: HTTP {exc.status}"
            ) from exc

        except HTTPError as exc:

            raise IntegrationError(
                "Kubernetes API connection failed"
            ) from exc

        pods = []

        for pod in response.items:

            containers = []

            # A newly created pod may not have
            # container status information yet.
            for container in (
                pod.status.container_statuses or []
            ):

                containers.append({
                    "name": container.name,
                    "ready": container.ready,
                    "restart_count": container.restart_count,

                    # Current container state.
                    "state": self._container_state(
                        container.state
                    ),

                    # Previous container state.
                    "last_state": self._container_state(
                        container.last_state
                    )
                })

            pods.append({
                "name": pod.metadata.name,
                "uid": pod.metadata.uid,
                "namespace": pod.metadata.namespace,
                # Preserve selector and spec identity for later OOM attribution.
                # Older bundles lack these fields and must abstain when unsure.
                "labels": {"app": (pod.metadata.labels or {}).get("app")},
                "container_names": [container.name for container in pod.spec.containers],
                "node": pod.spec.node_name,
                "phase": pod.status.phase,
                "reason": pod.status.reason,

                "created_at": self._timestamp(
                    pod.metadata.creation_timestamp
                ),

                "deletion_timestamp": self._timestamp(
                    pod.metadata.deletion_timestamp
                ),

                "conditions": [
                    {
                        "type": condition.type,
                        "status": condition.status,
                        "reason": condition.reason,
                        "message": condition.message
                    }
                    for condition in (
                        pod.status.conditions or []
                    )
                ],

                "containers": containers
            })

        return pods

    def get_deployment(
        self,
        service: str,
        namespace: str = "aegis-apps"
    ) -> dict[str, Any]:
        """
        Compare desired and observed deployment state.
        """

        self._validate_target(namespace, service)

        try:

            # Our demo deployment names match
            # their corresponding service names.
            deployment = (
                self.apps_api.read_namespaced_deployment(
                    name=service,
                    namespace=namespace,
                    _request_timeout=self.REQUEST_TIMEOUT
                )
            )

        except ApiException as exc:

            raise IntegrationError(
                f"Kubernetes deployment query failed: HTTP {exc.status}"
            ) from exc

        except HTTPError as exc:

            raise IntegrationError(
                "Kubernetes API connection failed"
            ) from exc

        status = deployment.status

        return {
            "name": deployment.metadata.name,
            "uid": deployment.metadata.uid,
            "namespace": namespace,

            # Desired number of replicas.
            "desired_replicas": deployment.spec.replicas,

            # Observed replica counts.
            "current_replicas": status.replicas or 0,
            "ready_replicas": status.ready_replicas or 0,
            "available_replicas": status.available_replicas or 0,
            "updated_replicas": status.updated_replicas or 0,
            "unavailable_replicas": status.unavailable_replicas or 0,

            # Check whether the controller has observed
            # the latest desired configuration.
            "generation": deployment.metadata.generation,
            "observed_generation": status.observed_generation,

            "conditions": [
                {
                    "type": condition.type,
                    "status": condition.status,
                    "reason": condition.reason,
                    "message": condition.message
                }
                for condition in (
                    status.conditions or []
                )
            ]
        }

    def get_events(
        self,
        service: str,
        namespace: str = "aegis-apps",
        limit: int = 50
    ) -> list[dict[str, Any]]:
        """
        Retrieve recent events associated with
        the application's current pods and deployment.
        """

        self._validate_target(namespace, service)

        if not 1 <= limit <= 200:

            raise ValueError(
                "Event limit must be between 1 and 200"
            )

        # Discover the application's current resources.
        pods = self.get_pods(service, namespace)
        deployment = self.get_deployment(service, namespace)

        # Use resource UIDs instead of names to avoid
        # mixing events from different resource lifetimes.
        resource_uids = {
            pod["uid"] for pod in pods
        }

        resource_uids.add(deployment["uid"])

        try:

            response = self.core_api.list_namespaced_event(
                namespace=namespace,
                _request_timeout=self.REQUEST_TIMEOUT
            )

        except ApiException as exc:

            raise IntegrationError(
                f"Kubernetes event query failed: HTTP {exc.status}"
            ) from exc

        except HTTPError as exc:

            raise IntegrationError(
                "Kubernetes API connection failed"
            ) from exc

        events = []

        for event in response.items:

            resource = event.involved_object

            # Ignore events unrelated to the application.
            if resource.uid not in resource_uids:
                continue

            # Different event producers may populate
            # different timestamp fields.
            series = event.series

            timestamp = (
                (
                    series.last_observed_time
                    if series else None
                )
                or event.last_timestamp
                or event.event_time
                or event.metadata.creation_timestamp
            )

            events.append({
                "resource": resource.name,
                "resource_kind": resource.kind,
                "resource_uid": resource.uid,
                "type": event.type,
                "reason": event.reason,
                "message": event.message,

                # Repeated events may be aggregated.
                "count": (
                    series.count
                    if series and series.count is not None
                    else event.count
                ),

                "timestamp": self._timestamp(timestamp)
            })

        # Return the latest matching events first.
        events.sort(
            key=lambda event: event["timestamp"] or "",
            reverse=True
        )

        return events[:limit]

    def close(self) -> None:

        # Release SDK resources and network connections.
        self.api_client.close()

    def __enter__(self):

        # Enable context manager usage.
        return self

    def __exit__(
        self,
        exc_type,
        exc_value,
        traceback
    ):

        # Clean up even if evidence collection fails.
        self.close()
