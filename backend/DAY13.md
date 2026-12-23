# Day 13 — Explain saved evidence

Analysis reads an existing saved bundle. The engine uses deterministic rules and makes no network calls. It does not change incident, job or evidence rows.

```mermaid
flowchart LR
    API --> Service
    Service --> SavedBundle[Saved evidence bundle]
    SavedBundle --> Normalizer
    Normalizer --> Rules
    Rules --> Report[Versioned PostgreSQL report]
```

## Files and field mapping

app/schemas/diagnosis.py validates reports and evidence references. app/services/evidence_normalizer.py allowlists observations and discards raw log and exception text. app/services/diagnosis_engine.py ranks candidates without I/O. app/services/diagnosis_service.py checks ownership and atomically inserts or retrieves a report. app/models/diagnosis.py stores reports with restrictive foreign keys and uniqueness on bundle ID plus rules version. app/routers/diagnoses.py exposes POST and GET. The additive migration follows 807dfb7bcc6c.

| Saved field | Use |
| --- | --- |
| item.status, source, name, id | Coverage, source counting and references |
| distributed_traces[].trace_id and spans[].span_id, parent_span_id | Connect operations only inside a trace |
| spans[].service, kind, http_status, is_error | Identify failed caller-client-server ancestry |
| spans[].start_time_us | UTC microseconds, filtered to bundle window |
| spans[].duration_ms | Successful business request latency |
| Loki parsed.service, trace_id, span_id, request_id, status_code, duration_ms | Correlate an identified server request, including internal child spans; trace and service alone cannot change scores |
| Loki timestamp_ns | UTC nanoseconds and duplicate filtering |
| Prometheus value / values | Timestamp and numeric sample; reject NaN/infinity |
| p95_latency | Seconds converted to milliseconds |
| throughput | Requests per second; a positive sample is required for percentile inference |
| error_rate and error_rate_history | Percent values retained as observations; aggregate errors alone do not attribute a cause |
| availability | Scrape reachability; never evidence of successful payments |
| current_pods uid, namespace, labels.app, container_names, created_at, containers[].name and state/last_state | Require selector identity, matching spec/status container, and ordered timestamps for OOMKilled attribution |
| current_deployment, retained_events | Coverage/context only; no historical readiness inference from these shapes |
| service_dependencies | Context only; graph edges alone do not establish a failed call |

A downstream candidate requires a failed server request with an actual ancestor client call and failed downstream server child in the same trace. A service-local server failure permits application_error. Propagated caller errors and the service-local explanation of a downstream chain are collapsed. HTTP 4xx alone does not qualify. Explicit failed internal operations without identifiable server context currently require more evidence.

The slow threshold defaults to 1000 ms inclusive. Successful POST, PUT, PATCH and DELETE server spans can show one slow request. A p95 sample requires positive traffic at the same sample time. This demonstrates observed latency, while persistence over time remains uncertain.

An OOM finding requires an explicit OOMKilled termination within both the bundle window and the incident period. The same pod record must include UID, namespace, exact app selector label, creation time and a status container named in the pod spec. Creation, start, finish and collection timestamps must be ordered. Missing identity in older bundles causes abstention with a limitation. Workload-unavailable inference abstains because current deployment responses lack timed replica transitions. Old restarts, exit 137 and missing timestamps do not establish an incident cause.

## Scores and uncertainty

Minimum conditions give 50 points. Each extra source corroborating the same request adds 20, capped at 40. A matching Loki 500 makes a trace-based downstream explanation 70 (50 + 20). Repeated Loki queries add no points. A successful HTTP response recorded for the same trace and service is a material attribution conflict and subtracts 25. Missing data adds a limitation, with no score penalty.

High means at least 70, medium 50–69, low below 50. These are rule strengths. A score of 70 does not mean a 70 percent chance. Different services tied for the highest qualifying score produce ambiguous. If no candidate qualifies at 50, the result is insufficient_evidence.

The normalizer processes at most 50 items and shares a 2000-record visit budget across all nesting levels. Items, groups, series, pods, containers, states and malformed records all consume the same budget. Iteration stops before retrieving another record after exhaustion. Correlated logs stream through the budget without a flattened intermediate list. Truncation appears in report limitations. Reports show at most three candidates and 30 references per candidate. Raw messages, exception details, headers and user payloads are excluded. Unknown fields are ignored. Coverage gaps identify malformed, missing, failed and out-of-window observations.

Rules version 2 uses a trace-scoped span index to find the nearest actual caller server through parent ancestry. Missing parents, cycles, cross-service ancestry and conflicting duplicate span IDs cannot establish a call chain. Corroboration and contradiction scoring requires the same server request boundary (or an exact trace/service/request-ID match). Unrelated operations in one trace cannot affect the score. HTTP 4xx response codes take precedence over a generic is_error flag. Historical version 1 reports remain stored unchanged. Their repeated retrieval checks ownership and returns the stored report before loading evidence JSON or running the engine. Concurrent first submissions still use the unique constraint and ON CONFLICT.

Current limitations include conservative request grouping, partial Kubernetes history, fixed heuristic weights and absence of statistical calibration. Logs without adequate operation identity remain available as local observations but cannot corroborate a trace. Selector labels and spec/status identity are trusted collector data, not cryptographic authentication. The record budget bounds traversal after JSON decoding; it is not a total byte limit on loading the saved bundle. Input order can affect the selected prefix when a bundle exceeds the item/record limits, which the report flags as truncation.

