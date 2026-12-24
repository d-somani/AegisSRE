"""Bounded source identity and evidence validation for the pure planner."""
import hashlib
import json
import math
import re
from datetime import datetime, timezone
from enum import Enum
from uuid import UUID

from app.schemas.remediation import Reference, SourceCandidate
from app.services import remediation_catalog as catalog
from app.services.diagnosis_engine import SpanIndex, failed
from app.services.evidence_normalizer import normalize


class SourceError(Exception):
    """Stored contracts are corrupt or too large for safe planning."""


def canonical(value, max_bytes=catalog.MAX_SOURCE_BYTES):
    remaining = 20000

    def convert(obj, depth=0):
        nonlocal remaining
        remaining -= 1
        if depth > 16 or remaining < 0:
            raise SourceError()
        if isinstance(obj, Enum):
            return convert(obj.value, depth)
        if isinstance(obj, UUID):
            return str(obj)
        if isinstance(obj, datetime):
            if obj.utcoffset() is None:
                raise SourceError()
            return obj.astimezone(timezone.utc).isoformat()
        if obj is None or isinstance(obj, (bool, int)):
            return obj
        if isinstance(obj, float):
            if not math.isfinite(obj):
                raise SourceError()
            return obj
        if isinstance(obj, str):
            if len(obj) > 65536:
                raise SourceError()
            return obj
        if isinstance(obj, dict):
            if len(obj) > remaining or any(not isinstance(key, str) or len(key) > 256 for key in obj):
                raise SourceError()
            return {key: convert(child, depth + 1) for key, child in obj.items()}
        if isinstance(obj, (list, tuple)):
            if len(obj) > remaining:
                raise SourceError()
            return [convert(child, depth + 1) for child in obj]
        raise SourceError()

    encoded = json.dumps(convert(value), sort_keys=True, ensure_ascii=True, allow_nan=False,
                         separators=(",", ":")).encode()
    if len(encoded) > max_bytes:
        raise SourceError()
    return encoded


def digest(value, max_bytes=catalog.MAX_SOURCE_BYTES):
    return hashlib.sha256(canonical(value, max_bytes)).hexdigest()


def raw_record(item, path):
    """Only resolve exact server-generated normalizer paths, never evaluate text."""
    parts = path.split("/")
    data = item.data
    if parts[0] == "traces" and len(parts) == 4 and parts[2] == "spans":
        return data[int(parts[1])]["spans"][int(parts[3])]
    if parts[0] == "logs" and len(parts) == 2:
        return data[int(parts[1])]
    if parts[0] == "groups" and len(parts) == 4 and parts[2] == "logs":
        return data[int(parts[1])]["logs"][int(parts[3])]
    if parts[0] == "series":
        return data[int(parts[1])]
    return {}


def namespaced_fact(fact, item, namespace):
    try:
        record = raw_record(item, fact["reference"]["record"])
    except (KeyError, IndexError, TypeError, ValueError):
        return False
    if not isinstance(record, dict):
        return False
    for values in (record, record.get("labels"), record.get("metric"), record.get("parsed")):
        if isinstance(values, dict) and values.get("namespace", namespace) != namespace:
            return False
    # HTTP health noise is not evidence of business failure.
    parsed = record.get("parsed")
    if isinstance(parsed, dict) and parsed.get("path") in {"/health", "/ready", "/metrics"}:
        return False
    if fact.get("operation") in {"GET /health", "GET /ready", "GET /metrics"}:
        return False
    return True


def with_ancestry(selected, index):
    """Resolve real intermediate spans omitted from a report's compact citations.

    The original server endpoints must still be cited. Only the saved, same-
    service path between them is added, with explicit bridge provenance.
    """
    expanded = {(str(f["reference"]["item_id"]), f["reference"]["record"]): f for f in selected}
    for fact in selected:
        if fact["kind"] == "span" and fact["span_kind"] == "client":
            current = index.parent(fact)
        elif fact["kind"] == "log":
            current = index.spans.get((fact.get("trace"), fact.get("span")))
        else:
            continue
        visited = set()
        while current is not None and current["service"] == fact["service"] and current["span_kind"] != "server":
            key = current["trace"], current["span"]
            if key in visited:
                break
            visited.add(key)
            reference = current["reference"]
            expanded[str(reference["item_id"]), reference["record"]] = current
            current = index.parent(current)
    return list(expanded.values())


