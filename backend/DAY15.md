# Day 15 — Deterministic remediation planning

A diagnosis explains what probably failed. A plan describes what an operator should inspect and what a possible future change would require. Day 15 executes no infrastructure action. The local release is 0.9.0. Ollama remains disabled and Day 14 model inference remains deferred.

```mermaid
flowchart LR
    Incident[Saved incident and alert state] --> Ownership[Validate ownership tuple]
    Diagnosis[Saved deterministic diagnosis] --> Ownership
    Evidence[Saved evidence bundle] --> Ownership
    Ownership --> Validation[Bounded reference and rule validation]
    Validation --> Planner[Pure planner and versioned catalog]
    Planner --> Plan[Immutable typed plan]
    Plan --> Database[PostgreSQL]
    Database --> API[POST and GET]
    Plan -. later .-> Approval[Independent safety review and human approval]
```

## Main files

| File | Responsibility |
| --- | --- |
| app/schemas/remediation.py | Strict typed requests, targets, steps, preconditions, verification, rollback and response |
| app/services/remediation_catalog.py | Immutable action/runbook definitions, target mapping, thresholds, versions and catalog invariants |
| app/services/remediation_inputs.py | Bounded canonical JSON, hashes, exact evidence reference resolution and rule minimum checks |
| app/services/remediation_planner.py | Pure deterministic computation, with no database, clock, network, subprocess or broker access |
| app/services/remediation_service.py | Ownership and metadata validation, short transaction, cache and atomic insertion/readback |
| app/models/remediation.py | Restrictive foreign keys, unique identity, status/JSON/digest checks and incident/time index |
| app/routers/remediation_plans.py | Explicit plan creation and immutable read routes |
| tests/test_remediation_planner.py | Synthetic evidence safety and catalog regressions |
| tests/test_remediation_storage.py | Isolated database concurrency, API, rollback, ownership, cache and no-side-effect checks |
| verify_day15.ps1 | Reproducible tests and read-only release checks with one intentional plan POST |

The service layer follows the existing diagnosis service pattern, so a separate repository wrapper would duplicate its SQL access without adding behavior. There is no new framework, service, execution worker, permission or model integration.

## Contracts and safety

POST /api/v1/incidents/{incident_id}/diagnoses/{diagnosis_id}/remediation-plans accepts no body or a strict empty object. Commands, execution flags, namespace overrides, parameters and AI-result fields receive 422. A new plan returns 201 and a Location header. Repeat requests return 200 and the identical stored plan. GET /api/v1/incidents/{incident_id}/remediation-plans/{plan_id} returns that saved plan without recomputation.

Missing or cross-incident ownership returns generic 404. Invalid UUIDs return 422. A corrupt, non-finite, excessively deep or oversized saved contract returns sanitized 409 without writing. Storage or catalog failures return sanitized 503. Invalid catalogs fail application startup, and are revalidated before plan creation. No update, approval, execution or delete routes exist.

The three plan states are proposed, review_only and insufficient_evidence. Proposed means an incomplete conditional mutation proposal exists. It conveys no authorization. Every step has executable=false, including proposed changes. All current preconditions and verification results remain unverified. Historical references are explicitly labeled historical. Approval state is not_requested.

The allowlist maps order-service and payment-service to Deployments of the same name in aegis-apps. Targets come from validated saved records. A different downstream target requires caller -> actual client ancestor -> downstream failed server in the same trace and matching candidate references. The planner never substitutes the original caller as the downstream workload. Unsafe namespaces/services cannot produce a target.

All descriptions and checks come from the static catalog. Raw logs, exceptions, tags, annotations, report prose and AI recommendations are never copied into plan instructions. Limitations and contradictions are preserved as safe codes and counts. Original reports and evidence remain readable.

## Runbooks

| Verified source | Plan |
| --- | --- |
| downstream_service_failure | Review linked spans, matching logs, downstream workload and recent changes; fresh business checks for caller and dependency |
| application_error | Review matching local errors, workload and recent changes |
| latency_degradation | Compare business latency and traffic, trace timing and resource pressure |
| container_oom | Inspect workload, leak versus sizing, policy/headroom and prior snapshot. Only an eligible firing/uncontested single hypothesis gets a conditional memory proposal |
| workload_unavailable | Current snapshots do not establish historical outage. Abstain and gather missing evidence |
| Unknown, invalid or insufficient | No trusted target or change. Read-only evidence gathering and operator review |