## Repeatable local checks

```powershell
# Repository root and the existing Windows virtual environment.
Set-Location "$HOME/projects/aegis-sre"
$python = (Resolve-Path .venv/Scripts/python.exe).Path
Set-Location backend
# Offline examples include a synthetic failed checkout and an empty bundle.
& $python -m pytest tests/test_diagnosis.py -v
# PostgreSQL cases require a separate day12_test_* database.
# Configure POSTGRES_* privately and verify current_database() before setup.
# Day 12 broker tests also need DAY12_TEST_BROKER=1 and RABBITMQ_*.
& $python -m pytest -q -p no:cacheprovider

# Confirm the local context before querying or changing workloads.
kubectl config current-context
# Run in another terminal and keep open.
kubectl --context kind-aegis -n aegis-system port-forward svc/aegis-backend 18000:8000
```

```powershell
# Supply IDs of an existing saved incident and its bundle.
$base = 'http://127.0.0.1:18000'
$incidentId = '<incident UUID>'
$bundleId = '<bundle UUID>'
$url = "$base/api/v1/incidents/$incidentId/evidence/$bundleId/diagnoses"
$first = Invoke-WebRequest -Method Post -Uri $url
$report = $first.Content | ConvertFrom-Json
# Expected first status 201, then 200 and the same report ID.
$repeat = Invoke-WebRequest -Method Post -Uri $url
$read = Invoke-RestMethod "$base/api/v1/incidents/$incidentId/diagnoses/$($report.id)"
$report | Select-Object id,outcome,suspected_service,rules_version
$read.candidates | Select-Object rule,service,score
```

For a failure example, the offline fixture creates caller 502 -> client 500 -> dependency server 500, with matching dependency logs. It scores 70. For insufficient evidence, the offline fixture supplies an empty bundle or a healthy scrape only. Neither example requires fault injection into running applications.

The synchronous evidence and queued job routes continue to operate. Diagnoses are explicitly requested and never automatically triggered.

## Local release and rollback

Build aegis-backend:0.7.1, load into Kind aegis, verify the existing migration head, and apply both backend workload.yml and async.yml. The hardening changes require no new migration. Verify API, worker and publisher rollouts. Root and OpenAPI must report the same release. The publisher retains no Kubernetes evidence access.

Rollback of the hardening patch restores all three Deployment image references to aegis-backend:0.7.0. Keep both report versions, the additive diagnoses table and all existing volumes. Do not downgrade the live database. Only an isolated test database may exercise migration rollback.

## Observed verification on December 24, 2026

The full isolated-service suite passed 81 tests with three deprecation warnings and zero skips. After tightening OOM workload identity, all 17 engine checks passed again. Migration 4581c5a9d205 upgraded, downgraded to the Day 12 revision, and upgraded again in a separate test database. The local application database upgraded once and passed alembic check.

Saved failure bundle b8bf7101-0d3b-400d-9b3e-ab288dcb656e produced report 593d3aa2-e284-4bb6-aded-69185c4ebd5f for incident 80ee1082-cb44-45ed-b918-284f4bc1eb32. POST returned 201 then 200 with the same ID. The lead was downstream_service_failure at payment-service with 70 points (50 base, 20 corroboration, zero penalty). The evidence response remained identical, and PostgreSQL contained exactly one matching report row. GET returned the same report after an API restart.

All three 0.7.0 Deployments became ready with zero container restarts, and the investigation queue retained one consumer. Root and OpenAPI both reported 0.7.0. Changes were left local for review.

## Day 13 hardening verification

The 0.7.1 patch uses rules version 2. Before the fixes, the added regressions reproduced 14 failures covering caller selection, request correlation, HTTP 4xx flags, shared record limits and OOM attribution. Missing parents and cycles already abstained. A new database fixture import was corrected before the storage checks ran.

The final full suite passed 113 tests, zero failures and zero skips with three deprecation warnings, including isolated PostgreSQL and RabbitMQ cases. The shared-budget cases check Jaeger, correlated Loki groups, Prometheus samples and Kubernetes containers. The cache test disables analysis and evidence deserialization on repeated requests. Concurrency and ON CONFLICT tests remain in the suite.

All three existing Deployments rolled out as 0.7.1. Root and OpenAPI both reported that version; readiness and the existing job endpoint returned 200. Live collection returned the new selector label and spec-container identity fields. The hardening patch requires no schema changes; revision 4581c5a9d205 remains head and alembic check found no differences.

For saved failure bundle b8bf7101-0d3b-400d-9b3e-ab288dcb656e, POST returned 201 with report 622f0c80-ef26-4938-91e0-d00f3a2818f6, then 200 with the same ID. It still ranked payment-service downstream failure at 70. The original version 1 report 593d3aa2-e284-4bb6-aded-69185c4ebd5f retained its pre-rollout digest. PostgreSQL contained one report for each version. Both were retrieved in the deployed process with the analysis function patched to raise if invoked. Saved evidence remained byte-for-byte identical through the API.

To reproduce offline and isolated-service checks, run the existing commands above plus tests/test_diagnosis_hardening.py. Set POSTGRES_DB to an explicitly isolated day12_test_* database and DAY12_TEST_BROKER=1 with private RABBITMQ_* configuration to execute every integration case.