def supports(candidate, facts, incident_service, incident_start, slow_threshold_ms, linked_services=None):
    """Recheck the minimum condition using this candidate's own references."""
    service = candidate.service
    spans = [fact for fact in facts if fact["kind"] == "span"]
    index = SpanIndex(spans, [])
    if index.ambiguous:
        return False, None, set()
    local = [fact for fact in facts if fact["service"] == service]
    if candidate.rule == "downstream_service_failure":
        for server in spans:
            if server["service"] != service or server["span_kind"] != "server" or not failed(server):
                continue
            client = index.parent(server)
            if client is None or client["span_kind"] != "client" or not failed(client) or client["service"] == service:
                continue
            caller = index.server(index.parent(client))
            if (caller and caller["service"] == client["service"] and failed(caller)
                    and incident_service in {caller["service"], service}
                    and caller["at"] <= client["at"] <= server["at"]):
                requests = {index.request_key(caller), index.request_key(server)}
                relevant = all(fact["kind"] in {"span", "log"} and index.request_key(fact) in requests
                               for fact in facts)
                return relevant, None, {service, caller["service"]}
        return False, None, set()
    # Downstream attribution is restricted to the explicitly linked rule above.
    if service != incident_service and service not in (linked_services or set()):
        return False, None, set()
    if candidate.rule == "application_error":
        valid = all(fact["kind"] in {"span", "log"} for fact in local) and any(
            failed(fact) and (fact["kind"] == "log" or
                fact["kind"] == "span" and fact["span_kind"] == "server") for fact in local)
        return valid, None, {service}
    if candidate.rule == "latency_degradation":
        slow_request = any(fact["kind"] == "span" and fact["span_kind"] == "server"
            and (fact.get("operation") or "").startswith(("POST ", "PUT ", "PATCH ", "DELETE "))
            and fact.get("duration") is not None and fact["duration"] >= slow_threshold_ms and not failed(fact)
            and (fact.get("status") is None or 200 <= fact["status"] < 400) for fact in local)
        metric = any(fact["kind"] == "metric" and fact["metric"] == "p95_latency" and fact["value"] * 1000 >= slow_threshold_ms
            and any(t["kind"] == "metric" and t["metric"] == "throughput" and t["value"] > 0
                    and t["at"] == fact["at"] for t in local) for fact in local)
        relevant = all(fact["kind"] in {"span", "log"} or fact["kind"] == "metric"
                       and fact["metric"] in {"p95_latency", "throughput"} for fact in local)
        return (slow_request or metric) and relevant, None, {service}
    if candidate.rule == "container_oom":
        oom = next((fact for fact in local if fact["kind"] == "oom" and fact["at"] >= incident_start), None)
        return oom is not None and all(f["kind"] == "oom" for f in local), oom.get("container") if oom else None, {service}
    # Day 13 has no timed readiness minimum condition. Abstain for that rule.
    return False, None, set()


