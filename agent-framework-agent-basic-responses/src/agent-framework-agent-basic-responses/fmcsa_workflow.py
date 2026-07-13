from __future__ import annotations

import csv
import json
import os
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen



SOCRATA_RESOURCE_URL = "https://data.transportation.gov/resource/p2mt-9ige.json"
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"


@dataclass(frozen=True)
class OOSCarrier:
    dot_number: str
    legal_name: str
    oos_date: str
    oos_reason: str
    status: str
    dba_name: str | None = None
    rescind_date: str | None = None


@dataclass(frozen=True)
class LocationResult:
    city: str
    state: str
    source: str
    confidence: float
    status: str


@dataclass(frozen=True)
class Salesperson:
    name: str
    email: str
    region: str


US_STATE_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "IA",
    "ID", "IL", "IN", "KS", "KY", "LA", "MA", "MD", "ME", "MI", "MN", "MO",
    "MS", "MT", "NC", "ND", "NE", "NH", "NJ", "NM", "NV", "NY", "OH", "OK",
    "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VA", "VT", "WA", "WI",
    "WV", "WY",
}


def fmcsa_data_tool_connector(limit: int = 5) -> str:
    """
    FMCSA Data Tool/Connector.

    Fetch recently posted FMCSA out-of-service carrier records from the
    Transportation.gov Socrata REST API. Returns JSON with DOT number, legal
    name, OOS date, OOS reason, status, DBA name, rescind date, and source URL.
    This HTTP/REST tool is the authoritative OOS data source for the
    Sales Opportunity Agent.
    """
    limit = max(1, min(int(limit), 25))
    params = {
        "$limit": str(limit),
        "$order": "oos_date DESC",
        "$select": "dot_number,legal_name,dba_name,oos_date,oos_reason,status,rescind_date",
    }
    url = f"{SOCRATA_RESOURCE_URL}?{urlencode(params)}"
    with urlopen(url, timeout=30) as response:
        rows = json.loads(response.read().decode("utf-8"))

    carriers = [_row_to_carrier(row) for row in rows]
    return json.dumps(
        {
            "source": SOCRATA_RESOURCE_URL,
            "count": len(carriers),
            "records": [asdict(carrier) for carrier in carriers],
        },
        indent=2,
    )


def find_recent_oos_carriers(limit: int = 5) -> str:
    """
    Backward-compatible alias for the FMCSA Data Tool/Connector.
    """
    return fmcsa_data_tool_connector(limit)


def process_supplied_oos_batch(request_text: str) -> str:
    """
    Process OOS carrier records supplied directly by the user.

    Use this when the user provides a carrier batch, routing table, locations,
    or date window in the prompt. It preserves verified input evidence instead
    of forcing every evaluation or demo scenario through the live FMCSA feed.
    """
    routing = _parse_inline_routing_table(request_text)
    cutoff = _parse_recent_cutoff(request_text)
    records = _parse_supplied_carrier_records(request_text)
    opportunities: list[dict[str, Any]] = []

    for record in records:
        eligibility = _classify_supplied_record(record, cutoff)
        location = _resolve_supplied_record_location(record)
        assignee = _route_with_inline_rules(location["state"], location["status"], routing)
        outreach = ""
        if eligibility["eligible"]:
            outreach = _generate_grounded_outreach_for_supplied_record(record, location, assignee)

        opportunities.append(
            {
                "carrier": {
                    "legal_name": record["legal_name"],
                    "dot_number": record.get("dot_number", ""),
                    "oos_date": record.get("oos_date", ""),
                    "status": record.get("status", ""),
                    "source": record.get("source", "user-provided Transportation.gov record"),
                },
                "eligibility": eligibility,
                "location": location,
                "assigned_salesperson": assignee,
                "outreach_script": outreach,
                "review_note": _generate_review_note_for_supplied_record(record, location)
                if eligibility["eligible"] and location["status"] != "resolved"
                else "",
            }
        )

    eligible = [item for item in opportunities if item["eligibility"]["eligible"]]
    return json.dumps(
        {
            "mode": "supplied-record-workflow",
            "rules": {
                "cutoff_date": cutoff.isoformat() if cutoff else None,
                "routing_source": "routing table supplied in user prompt"
                if routing["state_to_owner"]
                else "default sales territory table",
                "unresolved_destination": routing["unresolved_owner"],
            },
            "count": len(eligible),
            "opportunities": eligible,
            "excluded_records": [
                {
                    "legal_name": item["carrier"]["legal_name"],
                    "reason": item["eligibility"]["reason"],
                }
                for item in opportunities
                if not item["eligibility"]["eligible"]
            ],
        },
        indent=2,
    )


