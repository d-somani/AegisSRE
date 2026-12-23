# Asynchronous investigations on kind-aegis

The synchronous investigation endpoint remains available. To request background collection, use the API on port 18000 with an existing order-service or payment-service incident in aegis-apps.

```powershell
kubectl --context kind-aegis -n aegis-system port-forward svc/aegis-backend 18000:8000
# In another terminal
$base = 'http://127.0.0.1:18000'
$incident = Invoke-RestMethod "$base/api/v1/incidents" | ForEach-Object { $_ } |
    Where-Object { $_.namespace -eq 'aegis-apps' -and $_.service -in @('payment-service','order-service') } | Select-Object -First 1
$job = Invoke-RestMethod -Method Post "$base/api/v1/incidents/$($incident.id)/investigation-jobs" -ContentType application/json -Body '{"window_minutes":15}'
$state = Invoke-RestMethod "$base/api/v1/investigation-jobs/$($job.id)"
# After status reaches succeeded, retrieve the result.
$result = Invoke-RestMethod "$base/api/v1/incidents/$($incident.id)/evidence/$($state.evidence_bundle_id)"
$result | Select-Object id,status
```

A 202 response includes a Location header. Job creation and the initial outbox event commit together before the API responds. Each submission requests a new investigation. The evaluation time stays fixed across attempts.

## Processes and recovery

Run the API, publisher and worker with the same image. The two background entry points are `python -m app.services.job_runner publisher` and `python -m app.services.job_runner worker`. Each uses POSTGRES_HOST, POSTGRES_PORT, POSTGRES_USER, POSTGRES_DB and POSTGRES_PASSWORD. Both also use RABBITMQ_HOST, RABBITMQ_PORT, RABBITMQ_USER, RABBITMQ_PASSWORD and RABBITMQ_VHOST (default /aegis). The worker and synchronous API use PROMETHEUS_URL, LOKI_URL, JAEGER_URL and KUBERNETES_IN_CLUSTER. Only the collectors mount the investigation ServiceAccount token. The background Deployments disable Kubernetes service-link injection so RABBITMQ_PORT remains a numeric port.

The publisher locks one due outbox row with SKIP LOCKED, commits a 90-second lease, and publishes outside the transaction. Lost confirms and unroutable messages retain their event IDs and retry with capped backoff (up to 60 seconds). A crash between confirmation and the database update can send the same event twice. Check unpublished rows, publish_attempts and last_error when jobs remain queued.

The worker uses manual ACK and prefetch one. Collection runs on a separate thread. The AMQP thread services heartbeats and renews the job lease every 20 seconds. The worker checks for expired claims every five seconds while awaiting deliveries. A recovered job keeps its original incident, window and evaluation time. Retries normally wait 5 then 15 seconds, with three total attempts by default. Active or terminal duplicates do no work. The job lock, claim token and expiry fence stale writers. The evidence insert and terminal update commit together before ACK.

Complete and partial bundles are saved. A successful query with no samples can legitimately return an empty list. If all sources fail, the job records a safe error and retries or fails at exhaustion. Such an attempt does not attach a success bundle. A permanent target error fails the job immediately.

## Release and verification

From the repository root with Docker running and the reviewed migration applied:

```powershell
docker build -t aegis-backend:0.6.0 ./backend
kind load docker-image aegis-backend:0.6.0 --name aegis
kubectl --context kind-aegis apply -f infrastructure/kubernetes/backend/workload.yml -f infrastructure/kubernetes/backend/async.yml
kubectl --context kind-aegis -n aegis-system get pods
kubectl --context kind-aegis -n aegis-system logs deploy/aegis-publisher --tail=20
kubectl --context kind-aegis -n aegis-system logs deploy/aegis-worker --tail=20
```

Run `python -m pytest -q` from backend in the project venv. The real database cases require an isolated database named day12_test_* with permission to create test schemas, and the usual POSTGRES_* environment. The broker case also requires DAY12_TEST_BROKER=1, RABBITMQ_* credentials, a reachable broker, and the aegis.events exchange. It uses a private, expiring queue. Each run creates separate test schemas. Production database cleanup is never part of the tests.

For rollback, first stop new publishers and consumers and restore the previous API image. Jobs and outbox rows remain in PostgreSQL for recovery when the release resumes.

```powershell
kubectl --context kind-aegis -n aegis-system scale deployment/aegis-publisher deployment/aegis-worker --replicas=0
kubectl --context kind-aegis -n aegis-system set image deployment/aegis-backend aegis-backend=aegis-backend:0.5.0
```
