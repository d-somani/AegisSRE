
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

Planned distributed tracing:
Microservices → OpenTelemetry → Jaeger

Planned autonomous incident management:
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

## In Progress

- Payment Service
- Asynchronous inter-service communication using HTTPX
- Distributed tracing using OpenTelemetry
- Jaeger trace visualization
- Metrics, logs and traces correlation

## Planned Features

- Kubernetes deployment and infrastructure monitoring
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
| Distributed Tracing | OpenTelemetry, Jaeger (in progress) |
| Infrastructure | Kubernetes (planned) |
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

Actively under development.

The observability foundation is being implemented and tested.
Autonomous investigation and remediation are planned features,
not production-ready capabilities.

## Disclaimer

AegisSRE is a local development and engineering demonstration
project. Fault simulation endpoints must not be exposed to
public or production environments.