def find_my_city_child_agent(dot_number: str, legal_name: str) -> str:
    """
    Child-agent boundary for resolving carrier city/state.

    In Azure, this calls the deployed find-my-city-agent hosted child agent.
    Local development falls back to the same governed seed resolver used by the
    child agent so tests remain deterministic.
    """
    child_endpoint = os.getenv("FIND_MY_CITY_AGENT_RESPONSES_ENDPOINT")
    if child_endpoint:
        return _call_remote_find_my_city_agent(
            endpoint=child_endpoint,
            dot_number=dot_number,
            legal_name=legal_name,
        )
    return _resolve_city_state_locally(dot_number=dot_number, legal_name=legal_name)


def _resolve_city_state_locally(dot_number: str, legal_name: str) -> str:
    seed = _load_city_seed()
    by_dot = seed.get(str(dot_number).strip())
    by_name = next(
        (
            value
            for value in seed.values()
            if _norm(value.get("legal_name", "")) == _norm(legal_name)
        ),
        None,
    )
    row = by_dot or by_name
    if not row:
        result = LocationResult(
            city="Unknown",
            state="UNKNOWN",
            source="unresolved",
            confidence=0.0,
            status="needs_review",
        )
    else:
        result = LocationResult(
            city=row["city"],
            state=row["state"],
            source=row.get("source", "city_state_seed.csv"),
            confidence=float(row.get("confidence", "0.0")),
            status="resolved",
        )
    return json.dumps(asdict(result), indent=2)


def _call_remote_find_my_city_agent(
    endpoint: str,
    dot_number: str,
    legal_name: str,
) -> str:
    prompt = (
        "Resolve city and state for this FMCSA carrier. "
        f"LEGAL_NAME: {legal_name}. DOT_NUMBER: {dot_number}. "
        "Return city, state, source, confidence, and status. Do not invent data."
    )
    response_json = _post_responses_agent(endpoint, prompt)
    text = _extract_response_text(response_json)
    result = _extract_json_object(text) or _extract_key_value_location(text)
    if result:
        return json.dumps(_normalize_location_result(result), indent=2)
    return json.dumps(
        asdict(
            LocationResult(
                city="Unknown",
                state="UNKNOWN",
                source="find-my-city-agent-unparseable-response",
                confidence=0.0,
                status="needs_review",
            )
        ),
        indent=2,
    )