Reference existence alone is insufficient. The planner resolves exact item/record positions to bounded Day 13 normalized facts, then checks source kind, namespace where available, service, time and rule-specific conditions. Extra unrelated evidence cannot justify a chain. HTTP 4xx overrides is_error=True. Health/metrics/readiness noise is excluded where endpoint identity is available. Percentile latency requires positive traffic at the same timestamp. Validation respects the threshold recorded in source_rules_version.

OOM attribution inherits the normalizer's pod UID, namespace, exact app label, same-pod spec/status container match, creation/start/finish/collection order and incident timing. Missing identity or exit 137 alone is insufficient. Old/reused-pod records cannot establish the minimum condition. Historical readiness snapshots and deliberately zero desired replicas never create a scaling proposal.

Source reports can have unknown extra telemetry fields, but unsafe contracts fail closed. At most three candidates, 32 distinct references and 12 steps are supported. Serialized plans are capped at 64 KiB. Bounded canonicalization permits at most 20,000 nodes, depth 16 and 512 KiB source payloads (64 KiB diagnosis identity). Day 13 normalization retains its shared 2000-record and 50-item limits. Truncated sources cannot propose changes. Exact unresolved references are omitted from output with an unresolved count and unvalidated_evidence code, never copied as arbitrary strings.

## OOM conditional example

A supported probable OOM finding with score at least 50, a firing recorded alert, no material contradiction, one hypothesis and incident-time identity can produce status proposed. This threshold is a planning convention, not a probability. Every other OOM case remains review-only or insufficient.

The last step has kind conditional_mutation, risk high, requires_approval=true and executable=false. desired_memory_mib remains null and required_to_resolve=true. No memory increase, direction or original limit is guessed.

Ten fresh prerequisites require:
1. Confirm the incident remains active.
2. Revalidate Deployment UID/resourceVersion, selector, pod and container identity.
3. Confirm desired replicas are greater than zero.
4. Read actual current requests and limits.
5. Measure node allocatable memory and aggregate schedulable headroom.
6. Apply an independent resource policy.
7. Confirm rollout feasibility and business availability.
8. Capture the exact previous resource specification.
9. Resolve a bounded exact memory value later.
10. Obtain later approval binding target, parameters, versions, expiry and fresh observations.

Rollback is requires_snapshot. A future operator may restore captured prior settings only after verifying that external changes have not invalidated the snapshot and obtaining separate authorization. This cannot reverse lost requests or promise recovery.

## Verification is a proposal, not a result

The versioned demo policy proposes at least five minutes of observations, three consecutive observations and a ten-minute timeout. Where applicable, require at least 20 measured business requests, 5xx rate at most 1 percent, p95 below 1000 ms, ready replicas equal desired with desired greater than zero, and no new OOM after a future change. A fresh baseline and actual data are required. These are demo values, not universal SLOs.

Read-only means observing existing telemetry. Plans do not generate POST /payments or /checkout traffic. Missing data, no traffic and a successful scrape cannot establish recovery.

Rollback concerns returning to a prior captured configuration. Recovery means observing that business behavior and workload health meet verification criteria. Neither has happened merely because a plan was saved.

## Identity and transactions

The fingerprint hashes exact source diagnosis identity/content, linked bundle and bounded validated facts, alert state, incident identity/start, planner version, catalog version/digest and all relevant catalog policy. Canonical JSON sorts keys, normalizes aware times to UTC and rejects non-finite values. New plan UUID and creation time are added only after identity calculation. Source report creation time is excluded from the identity. AI availability and AI report IDs are never inputs.

A changed recorded alert state yields a new identity. The old plan remains an immutable historical record. Resolved or unrecognized alerts cannot produce a mutation proposal, even if internal incident status remains detected.

The service checks incident, diagnosis and bundle ownership plus persisted metadata/report agreement before cache lookup. Shared row locks keep this tuple stable through bounded pure computation and insertion. There are no external calls during this short transaction. A cache hit validates identity but never calls the planner. PostgreSQL uniqueness on diagnosis_id + fingerprint and INSERT ON CONFLICT select one winner across independent sessions. Failed writes roll back. Readback verifies metadata against the saved JSON and does not consult the current catalog, preserving old versions.

Migration 03c5c0f187ce follows f0b71abaf246 and creates only remediation_plans plus its incident/time index. It has restrictive parent foreign keys, JSON object/status checks, 64-character hexadecimal digests and unique plan identity. Upgrade, downgrade to f0b71abaf246, re-upgrade and schema parity were tested only on the isolated database. The application database is upgraded once and never downgraded.

## Repeatable checks

From the repository root:
```powershell
# Uses the Windows venv and explicitly isolated database.
./backend/verify_day15.ps1 -TestDatabase day12_test_day13_1798059354609
```

