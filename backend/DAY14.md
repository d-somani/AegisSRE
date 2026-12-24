# Day 14 — Optional local AI-assisted diagnosis

The backend release is 0.8.0. Deterministic diagnoses, investigation jobs and broker behavior retain their existing interfaces. AI_ENABLED defaults to false and is explicitly false in the API manifest.

```mermaid
flowchart LR
    Saved[Saved deterministic diagnosis] --> Context[Safe typed context and short IDs]
    Context --> Local[Optional Ollama]
    Local --> Validation[Strict schema and evidence validation]
    Validation --> Accepted[Versioned accepted report]
    Validation --> Fallback[Original deterministic report with reason]
```

## Implementation

app/schemas/ai_diagnosis.py defines a strict ID-only model selection and the public response. app/services/ai_context.py checks saved evidence references against the Day 13 normalizer, creates short IDs, builds a small context and validates relevance. app/integrations/ollama.py verifies the configured runtime version and model digest before generation and limits requests to the trusted local endpoints. app/services/ai_diagnosis_service.py checks ownership, loads evidence, handles caching, invokes the adapter outside database transactions and stores accepted results atomically. app/models/ai_diagnosis.py and migration f0b71abaf246 add restrictive references and uniqueness. app/routers/ai_diagnoses.py provides explicit opt-in POST and GET routes.

POST /api/v1/incidents/{incident_id}/diagnoses/{diagnosis_id}/ai-analysis returns 201 for a new accepted result or 200 for reuse or deterministic fallback. GET /api/v1/incidents/{incident_id}/ai-diagnoses/{id} reads a persisted accepted result without inference. Invalid ownership returns 404, invalid UUIDs 422, and unavailable storage a sanitized 503.

For Order-to-Payment failures, the original report still decides that Payment is the probable failure location and retains its score of 70. The model may choose which existing evidence IDs and read-only checks to highlight. It cannot add a service, change a score or convert an ambiguous finding into certainty. All original candidates, contradictions and limitations remain in the response's source field. Suggested checks are rendered from server-owned descriptions.

## Runtime and resources

Ollama uses the MIT license, and Qwen2.5-1.5B-Instruct uses Apache-2.0. References verified during implementation:
- https://github.com/ollama/ollama/blob/main/LICENSE
- https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct
- https://ollama.com/library/qwen2.5:1.5b-instruct
- https://docs.ollama.com/api/generate
- https://docs.ollama.com/context-length

No Ollama executable or model was installed. The optional image tag ollama/ollama:0.13.5 was verified to exist in the registry. Its workload is version-pinned in infrastructure/kubernetes/ollama/optional.yml, outside default deployment startup. It has an internal ClusterIP, 3 GiB model PVC, non-root identity, no mounted ServiceAccount token, one loaded model and one parallel inference. Memory request/limit are 1536 MiB/2 GiB and CPU request/limit are 250m/2. No GPU is requested.

Actual Windows physical memory was 7,702,356 KiB total, with 894,296 KiB free initially and 765,048 KiB free at final measurement (about 747 MiB). Kind used about 2.85 GiB. Disk free was 143,127,883,776 bytes. The model listing describes about 986 MB of weights, before context and runtime buffers. Neither the combined cluster deployment nor a sequential smoke test fits the observed free-memory budget. No unrelated workloads were stopped.

Therefore the optional runtime was not applied or pulled. Installed runtime version, model quantization and model digest are unavailable, and actual model latency/peak memory are BLOCKED. No live model success is claimed. The exact model tag is qwen2.5:1.5b-instruct; the adapter requires an explicitly configured digest and runtime version before use.

When measured headroom permits, provision explicitly:
```powershell
# Check memory before applying the optional workload.
kubectl --context kind-aegis apply -f infrastructure/kubernetes/ollama/optional.yml
kubectl --context kind-aegis -n aegis-system rollout status deploy/ollama --timeout=300s
# Download is an administrative step, never part of an HTTP diagnosis request.
kubectl --context kind-aegis -n aegis-system exec deploy/ollama -- ollama pull qwen2.5:1.5b-instruct
kubectl --context kind-aegis -n aegis-system exec deploy/ollama -- ollama --version
kubectl --context kind-aegis -n aegis-system exec deploy/ollama -- ollama show qwen2.5:1.5b-instruct
# Forward only to loopback to inspect /api/tags and record its full model digest.
kubectl --context kind-aegis -n aegis-system port-forward --address 127.0.0.1 svc/ollama 11434:11434
```

Set AI_ENABLED=true, OLLAMA_RUNTIME_VERSION to the measured version and OLLAMA_MODEL_DIGEST to the full /api/tags digest. OLLAMA_URL accepts only http://127.0.0.1:11434 or http://ollama.aegis-system.svc.cluster.local:11434. URL and model overrides from clients are unsupported. Registry tag availability does not establish installed model identity. Inspect actual metadata after pulling. Do not enable AI until those checks and resource measurements pass.

No NetworkPolicy enforcement was assumed or tested. ClusterIP restricts exposure, but other cluster workloads may still reach it. The application only calls its configured local address.

## Boundaries and fallback

The context contains rule IDs, trusted demo service names, score points, window, typed observations and stable candidate/evidence/check IDs. Raw log bodies, exception strings, annotations, headers, URLs and arbitrary tags are excluded. Probable reports focus on the leading candidate; ambiguous reports retain their candidates. The complete source report is always returned.

