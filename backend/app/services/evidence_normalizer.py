"""Bounded, allowlisted facts from saved evidence. Never expose raw messages."""
import math
import re
from datetime import datetime, timezone

MAX_RECORDS = 2000
MAX_ITEMS = 50
SAFE_NAME = re.compile(r"[A-Za-z0-9_.:/ -]{1,128}")
ITEMS = {
    "jaeger": {"distributed_traces", "service_dependencies"},
    "loki": {"recent_logs", "error_logs", "server_errors", "slow_requests", "trace_correlated_logs"},
    "prometheus": {"availability", "throughput", "error_rate", "p95_latency", "error_rate_history"},
    "kubernetes": {"current_pods", "current_deployment", "retained_events"},
}


def number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError, OverflowError):
        return None


def timestamp(value, scale=None):
    try:
        if scale:
            n = number(value)
            return datetime.fromtimestamp(n / scale, timezone.utc) if n is not None else None
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result.astimezone(timezone.utc) if result.utcoffset() is not None else None
    except (ValueError, TypeError, AttributeError, OverflowError, OSError):
        return None


def name(value):
    return value if isinstance(value, str) and SAFE_NAME.fullmatch(value) else None


class RecordBudget:
    """Charge every visited record, including malformed parents and children."""

    def __init__(self, limit, gaps):
        self.remaining = limit
        self.gaps = gaps

    def records(self, values):
        if not isinstance(values, list):
            self.gaps.add("Malformed record list excluded")
            return
        for index in range(len(values)):
            # Check before retrieving the next object, so nested lists cannot
            # multiply the work once the shared budget has been exhausted.
            if self.remaining == 0:
                self.gaps.add("Record limit reached; evidence truncated")
                return
            self.remaining -= 1
            yield index, values[index]


def normalize(bundle):
    facts = []
    gaps = set()
    seen = set()
    budget = RecordBudget(MAX_RECORDS, gaps)

    def add(kind, item, record, service, at, **values):
        if not service or at is None:
            gaps.add("Record has missing or invalid identity or timestamp")
            return
        if not bundle.window_start <= at <= bundle.window_end:
            gaps.add("Out-of-window observations excluded")
            return
        fact = dict(kind=kind, source=item.source.value, service=service, at=at, **values)
        key = repr(sorted(fact.items()))
        if key not in seen:
            seen.add(key)
            facts.append({**fact, "reference": {"item_id": item.id, "record": record}})

    def add_log(item, record, entry):
        if not isinstance(entry, dict) or not isinstance(entry.get("parsed"), dict):
            gaps.add("Malformed log excluded")
            return
        parsed = entry["parsed"]
        add("log", item, record, name(parsed.get("service")),
            timestamp(entry.get("timestamp_ns"), 1e9),
            trace=name(parsed.get("trace_id")), span=name(parsed.get("span_id")),
            request=name(parsed.get("request_id")),
            status=number(parsed.get("status_code")), duration=number(parsed.get("duration_ms")))

    if len(bundle.items) > MAX_ITEMS:
        gaps.add("Item limit reached; evidence truncated")
    # Sort only the bounded prefix. Truncated inputs make no order-invariance
    # promise, and the report explicitly records that coverage limitation.
    items = sorted(bundle.items[:MAX_ITEMS], key=lambda i: str(i.id))
    for _, item in budget.records(items):
        source = item.source.value
        if item.name not in ITEMS.get(source, set()):
            gaps.add("Unknown evidence item excluded")
            continue
        if item.status != "success":
            gaps.add(source + " collection failed")
            continue
        data = item.data
        if data is None or isinstance(data, (list, dict)) and len(data) == 0:
            gaps.add(source + " query returned no usable samples")
            continue
        if source == "jaeger" and item.name == "distributed_traces":
            for ti, trace in budget.records(data):
                if not isinstance(trace, dict) or not name(trace.get("trace_id")):
                    gaps.add("Malformed trace excluded")
                    continue
                for si, span in budget.records(trace.get("spans")):
                    if not isinstance(span, dict) or not name(span.get("span_id")):
                        gaps.add("Malformed span excluded")
                        continue
                    kind = span.get("kind")
                    add("span", item, f"traces/{ti}/spans/{si}", name(span.get("service")),
                        timestamp(span.get("start_time_us"), 1e6), trace=name(trace["trace_id"]),
                        span=name(span["span_id"]), parent=name(span.get("parent_span_id")),
                        span_kind=kind if isinstance(kind, str) and kind in {"client", "server", "internal"} else None,
                        operation=name(span.get("operation")), status=number(span.get("http_status")),
                        error=span.get("is_error") is True, duration=number(span.get("duration_ms")))
        elif source == "loki":
            if item.name == "trace_correlated_logs":
                for gi, group in budget.records(data):
                    if not isinstance(group, dict):
                        gaps.add("Malformed correlated group excluded")
                        continue
                    for li, entry in budget.records(group.get("logs")):
                        add_log(item, f"groups/{gi}/logs/{li}", entry)
            else:
                for li, entry in budget.records(data):
                    add_log(item, f"logs/{li}", entry)
        elif source == "prometheus":
            for si, series in budget.records(data):
                if not isinstance(series, dict):
                    gaps.add("Malformed metric excluded")
                    continue
                for vi, sample in budget.records(series.get("values", [series.get("value")])):
                    if not isinstance(sample, list) or len(sample) != 2 or number(sample[1]) is None:
                        gaps.add("Invalid numeric sample excluded")
                        continue
                    add("metric", item, f"series/{si}/samples/{vi}", bundle.service,
                        timestamp(sample[0], 1), metric=item.name, value=number(sample[1]))
        elif source == "kubernetes":
            gaps.add("Kubernetes snapshots describe collection time; historical readiness cannot be inferred")
            gaps.add("Timed replica or readiness transitions are absent; workload_unavailable cannot be inferred")
            if item.name != "current_pods":
                continue
            for pi, pod in budget.records(data):
                if not isinstance(pod, dict):
                    gaps.add("Malformed pod excluded")
                    continue
                labels = pod.get("labels")
                created = timestamp(pod.get("created_at"))
                if (pod.get("namespace") != bundle.namespace or not name(pod.get("uid"))
                        or not isinstance(labels, dict) or labels.get("app") != bundle.service
                        or created is None):
                    gaps.add("OOM attribution lacks verified pod identity or creation time")
                    continue
                # Spec container names come from the same pod UID as its status.
                # A name prefix alone cannot associate a pod with an application.
                container_names = set()
                for _, container_name in budget.records(pod.get("container_names")):
                    if name(container_name):
                        container_names.add(container_name)
                for ci, container in budget.records(pod.get("containers")):
                    if not isinstance(container, dict) or name(container.get("name")) not in container_names:
                        gaps.add("OOM attribution lacks matching container identity")
                        continue
                    for _, state in budget.records(["state", "last_state"]):
                        detail = container.get(state)
                        if not isinstance(detail, dict) or detail.get("type") != "terminated" or detail.get("reason") != "OOMKilled":
                            continue
                        start = timestamp(detail.get("started_at"))
                        end = timestamp(detail.get("finished_at"))
                        if start is None or end is None or not created <= start <= end <= item.collected_at:
                            gaps.add("OOM termination has missing or inconsistent timestamps")
                            continue
                        add("oom", item, f"pods/{pi}/containers/{ci}/{state}", bundle.service, end,
                            uid=pod["uid"], container=container["name"])
    return sorted(facts, key=lambda f: repr(sorted(f.items()))), sorted(gaps)
