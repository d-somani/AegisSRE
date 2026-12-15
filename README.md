
# AegisSRE

An open-source autonomous Site Reliability Engineering (SRE)
platform designed to detect, investigate and safely remediate
application and infrastructure incidents.

## Project Overview

AegisSRE aims to combine observability, distributed systems,
agentic AI and controlled remediation into a unified incident
management platform.

The project is designed to run locally without requiring
paid cloud services or proprietary AI APIs.

## Architecture

Client → FastAPI Microservices

Metrics:
Microservices → Prometheus → Alertmanager

Logs:
Microservices → Grafana Alloy → Loki

Visualization:
Prometheus and Loki → Grafana

Distributed tracing:
Microservices → OpenTelemetry → Jaeger

Upcoming autonomous incident management:
Alertmanager → Incident Backend → AI Investigation Agents
→ Policy Validation → Remediation → Recovery Verification

## Implemented Features

- FastAPI-based Order Service
- Structured JSON logging
- Request ID tracking
- HTTP request instrumentation
- Prometheus Counter, Gauge and Histogram metrics
- Controlled fault and latency simulation
- Docker containerization
- Docker Compose orchestration
- Prometheus monitoring and alerting configuration
- Grafana monitoring dashboards
- Alertmanager integration
- Centralized log collection using Grafana Alloy
- Loki-based log storage and querying
- Persistent Docker volumes

## Implemented application and tracing features

- Payment Service
- Asynchronous inter-service communication using HTTPX
- Distributed tracing using OpenTelemetry
- Jaeger trace visualization foundation
- Metrics, logs and traces correlation

## Upcoming features

- Kubernetes application deployment and infrastructure monitoring foundation
- Automated incident ingestion
- PostgreSQL and pgvector
- RabbitMQ-based asynchronous processing
- LangGraph multi-agent orchestration
- Local LLM integration using Ollama
- RAG-based operational knowledge retrieval
- Evidence-based root cause analysis
- Deterministic remediation policy engine
- Human-in-the-loop approval
- Automated recovery verification
- Incident postmortem generation
- React-based incident management dashboard

## Technology Stack

| Category | Technology |
|---|---|
| Backend | Python, FastAPI |
| Containerization | Docker, Docker Compose |
| Metrics | Prometheus, PromQL |
| Visualization | Grafana |
| Alerting | Alertmanager |
| Logging | Loki, LogQL |
| Telemetry Collection | Grafana Alloy |
| Distributed Tracing | OpenTelemetry, Jaeger |
| Infrastructure | Kubernetes, Kind |
| Agent Orchestration | LangGraph (planned) |
| Local LLM | Ollama (planned) |
| Database | PostgreSQL, pgvector (planned) |
| Message Broker | RabbitMQ (planned) |
| Frontend | React, TypeScript (planned) |

## Getting Started

### Prerequisites

- Git
- Docker Desktop or compatible Docker Engine
- Docker Compose

### Configuration

Copy `.env.example` to `.env` and configure
the local development credentials.

### Start the Application

```bash
docker compose up -d --build
```

### Verify Running Services

```bash
docker compose ps
```

## Service Endpoints

| Service | URL |
|---|---|
| Order Service | http://localhost:8001/docs |
| Prometheus | http://localhost:9090 |
| Grafana | http://localhost:3000 |
| Alertmanager | http://localhost:9093 |
| Loki | http://localhost:3100/ready |
| Grafana Alloy | http://localhost:12345 |

## Fault Simulation

The demonstration microservice supports controlled failures:

- POST /simulate/failure
- POST /simulate/latency
- POST /simulate/reset
- GET /simulate/status

These endpoints are intended strictly for local testing.

## Kubernetes infrastructure

The local Kind cluster uses context kind-aegis. Namespace aegis-apps contains one-replica Order and Payment Deployments with ClusterIP Services, ConfigMaps, probes, resource requests/limits, non-root containers, and disabled service-account token mounts. Namespace aegis-monitoring contains Prometheus, kube-state-metrics, and a Bound 2 GiB Prometheus PVC. kube-state-metrics is installed with Helm chart 9.2.0 and application version 2.21.0.

