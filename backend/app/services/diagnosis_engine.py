"""Deterministic diagnosis rules. No database, network or clock calls."""
import math

from app.services.evidence_normalizer import normalize

SLOW_THRESHOLD_MS = 1000
RULES_VERSION = "2"


def failed(fact):
    status = fact.get("status")
    # HTTP response semantics take precedence over a generic instrumentation
    # error flag. A validation rejection does not demonstrate a server failure.
    if status is not None:
        return 500 <= status <= 599
    return fact.get("error") is True


class SpanIndex:
    """Resolve request boundaries using trace-scoped parent identifiers."""

    def __init__(self, spans, gaps):
        self.spans = {}
        self.ambiguous = set()
        self.servers = {}
        for span in spans:
            key = span["trace"], span["span"]
            previous = self.spans.get(key)
            if previous is not None:
                # Identical duplicates are removed during normalization. Conflicting
                # identities cannot safely supply a parent or correlation boundary.
                self.ambiguous.add(key)
                gaps.append("Conflicting duplicate span identities excluded from ancestry")
            self.spans[key] = span
        for key in self.ambiguous:
            self.spans.pop(key, None)

    def parent(self, span):
        return self.spans.get((span["trace"], span["parent"]))

    def server(self, span):
        """Find the nearest server boundary in this service, with cycle protection."""
        if span is None:
            return None
        path = []
        visited = set()
        service = span["service"]
        current = span
        result = None
        while current is not None and current["service"] == service:
            key = current["trace"], current["span"]
            if key in visited or key in self.ambiguous:
                break
            if key in self.servers:
                result = self.servers[key]
                break
            visited.add(key)
            path.append(key)
            if current["span_kind"] == "server":
                result = current
                break
            current = self.parent(current)
        for key in path:
            self.servers[key] = result
        return result

    def request_key(self, fact):
        if fact["kind"] == "span":
            server = self.server(fact)
        elif fact["kind"] == "log":
            span = self.spans.get((fact.get("trace"), fact.get("span")))
            server = self.server(span) if span and span["service"] == fact["service"] else None
        else:
            return None
        if server:
            return "span", server["trace"], server["service"], server["span"]
        # Request IDs are scoped by trace and service. Trace/service alone
        # cannot distinguish two operations in the same distributed transaction.
        if fact.get("trace") and fact.get("request"):
            return "request", fact["trace"], fact["service"], fact["request"]
        return None