The combined context, system prompt and output schema must fit a conservative 1600-byte input budget, leaving room inside 2048 context tokens for 384 output tokens and formatting. If it does not fit, inference is skipped. Trimming never silently removes a material contradiction. Duplicate or unknown IDs, unrelated evidence, unsupported checks, extra fields and omitted conflict references are rejected.

The adapter requests temperature 0, CPU inference, stream=false, keep_alive=0 and JSON-schema output. It caps request bytes at 8192 and response bytes at 65536. Redirects, proxy inheritance and automatic retries are disabled. A single process-local inference slot admits one request, using one executor thread. Other requests immediately receive busy fallback. Sync FastAPI routes run outside the event loop, so ordinary reads can proceed.

A 60-second overall deadline bounds caller waiting as well as socket operations. After a timeout the process fails closed until restart because remote cancellation is unconfirmed. The thread retains its slot until I/O actually ends, even when the caller disconnects. This is not distributed admission control for multiple API replicas.

Valid JSON is only the first check. Every selected ID must belong to an eligible saved candidate and its actual evidence. The model cannot execute checks. The source verdict remains authoritative. Unsupported output, unavailable runtime, wrong identity, busy state and timeout return a useful deterministic report with a safe reason. These transient fallbacks are not cached as AI successes.

## Persistence

The cache fingerprint hashes exact safe context, model identity, runtime/configuration, system prompt and selection schema with prompt/schema/validator versions. Source diagnosis ownership is verified before cache lookup. Accepted results store their model/digest, versions, fingerprint, source and validated selection. A unique constraint and ON CONFLICT keep concurrent inserts consistent. Database sessions are closed during inference. Original incident, evidence and diagnosis records remain immutable.

Migration f0b71abaf246 creates only ai_diagnoses. Upgrade, rollback to 4581c5a9d205 and re-upgrade were tested in the isolated day12_test_* database. The application database was upgraded once and passed alembic check.

## Repeatable verification and evaluation

From the repository root:
```powershell
# Existing isolated database, never aegis_sre for test fixtures.
./backend/verify_day14.ps1 -TestDatabase day12_test_day13_1798059354609
```
The script uses the explicit venv, checks context/migrations, runs all isolated PostgreSQL/RabbitMQ tests, verifies deployed source/version, POST repeat/readback or explicit fallback, ownership, source immutability and readiness. It cleans up only port-forwards and temporary files it creates and restores process environment settings.

Unit tests use injected adapters and mock HTTP transport. These prove contract and grounding behavior, not model accuracy. Cases cover invented/duplicate IDs, injection text, schema/envelope errors, timeout fail-closed, busy, ownership, cache, version changes, concurrent persistence and responsive ordinary reads.

Live evaluation status:
| Case | Actual model runs | Accepted | Fallback | Status |
| --- | --- | --- | --- | --- |
| Correlated checkout | 0 | 0 | disabled route verified | BLOCKED for inference |
| Unrelated traces | 0 | 0 | not run | BLOCKED |
| HTTP 4xx | 0 | 0 | not run | BLOCKED |
| No evidence | 0 | 0 | deterministic skip tested offline | BLOCKED for model |
| OOM | 0 | 0 | not run | BLOCKED |
| Slow operation | 0 | 0 | not run | BLOCKED |

There is no measured model schema-valid rate, grounded acceptance rate or accuracy estimate. The memory blocker must be resolved before recording genuine inference durations and peak memory. Mock accepted selections are explicitly not live AI results.

## Rollback and concepts

To disable reasoning, keep AI_ENABLED=false. Rolling the API, publisher and worker back to 0.7.1 preserves additive schema and saved history. Do not downgrade the application database.

Tokens are the small pieces of text processed by a model. Context is the text it can consider in one request. Quantization stores model numbers with fewer bits to reduce weight size; runtime memory is still additional. Inference means running the model to produce a selection. Grounded output means its choices refer to evidence we actually saved. Prompt injection is untrusted text trying to act as instructions. Removing free text and validating choices reduces exposure, but does not prove injection impossible. Fallback means returning the original deterministic diagnosis when optional AI cannot safely help.

Interview answers:
- Why validate after JSON parsing? Correct syntax can still cite nonexistent or unrelated evidence.
- Why include model digest in cache identity? A model tag can change while its name stays the same.
- Why infer outside a database transaction? Slow model work should not hold a database connection or row lock.

## Final observed verification

The repeatable verification script completed successfully with 140 passed tests, zero failures, zero skips and three known deprecation warnings in 38.63 seconds. This includes the prior PostgreSQL and RabbitMQ integration tests. The final deployed adapter hash matched the working copy. API and OpenAPI reported 0.8.0, readiness passed, ownership mismatches returned 404, and the original diagnosis remained unchanged.

The live opt-in route returned deterministic_fallback with reason disabled on both submissions. A controlled instance using an unreachable loopback endpoint returned deterministic_fallback with invalid_runtime_response; the application stayed disabled. The database contained zero accepted AI reports after those live checks. Accepted-report persistence, concurrency and cache are verified with injected adapters and an isolated database, not real model generation.

One intermediate full run failed because RabbitMQ restarted during the broker connection test (its last termination was Completed with exit code zero). After recovery and a fresh owned port-forward, the full 140-test verification passed. An earlier deployed-source mismatch was detected by the verification script, resolved by refreshing the image, and the final hash check passed.

After the final rollout, ordinary asynchronous job 66a9e735-c3ec-4103-ba8c-97ae313c8431 succeeded on attempt one and saved bundle 93f5855f-f0fe-4826-9072-2b0dcb9ad810 with 15 successful items and complete status.