## Verified current state

- The Kind node, both application Pods, Prometheus, and kube-state-metrics are Ready with zero restarts.
- Prometheus reports three configured targets up=1: Order Service, Payment Service, and kube-state-metrics.
- kube-state-metrics exposes 921 scraped samples.
- Kubernetes metrics report one desired and one available replica for each application Deployment, and both application Pods report Ready.
- Order-to-Payment health succeeds through Kubernetes DNS.
- Order Service health succeeds through the existing localhost port-forward.

The end-to-end POST /checkout flow has not yet been verified after the latest deployment and rollback work. It must not be described as verified.

## Setup and verification

Copy .env.example to .env, set a local Grafana password, and keep .env out of Git. Start Compose with:

```powershell
docker compose up -d --build
docker compose ps
```

For Kubernetes, confirm the context, build/load the local images, apply the manifests, and install the pinned Helm chart:

```powershell
kubectl config current-context
kubectl --context kind-aegis get nodes
docker build -t aegis-order-service:0.1.0 ./demo-apps/order-service
docker build -t aegis-payment-service:0.1.0 ./demo-apps/payment-service
kind load docker-image aegis-order-service:0.1.0 --name aegis
kind load docker-image aegis-payment-service:0.1.0 --name aegis
kubectl --context kind-aegis apply -f ./infrastructure/kubernetes/namespace.yml
kubectl --context kind-aegis apply -f ./infrastructure/kubernetes/monitoring-namespace.yml
kubectl --context kind-aegis apply -f ./infrastructure/kubernetes/apps/order-service
kubectl --context kind-aegis apply -f ./infrastructure/kubernetes/apps/payment-service
kubectl --context kind-aegis apply -f ./infrastructure/kubernetes/monitoring/prometheus
helm upgrade --install kube-state-metrics prometheus-community/kube-state-metrics --kube-context kind-aegis --namespace aegis-monitoring --create-namespace --version 9.2.0 --values ./infrastructure/kubernetes/monitoring/kube-state-metrics/values.yml
```

Useful verification commands:

```powershell
kubectl --context kind-aegis get pods,deploy,svc -n aegis-apps
kubectl --context kind-aegis get pods,deploy,svc -n aegis-monitoring
kubectl --context kind-aegis get pvc -A
helm list -n aegis-monitoring --kube-context kind-aegis
kubectl --context kind-aegis port-forward svc/prometheus 19090:9090 -n aegis-monitoring
kubectl --context kind-aegis port-forward svc/order-service 18001:8001 -n aegis-apps
```

Useful PromQL includes `up`, `up{job="kube-state-metrics"}`, `scrape_samples_scraped{job="kube-state-metrics"}`, `kube_deployment_spec_replicas{namespace="aegis-apps"}`, `kube_deployment_status_replicas_available{namespace="aegis-apps"}`, and `kube_pod_status_ready{namespace="aegis-apps",condition="true"}`.

## Remaining roadmap

1. Verify POST /checkout and its resulting request metrics; distinguish business success from infrastructure readiness.
2. Migrate and verify Grafana, Alertmanager, Loki, Alloy, and Jaeger in Kubernetes, including alert firing and resolution.
3. Add Alertmanager incident intake, deduplication, persistence, audit events, and bounded read-only evidence clients.
4. Start diagnosis with deterministic rules and cited evidence, then evaluate optional local LLM/RAG assistance.
5. Add typed allowlisted remediation, dry-run and approval policies, least privilege, bounded recovery verification, and repeatable evaluation scenarios.

## Engineering Principles

- Observability before automation
- Evidence-based investigation
- Separation of concerns
- Least-privilege access
- Deterministic safety policies
- Human approval for high-risk operations
- Idempotent remediation
- Recovery verification
- Auditable incident workflows

## Project Status

The application foundation, Docker Compose observability foundation, and Kubernetes application plus Prometheus/kube-state-metrics foundation are implemented. The Kubernetes foundation is currently verified as described above. Autonomous investigation and remediation remain upcoming and are not production-ready.

## Disclaimer

AegisSRE is a local development and engineering demonstration
project. Fault simulation endpoints must not be exposed to
public or production environments.