def analyze(bundle, incident_start, threshold_ms=SLOW_THRESHOLD_MS):
    if not math.isfinite(threshold_ms) or threshold_ms <= 0:
        raise ValueError("Threshold must be positive and finite")
    facts, gaps = normalize(bundle)
    if not bundle.window_start <= incident_start <= bundle.window_end:
        gaps.append("Incident began outside the bundle window; conclusions cover this window only")
    gaps.append("Failure location does not establish an underlying code, database or infrastructure cause")
    spans = [fact for fact in facts if fact["kind"] == "span"]
    logs = [fact for fact in facts if fact["kind"] == "log"]
    index = SpanIndex(spans, gaps)
    logs_by_request = {}
    for log in logs:
        key = index.request_key(log)
        if key is None:
            gaps.append("Log lacks operation identity; excluded from cross-source scoring")
        else:
            logs_by_request.setdefault(key, []).append(log)
    findings = {}
    explained = set()

    def finding(rule, service, affected, support, explanation):
        sources = {fact["source"] for fact in support}
        correlated = {}
        for fact in support:
            if fact["service"] != service:
                continue
            key = index.request_key(fact)
            for log in logs_by_request.get(key, []):
                ref = log["reference"]
                correlated[str(ref["item_id"]), ref["record"]] = log
        extra = []
        conflicting = []
        for log in correlated.values():
            if rule == "latency_degradation":
                if log.get("duration") is not None and log["duration"] >= threshold_ms and not failed(log):
                    extra.append(log)
            elif failed(log):
                extra.append(log)
            elif log.get("status") is not None and 200 <= log["status"] < 300:
                conflicting.append(log)
        bonus = min(40, 20 * len({fact["source"] for fact in extra} - sources))
        contradictions = []
        if conflicting and rule in {"application_error", "downstream_service_failure"}:
            contradictions.append("The same identified server request also has a successful HTTP response")
        penalty = min(50, 25 * len(contradictions))
        score = 50 + bonus - penalty
        refs = {(str(f["reference"]["item_id"]), f["reference"]["record"]): f["reference"]
                for f in support + extra + conflicting}
        candidate = dict(
            rule=rule, service=service, affected_services=sorted(affected), explanation=explanation,
            score=score, strength="high" if score >= 70 else "medium" if score >= 50 else "low",
            base_points=50, corroboration_points=bonus, contradiction_points=penalty,
            references=[refs[key] for key in sorted(refs)][:30], contradictions=contradictions,
            next_checks=["Inspect the referenced request and service telemetry within the saved window"],
        )
        # Keep one deterministic best explanation per rule and service rather than
        # accumulating a candidate for every duplicated observation.
        key = rule, service
        previous = findings.get(key)
        if previous is None or candidate["score"] > previous["score"]:
            findings[key] = candidate

    for server in index.spans.values():
        if server["span_kind"] != "server" or not failed(server):
            continue
        client = index.parent(server)
        if (client is None or client["span_kind"] != "client" or not failed(client)
                or client["service"] == server["service"]):
            continue
        # Start from the real client parent. Unrelated same-service server
        # spans are never candidates for this caller, even when they failed.
        caller = index.server(index.parent(client))
        if caller is None or caller["service"] != client["service"] or not failed(caller):
            continue
        explained.add(index.request_key(caller))
        explained.add(index.request_key(server))
        finding("downstream_service_failure", server["service"], {caller["service"], server["service"]},
                [server, client, caller],
                "A failed caller request contains a failed client call linked to a downstream server failure")

    traffic_by_time = {}
    for fact in facts:
        if fact["kind"] == "metric" and fact["metric"] == "throughput" and fact["value"] > 0:
            traffic_by_time.setdefault(fact["at"], []).append(fact)
    for fact in facts:
        if fact["kind"] in {"span", "log"} and failed(fact):
            server_failure = fact["kind"] == "log" or fact["span_kind"] == "server"
            if server_failure and index.request_key(fact) not in explained:
                finding("application_error", fact["service"], {fact["service"]}, [fact],
                        "A server operation failed at this service")
        business_request = fact.get("operation") and fact["operation"].startswith(("POST ", "PUT ", "PATCH ", "DELETE "))
        if (fact["kind"] == "span" and fact["span_kind"] == "server" and business_request
                and fact.get("duration") is not None and fact["duration"] >= threshold_ms and not failed(fact)):
            finding("latency_degradation", fact["service"], {fact["service"]}, [fact],
                    "A measured server request reached the slow-request threshold; sustained degradation is unproven")
        if fact["kind"] == "oom":
            # A prior OOM inside a wide query window is not necessarily part of
            # this incident. Identity was verified against the same pod's spec.
            if fact["at"] < incident_start:
                gaps.append("OOM termination preceded incident start; attribution withheld")
            else:
                finding("container_oom", fact["service"], {fact["service"]}, [fact],
                        "A verified application container recorded OOMKilled during the incident window")
        if fact["kind"] == "metric" and fact["metric"] == "p95_latency" and fact["value"] * 1000 >= threshold_ms:
            traffic = traffic_by_time.get(fact["at"], [])
            if traffic:
                finding("latency_degradation", fact["service"], {fact["service"]}, [fact] + traffic,
                        "The measured request latency percentile reached the threshold with observed traffic")

    ranked = sorted(findings.values(), key=lambda f: (-f["score"], f["rule"], f["service"]))[:3]
    eligible = [finding for finding in ranked if finding["score"] >= 50]
    outcome = "insufficient_evidence"
    suspected = None
    if eligible:
        leaders = [finding for finding in eligible if finding["score"] == eligible[0]["score"]]
        outcome = "ambiguous" if len({finding["service"] for finding in leaders}) > 1 else "probable"
        suspected = eligible[0]["service"] if outcome == "probable" else None
    return dict(outcome=outcome, suspected_service=suspected, candidates=ranked,
                affected_services=sorted({service for finding in ranked for service in finding["affected_services"]}),
                limitations=sorted(set(gaps)))