The verifier does not deploy, apply secrets, restart workers or induce faults. It checks context/schema, executes tests with isolated PostgreSQL and disposable RabbitMQ queues, rejects skipped prerequisites, compares every application Python source hash in all three containers, checks version/readiness, creates or reuses the known historical plan, verifies ownership/UUID rejection, exact database uniqueness and source immutability, and requires one idle investigation consumer.

It restores environment variables and cleans up only forwards and temporary files it created. The valid live POST intentionally leaves one persistent plan in aegis_sre. Missing prerequisites report BLOCKED with exit 2, failures exit 1 and complete success exits 0.

```powershell
# Keep this open in a separate terminal if needed.
kubectl --context kind-aegis -n aegis-system port-forward --address 127.0.0.1 svc/aegis-backend 18000:8000
```

```powershell
$base = 'http://127.0.0.1:18000'
$incident = '80ee1082-cb44-45ed-b918-284f4bc1eb32'
$diagnosis = '622f0c80-ef26-4938-91e0-d00f3a2818f6'
$url = "$base/api/v1/incidents/$incident/diagnoses/$diagnosis/remediation-plans"
$first = Invoke-WebRequest -UseBasicParsing -Method Post $url
$second = Invoke-WebRequest -UseBasicParsing -Method Post $url
$plan = $first.Content | ConvertFrom-Json
# Expect 201 or a previously cached 200, then 200 with the same ID.
$stored = Invoke-RestMethod "$base/api/v1/incidents/$incident/remediation-plans/$($plan.id)"
$stored | Select-Object id,status,target,requires_approval
$stored.steps | Select-Object action_code,kind,executable
```

The historical Payment example should be review_only. Its saved diagnosis names Payment as the failure location, while Order was the caller, and its incident alert was resolved. The plan contains read-only checks and no mutation or approval.

## Release and rollback

Only after tests and migration review, build aegis-backend:0.9.0, load into Kind aegis, apply the additive migration and apply existing backend/workload.yml and async.yml. The Recreate strategy may cause a brief local API outage. Verify queue idle/no running jobs first. Existing probes, resource limits and service accounts remain in place, and no RBAC is widened.

If release verification fails, restore all three image references to aegis-backend:0.8.0 while retaining the additive table and prior evidence. Do not downgrade the application database. Ollama remains disabled. This local production-inspired project is not certified production ready.

Ownership checks in this local API do not implement user authentication. Authorization for future infrastructure changes, independent safety policy and actual human approval are future work. No planner output authorizes an action.

## Verification evidence and issue history

The starting repository was clean at commit 0647cad and migration f0b71abaf246. The baseline verifier passed 140 tests with three known deprecation warnings and no skipped prerequisites. Initial resource measurement showed 7,702,356 KiB total visible memory, 774,368 KiB free (about 756 MiB), and Kind at 3.15 GiB.

An initial full test invocation had 196 passes and one broker connection failure because the previous verifier had correctly closed its owned AMQP forward. Restoring that forward resolved the environment issue. A generated PowerShell verifier string was corrected and checked with the PowerShell parser before execution. A saved-threshold regression was added so a 1500 ms span cannot justify a source latency rule requiring 2000 ms. No Day 13 diagnosis rules were modified.

The tests inspect actual bodies, state snapshots and database row counts. In addition to rule/identity/bounds cases, four concurrent sessions must return one plan ID, failed insertion must leave no plan and preserve all six prior tables, repeated POST/GET must avoid planner calls, and fail-on-call spies prohibit HTTP transport, Kubernetes, RabbitMQ, Ollama and subprocess calls from planning paths.

## Interview answers

1. A plan describes proposed checks and requirements. Remediation changes a running system and requires separate authorization and verification.
2. LLM-generated commands can choose arbitrary targets or unsafe parameters. Static typed catalog steps keep that boundary explicit.
3. HTTP 500 identifies an application failure, which may involve code, configuration or a dependency. Restarting without evidence can lose work and hide the cause.
4. A linked trace identifies the actual downstream service. The caller may only be propagating its dependency's error.
5. A runbook organizes steps for a known situation. The action catalog defines the allowed typed steps those runbooks can use.
6. Historical evidence cannot verify today's workload identity, resources, traffic or alert state.
7. Idempotency returns the same plan for the same immutable input. A unique database constraint prevents concurrent duplicate rows.
8. Versions preserve what was recommended under earlier rules and evidence.
9. OOM can result from a leak or capacity problem. Blindly raising limits can exhaust this laptop or postpone failure.
10. A verification window collects repeated observations. With no traffic, business recovery is unknown.
11. Rollback requires a captured prior state that is still applicable and later authorization. Lost requests or data may not be reversible.
12. Independent policy and human approval prevent the planner's assumptions from becoming permission to change infrastructure.