def prepare(incident, report, bundle, source_digest=None):
    if len(report.candidates) > 3:
        raise SourceError()
    version = re.fullmatch(r"[0-9]+:slow_ms=([0-9]+(?:\.[0-9]+)?)", report.rules_version)
    if version is None:
        raise SourceError()
    slow_threshold_ms = float(version.group(1))
    if not math.isfinite(slow_threshold_ms) or slow_threshold_ms <= 0:
        raise SourceError()
    if (report.incident_id != incident.id or bundle.incident_id != incident.id
            or report.evidence_bundle_id != bundle.id or report.window_start != bundle.window_start
            or report.window_end != bundle.window_end or report.collection_time != bundle.collection_completed_at):
        raise SourceError()
    source = report.model_dump()
    source.pop("created_at")
    canonical(source, 65536)
    # Bound even ignored nested telemetry before normalization or hashing.
    canonical(bundle.model_dump())
    facts, gaps = normalize(bundle)
    items = {str(item.id): item for item in bundle.items}
    if len(items) != len(bundle.items):
        raise SourceError()
    lookup = {(str(f["reference"]["item_id"]), f["reference"]["record"]): f for f in facts}
    ancestry_index = SpanIndex([f for f in facts if f["kind"] == "span"
        and f["service"] in catalog.TARGETS and namespaced_fact(f, items[str(f["reference"]["item_id"])], bundle.namespace)], [])
    reasons = {"historical_only", "fresh_checks_required"}
    unsafe = (bundle.namespace != "aegis-apps" or bundle.service not in catalog.TARGETS
              or incident.namespace != "aegis-apps" or incident.service not in catalog.TARGETS)
    if unsafe:
        reasons.add("unsupported_target")
    truncated = any("truncated" in gap or "limit reached" in gap for gap in gaps)
    if truncated:
        reasons.add("bounded_source")
    if not bundle.window_start <= incident.starts_at <= bundle.window_end:
        reasons.add("incident_outside_window")
    alert = incident.alert_status if incident.alert_status in {"firing", "resolved"} else "unknown"
    if alert != "firing":
        reasons.add("resolved_alert" if alert == "resolved" else "unknown_alert_state")

    summaries, validated = [], []
    count = 0
    linked_services = {incident.service}
    # An alert may originate at either endpoint of a failed call. Establish
    # its linked service scope before validating secondary historical findings.
    # Only exact, namespaced references from a validated chain grant this scope.
    for candidate in report.candidates:
        if candidate.rule != "downstream_service_failure" or candidate.service not in catalog.TARGETS:
            continue
        selected = []
        for reference in candidate.references[:catalog.MAX_REFERENCES]:
            fact = lookup.get((str(reference.item_id), reference.record))
            if fact is not None and fact["service"] in catalog.TARGETS and namespaced_fact(
                    fact, items[str(reference.item_id)], bundle.namespace):
                selected.append(fact)
        selected = with_ancestry(selected, ancestry_index)
        supported, _, affected = supports(candidate, selected, incident.service, incident.starts_at, slow_threshold_ms)
        if supported and not unsafe and not truncated:
            linked_services.update(affected)
    for index, candidate in enumerate(report.candidates):
        cid = f"c{index + 1}"
        rule = candidate.rule if candidate.rule in catalog.RUNBOOKS else "unsupported"
        service = candidate.service if candidate.service in catalog.TARGETS else None
        refs = {}
        visited = set()
        unresolved = 0
        selected = []
        valid = bool(candidate.references) and service is not None and rule != "unsupported"
        if not 0 <= candidate.score <= 100:
            raise SourceError()
        for reference in candidate.references:
            key = str(reference.item_id), reference.record
            if key in visited:
                continue
            visited.add(key)
            count += 1
            if count > catalog.MAX_REFERENCES:
                raise SourceError()
            fact = lookup.get(key)
            if (fact is None or not namespaced_fact(fact, items[key[0]], bundle.namespace)
                    or fact["service"] not in catalog.TARGETS):
                valid = False
                unresolved += 1
            elif candidate.rule != "downstream_service_failure" and fact["service"] != candidate.service:
                valid = False
                unresolved += 1
            else:
                selected.append(fact)
                refs[key] = Reference(candidate_id=cid, item_id=reference.item_id, record=reference.record)
        selected = with_ancestry(selected, ancestry_index)
        for fact in selected:
            reference = fact["reference"]
            key = str(reference["item_id"]), reference["record"]
            if key not in refs:
                count += 1
                if count > catalog.MAX_REFERENCES:
                    raise SourceError()
                refs[key] = Reference(candidate_id=cid, item_id=reference["item_id"],
                                      record=reference["record"], role="ancestry_bridge")
        supported, container, affected = supports(candidate, selected, incident.service, incident.starts_at,
                                                  slow_threshold_ms, linked_services)
        consistent_points = (candidate.base_points == 50 and candidate.corroboration_points in {0, 20, 40}
            and candidate.contradiction_points in {0, 25, 50}
            and candidate.score == candidate.base_points + candidate.corroboration_points - candidate.contradiction_points)
        valid = valid and supported and consistent_points and not unsafe and not truncated
        if not valid:
            reasons.add("unvalidated_evidence")
        if service is None:
            reasons.add("unsupported_target")
        summaries.append(SourceCandidate(candidate_id=cid, rule=rule, service=service,
            score=candidate.score, contradiction_count=len(candidate.contradictions),
            unresolved_reference_count=unresolved,
            references=sorted(refs.values(), key=lambda r: (str(r.item_id), r.record))))
        validated.append(dict(valid=valid, container=container, affected=affected))
    if not report.candidates:
        reasons.add("source_uncertain")
    if report.outcome != "probable":
        reasons.add("source_uncertain")
    if any(c.contradictions or c.contradiction_points for c in report.candidates):
        reasons.add("source_conflict")
    if len(report.candidates) > 1:
        reasons.add("multiple_hypotheses")
    catalog_data = catalog.snapshot()
    identity = dict(source=source_digest or digest(source, 65536), diagnosis_id=report.id,
        evidence_bundle_id=bundle.id, evidence=digest(dict(facts=facts, gaps=gaps)),
        incident_id=incident.id, incident_start=incident.starts_at, observed_alert_status=alert,
        namespace=incident.namespace, service=incident.service, planner=catalog.PLANNER_VERSION,
        catalog=digest(catalog_data))
    return dict(fingerprint=digest(identity), catalog_digest=identity["catalog"],
                reasons=reasons, summaries=summaries, validated=validated, alert=alert)