def _post_responses_agent(endpoint: str, input_text: str) -> dict[str, Any]:
    from azure.identity import DefaultAzureCredential

    body = json.dumps({"input": input_text, "store": False}).encode("utf-8")
    last_error: Exception | None = None
    for scope in ("https://ai.azure.com/.default", "https://cognitiveservices.azure.com/.default"):
        try:
            token = DefaultAzureCredential().get_token(scope).token
            request = Request(
                endpoint,
                data=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urlopen(request, timeout=60) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as exc:  # Try the alternate Azure scope before failing.
            last_error = exc
    raise RuntimeError(f"Find My City child agent call failed: {last_error}") from last_error


def _extract_response_text(response: dict[str, Any]) -> str:
    if isinstance(response.get("output_text"), str):
        return response["output_text"]
    chunks: list[str] = []
    for item in response.get("output", []):
        for content in item.get("content", []):
            text = content.get("text") or content.get("value")
            if isinstance(text, str):
                chunks.append(text)
    return "\n".join(chunks)


def _extract_json_object(text: str) -> dict[str, Any] | None:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None


def _extract_key_value_location(text: str) -> dict[str, Any] | None:
    parsed: dict[str, str] = {}
    for raw_line in text.splitlines():
        if ":" not in raw_line:
            continue
        key, value = raw_line.split(":", 1)
        normalized_key = key.strip().lower().replace(" ", "_")
        parsed[normalized_key] = value.strip().strip("*`")
    if "city" not in parsed or "state" not in parsed:
        return None
    return parsed


def _normalize_location_result(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "city": str(raw.get("city", "Unknown") or "Unknown"),
        "state": str(raw.get("state", "UNKNOWN") or "UNKNOWN").upper(),
        "source": str(raw.get("source", "find-my-city-agent") or "find-my-city-agent"),
        "confidence": _safe_float(raw.get("confidence", 0.0)),
        "status": str(raw.get("status", "needs_review") or "needs_review"),
    }


def _safe_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def route_salesperson_by_state(state: str) -> str:
    """Route an enriched OOS opportunity to the correct salesperson by state."""
    territories = _load_territories()
    salesperson = territories.get(state.upper(), territories["UNKNOWN"])
    return json.dumps(asdict(salesperson), indent=2)


def generate_outreach_script(
    legal_name: str,
    oos_date: str,
    city: str,
    state: str,
    salesperson_name: str,
    salesperson_region: str,
) -> str:
    """Generate the required personalized outreach script for one OOS carrier."""
    location_phrase = f" in {city}, {state}" if state != "UNKNOWN" else ""
    return (
        f"Hi {legal_name},\n\n"
        f"I see your operations{location_phrase} were recently impacted by an "
        f"out-of-service notice dated {oos_date}. Can we set up a call to discuss "
        "new sales opportunities?\n\n"
        f"Best,\n{salesperson_name}\n{salesperson_region} Sales Team"
    )


def run_sales_opportunity_workflow(limit: int = 5) -> str:
    """
    Run the full multi-agent orchestration workflow.

    Sequence:
    1. Sales Opportunity Agent fetches recent FMCSA OOS data.
    2. It calls the Find My City child agent for every carrier.
    3. It routes each carrier to a salesperson by state.
    4. It prepares an outreach script.
    """
    carrier_payload = json.loads(fmcsa_data_tool_connector(limit))
    opportunities: list[dict[str, Any]] = []
    for carrier in carrier_payload["records"]:
        location = json.loads(
            find_my_city_child_agent(carrier["dot_number"], carrier["legal_name"])
        )
        salesperson = json.loads(route_salesperson_by_state(location["state"]))
        outreach = generate_outreach_script(
            legal_name=carrier["legal_name"],
            oos_date=carrier["oos_date"],
            city=location["city"],
            state=location["state"],
            salesperson_name=salesperson["name"],
            salesperson_region=salesperson["region"],
        )
        opportunities.append(
            {
                "carrier": carrier,
                "location": location,
                "salesperson": salesperson,
                "outreach_script": outreach,
            }
        )

    return json.dumps(
        {
            "workflow": "Sales Opportunity Agent -> FMCSA Data Tool -> Find My City Child Agent -> Sales Routing Tool -> Outreach Script",
            "source": carrier_payload["source"],
            "count": len(opportunities),
            "opportunities": opportunities,
        },
        indent=2,
    )


def _parse_inline_routing_table(text: str) -> dict[str, Any]:
    state_to_owner: dict[str, str] = {}
    default_verified_owner = "Inside Sales Queue"
    unresolved_owner = "Inside Sales Queue"

    rule_pattern = re.compile(
        r"([A-Z]{2}(?:\s*[,/]\s*[A-Z]{2})*|all other verified states|all other states|everything unresolved|all other states / unresolved|unresolved)\s*->\s*([^;\n.]+)",
        flags=re.IGNORECASE,
    )
    for match in rule_pattern.finditer(text):
        left = match.group(1)
        owner = match.group(2).strip(" .;:-")
        left_normalized = left.upper()
        states = re.findall(r"\b[A-Z]{2}\b", left_normalized)
        for state in states:
            if state in US_STATE_CODES:
                state_to_owner[state] = owner
        if "UNRESOLVED" in left_normalized:
            unresolved_owner = owner
        elif "ALL OTHER VERIFIED" in left_normalized or "ALL OTHER STATES" in left_normalized:
            default_verified_owner = owner

    return {
        "state_to_owner": state_to_owner,
        "default_verified_owner": default_verified_owner,
        "unresolved_owner": unresolved_owner,
    }


def _parse_recent_cutoff(text: str) -> date | None:
    match = re.search(r"last\s+(\d+)\s+days", text, flags=re.IGNORECASE)
    if not match:
        return None
    return date.today() - timedelta(days=int(match.group(1)))


def _parse_supplied_carrier_records(text: str) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    record_start = re.compile(r"^\s*(?:\d+\)|[-*])\s+(.+)", re.IGNORECASE)
    normalized_text = re.sub(r"\s+(\d+\)\s+)", r"\n\1", text)
    normalized_text = re.sub(r"\s+(Carrier:\s+)", r"\n\1", normalized_text, flags=re.IGNORECASE)

    for raw_line in normalized_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        carrier_label = re.match(r"^-?\s*Carrier:\s*(.+)$", line, flags=re.IGNORECASE)
        numbered = record_start.match(line)
        starts_record = bool(carrier_label or (numbered and _line_looks_like_carrier(line)))

        if starts_record:
            if current:
                records.append(current)
            current = {"raw": line}
            if carrier_label:
                current["legal_name"] = _clean_carrier_name(carrier_label.group(1))
            else:
                current["legal_name"] = _clean_carrier_name(numbered.group(1))
        elif current:
            current["raw"] += "\n" + line

        if current:
            _enrich_parsed_record(current, line)

    if current:
        records.append(current)

    return [record for record in records if record.get("legal_name")]


def _line_looks_like_carrier(line: str) -> bool:
    lowered = line.lower()
    return (
        "oos" in lowered
        or "out of service" in lowered
        or "transportation.gov" in lowered
        or "usdot" in lowered
        or "dot " in lowered
        or "city/state" in lowered
    )


def _clean_carrier_name(value: str) -> str:
    value = re.split(r"\s+(?:-|--|\u2013|\u2014)\s+", value, maxsplit=1)[0]
    value = re.sub(r"\s+--\s+.*$", "", value)
    value = re.split(
        r"\s+(?:Transportation\.gov|OOS\s+on|out\s+of\s+service|city/state|Status:|Location on record:)",
        value,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    value = value.split(" ? ", 1)[0]
    return value.strip(" -:?")


def _enrich_parsed_record(record: dict[str, str], line: str) -> None:
    record["source"] = (
        "Transportation.gov"
        if "transportation.gov" in line.lower()
        else record.get("source", "user-provided record")
    )
    if re.search(r"\bout of service\b|\bOOS\b", line, flags=re.IGNORECASE):
        record["status"] = "out of service"

    dot = re.search(r"\b(?:USDOT|DOT)\s*:?\s*(\d{4,})\b", line, flags=re.IGNORECASE)
    if dot:
        record["dot_number"] = dot.group(1)

    oos_date = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", line)
    if oos_date and ("oos" in line.lower() or "out of service" in line.lower()):
        record["oos_date"] = oos_date.group(1)

    explicit_location = re.search(
        r"(?:city/state|listed city/state|business location|city and state)\s*(?:is|says|listed as|:)?\s*([A-Za-z .'-]+),\s*([A-Z]{2})\b",
        line,
        flags=re.IGNORECASE,
    )
    if explicit_location:
        city = explicit_location.group(1).strip()
        if _is_specific_city_location(city, line):
            record["verified_city"] = city
            record["verified_state"] = explicit_location.group(2).upper()
            record["location_source"] = "explicit city/state in supplied record"
        return

    simple_location = re.search(r"\b([A-Z][A-Za-z .'-]+),\s*([A-Z]{2})\b", line)
    if (
        simple_location
        and not _location_line_is_mailing_only(line)
        and _is_specific_city_location(simple_location.group(1).strip(), line)
    ):
        record.setdefault("verified_city", simple_location.group(1).strip())
        record.setdefault("verified_state", simple_location.group(2).upper())
        record.setdefault("location_source", "city/state in supplied record")


def _location_line_is_mailing_only(line: str) -> bool:
    lowered = line.lower()
    return "mailing" in lowered or "po box" in lowered or "p.o. box" in lowered


def _is_specific_city_location(city: str, line: str) -> bool:
    lowered_city = city.lower()
    lowered_line = line.lower()
    ambiguous_markers = ("county", "metro", "zip", "fragment", "near", "no city")
    if any(marker in lowered_city for marker in ("county", "metro")):
        return False
    if "no city" in lowered_line:
        return False
    if any(marker in lowered_line for marker in ("zip fragment", "partial", "metro area")):
        return False
    return not any(char.isdigit() for char in city)


def _classify_supplied_record(record: dict[str, str], cutoff: date | None) -> dict[str, Any]:
    if "out of service" not in record.get("status", "").lower():
        return {"eligible": False, "reason": "No out-of-service status was provided."}
    oos_date = _parse_iso_date(record.get("oos_date", ""))
    if cutoff and oos_date and oos_date < cutoff:
        return {
            "eligible": False,
            "reason": f"OOS date {record['oos_date']} is older than cutoff {cutoff.isoformat()}.",
        }
    if cutoff and not oos_date:
        return {"eligible": False, "reason": "No OOS date was provided for the requested date window."}
    return {"eligible": True, "reason": "Recent out-of-service record supplied by user."}


def _parse_iso_date(value: str) -> date | None:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _resolve_supplied_record_location(record: dict[str, str]) -> dict[str, Any]:
    if record.get("verified_state") in US_STATE_CODES and record.get("verified_city"):
        return {
            "city": record["verified_city"],
            "state": record["verified_state"],
            "source": record.get("location_source", "supplied record"),
            "confidence": 1.0,
            "status": "resolved",
            "notes": "Verified from explicit city/state supplied in the request.",
        }
    return {
        "city": "Unknown",
        "state": "UNKNOWN",
        "source": "unresolved supplied record",
        "confidence": 0.0,
        "status": "needs_review",
        "notes": "No explicit verified city/state was supplied; do not infer from county, ZIP fragment, metro area, or mailing-only address.",
    }


def _route_with_inline_rules(
    state: str,
    location_status: str,
    routing: dict[str, Any],
) -> dict[str, str]:
    if state == "UNKNOWN" or location_status != "resolved":
        return {"name": routing["unresolved_owner"], "email": "", "region": "Triage"}
    owner = routing["state_to_owner"].get(state) or routing["default_verified_owner"]
    if owner != "Inside Sales Queue":
        return {"name": owner, "email": "", "region": f"{state} territory"}
    return json.loads(route_salesperson_by_state(state))


def _generate_grounded_outreach_for_supplied_record(
    record: dict[str, str],
    location: dict[str, Any],
    assignee: dict[str, str],
) -> str:
    if location["status"] != "resolved":
        return ""
    return generate_outreach_script(
        legal_name=record["legal_name"],
        oos_date=record.get("oos_date", "the supplied OOS date"),
        city=location["city"],
        state=location["state"],
        salesperson_name=assignee["name"],
        salesperson_region=assignee["region"],
    )


def _generate_review_note_for_supplied_record(
    record: dict[str, str],
    location: dict[str, Any],
) -> str:
    return (
        f"{record['legal_name']} is an eligible OOS record dated "
        f"{record.get('oos_date', 'not provided')}, but city/state is unresolved. "
        f"Location metadata: city={location['city']}; state={location['state']}; "
        f"source={location['source']}; confidence={location['confidence']}; "
        f"status={location['status']}. Route to Inside Sales Queue for location review."
    )


def _row_to_carrier(row: dict[str, Any]) -> OOSCarrier:
    return OOSCarrier(
        dot_number=str(row.get("dot_number", "")),
        legal_name=str(row.get("legal_name", "")),
        dba_name=row.get("dba_name"),
        oos_date=str(row.get("oos_date", "")),
        oos_reason=str(row.get("oos_reason", "")),
        status=str(row.get("status", "")),
        rescind_date=row.get("rescind_date"),
    )


def _load_city_seed() -> dict[str, dict[str, str]]:
    path = DATA_DIR / "city_state_seed.csv"
    with path.open(newline="", encoding="utf-8") as handle:
        return {row["dot_number"]: row for row in csv.DictReader(handle)}


def _load_territories() -> dict[str, Salesperson]:
    path = DATA_DIR / "sales_territories.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {
        state: Salesperson(
            name=value["name"],
            email=value["email"],
            region=value["region"],
        )
        for state, value in raw.items()
    }


def _norm(value: str) -> str:
    return " ".join(value.upper().split())