## Final release evidence

The final verifier passed 202 tests, zero failures, zero skips and three known Starlette/Pika deprecation warnings in 61.23 seconds. There are 49 planner tests, 13 storage/API tests and the 140 existing tests. The verifier exited successfully.

All three Deployments use aegis-backend:0.9.0 and have one ready replica. The final image loaded into Kind had identity sha256:8d7ccb331935f43eb638e22887ce7bd2c991eab74d5fe379fb57fd812cefc4c6. All 61 application Python files matched the working copy in the API, publisher and worker.

Selected SHA-256 source hashes, matched in all three containers:

| File | SHA-256 |
| --- | --- |
| remediation_planner.py | adaa9454563d0db85ddc9f1d04ffeba7ff6fc098611347c11e61e2f4c6fba898 |
| remediation_inputs.py | 8b7508b9277d8e22abe43286f244794582775ba2a9ac58e99fe8e4c54633a329 |
| remediation_catalog.py | 4659a35dc068771686e39818b38cbf9a2e9d2e83eae73c47c582550adf0e1599 |

The valid live POST returned 201, then 200 on repeat. GET returned the same plan d75030ba-6f50-4241-9971-629e516e94f4. Its planner version is 2, catalog version 1, observed alert status resolved, plan status review_only and risk none. The target is payment-service / Deployment payment-service in aegis-apps. The four steps are inspect_trace, inspect_error_logs, inspect_workload and review_changes. Every step has executable=false and requires_approval=false. There are eight unverified observational criteria covering the caller and dependency. No mutation proposal or approval exists.

Its fingerprint is f977a8e8eafa4aa92e92f430122ddc39bfb2410d946ce8fe970530794353c5ea. PostgreSQL contained exactly one row for that identity. Repeating planning left job/outbox counts at (3,3), and isolated tests confirmed exact immutability across all six prior tables. The source diagnosis was unchanged. RabbitMQ showed zero ready, zero unacknowledged and one investigation consumer. Readiness passed and root/OpenAPI both reported 0.9.0.

The first live check exposed two real-source details absent from the original synthetic fixture. The alert named Payment, while Order was its caller. Also, compact Day 13 citations omitted internal spans between the caller and client. The planner now accepts either validated chain endpoint as the incident service, validates related secondary findings within that chain, and resolves actual same-bundle intermediate spans. It adds exact references marked ancestry_bridge, without inventing links or changing the diagnosis. Regression tests cover both cases.

The earlier abstaining plan 859ab6f6-f9bc-445e-9780-b06e67e7d3bb remains stored under planner version 1. Its GET response was compared with its original stored JSON and remained identical after the compatibility changes. The corrected planner version 2 creates a distinct identity, preserving the audit history. Historical responses omit unset additive reference fields so old plan JSON does not silently gain fields.

One Docker image refresh encountered a registry token timeout and succeeded on retry. The verifier's generated PowerShell string was repaired before use, parsed, and then executed successfully. A separate script invocation in a restricted PowerShell environment was blocked by its execution policy. The verifier respects that policy and does not change it.

Final Git review ran git status --short, git diff --check and git add --dry-run . (preview only). Whitespace passed, the staging index remained empty, and filename/content review found no credentials, environment files, private keys or database backups among the candidates. Git printed existing LF-to-CRLF conversion notices. All changes remain local.

The observed status and staging preview cover these 16 files:

```text
 M backend/alembic/env.py
 M backend/app/main.py
 M infrastructure/kubernetes/backend/async.yml
 M infrastructure/kubernetes/backend/workload.yml
?? backend/DAY15.md
?? backend/alembic/versions/03c5c0f187ce_add_immutable_remediation_plans.py
?? backend/app/models/remediation.py
?? backend/app/routers/remediation_plans.py
?? backend/app/schemas/remediation.py
?? backend/app/services/remediation_catalog.py
?? backend/app/services/remediation_inputs.py
?? backend/app/services/remediation_planner.py
?? backend/app/services/remediation_service.py
?? backend/tests/test_remediation_planner.py
?? backend/tests/test_remediation_storage.py
?? backend/verify_day15.ps1
```

The proposed release commit message is:
```text
feat: implement deterministic versioned remediation planning with safe runbooks and verification criteria
```
No commit, push or tag was performed.
