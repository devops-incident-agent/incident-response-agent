"""Streamlit dashboard for the Incident Response Agent."""

from datetime import UTC, datetime
from pathlib import Path

import httpx
import streamlit as st
from incident_data import (
    format_duration,
    load_incidents,
    load_service_health,
    load_services,
    record_decision,
    register_service,
    summarize,
    time_to_resolve,
    to_rows,
    update_recovery_policy,
)

st.set_page_config(page_title="Incident Response Dashboard", layout="wide")
st.html(Path(__file__).with_name("theme.css"))
with st.container(key="dashboard-heading"):
    st.title("Incident Response Dashboard")

with st.sidebar:
    st.header("Dashboard controls")
    st.button("Refresh data", type="primary", width="stretch")
    st.caption("Service health and incidents refresh every 15 seconds.")


def show_services():
    st.subheader("Monitored services")
    try:
        services = load_services()
    except httpx.HTTPError:
        st.error("Could not load services. Check the Incident API.")
        return
    if services:
        st.dataframe([
            {
                "Service": item["name"],
                "Environment": item["environment"],
                "Prometheus job": item["prometheus_job"],
                "HTTP 5xx threshold": f"{item['error_threshold']:.1%}",
                "Recovery": ", ".join(item["allowed_actions"]) or "Recommendations only",
            }
            for item in services
        ], hide_index=True, width="stretch")
    else:
        st.info("Add an Azure App Service after configuring its Prometheus scrape job.")

    with st.expander("Add service", expanded=not services):
        with st.form("register_service"):
            left, right = st.columns(2)
            with left:
                name = st.text_input("Service name")
                environment = st.selectbox("Environment", ["Staging", "Production", "Development"])
                job = st.text_input("Prometheus job", help="Use an existing job with one healthy target.")
                threshold = st.number_input("HTTP 5xx threshold (%)", min_value=0.1, max_value=99.9, value=5.0)
            with right:
                subscription = st.text_input("Azure subscription ID")
                group = st.text_input("Azure resource group")
                app_name = st.text_input("Azure App Service name")
                repository = st.text_input("GitHub repository (optional)", placeholder="owner/repo")
            actions = st.multiselect(
                "Recovery actions that an operator can approve", ["restart", "rollback"],
                help="Leave empty to collect evidence and make recommendations only.",
            )
            slot = st.text_input("Known-good Azure rollback slot (required for rollback)")
            submitted = st.form_submit_button("Validate and add service", type="primary")
        if submitted:
            try:
                with st.spinner("Checking Prometheus and Azure App Service…"):
                    register_service({
                        "name": name, "environment": environment, "prometheus_job": job,
                        "error_threshold": threshold / 100, "azure_subscription": subscription,
                        "azure_resource_group": group, "azure_app_name": app_name,
                        "github_repository": repository, "allowed_actions": actions,
                        "rollback_slot": slot,
                    })
            except httpx.HTTPStatusError as error:
                detail = error.response.json().get("detail")
                if isinstance(detail, list):
                    detail = "\n".join(f"{item['loc'][-1]} — {item['msg']}" for item in detail)
                st.error(detail or "Could not register the service.")
            except httpx.RequestError:
                st.error("Could not reach the Incident API. Refresh the service list before retrying.")
            else:
                st.session_state["service_added"] = name
                st.rerun()
    if added := st.session_state.pop("service_added", None):
        st.success(f"Added {added}. The monitor will pick it up on the next poll.")
    if services:
        by_id = {item["id"]: item for item in services}
        with st.expander("Edit recovery permissions"):
            selected = st.selectbox(
                "Service", list(by_id),
                format_func=lambda key: f"{by_id[key]['name']} · {by_id[key]['environment']}",
            )
            item = by_id[selected]
            with st.form(f"recovery-policy-{selected}"):
                actions = st.multiselect(
                    "Allowed recovery actions", ["restart", "rollback"], default=item["allowed_actions"],
                )
                slot = st.text_input("Known-good rollback slot", value=item["rollback_slot"])
                save = st.form_submit_button("Save recovery permissions")
            if save:
                try:
                    update_recovery_policy(selected, {"allowed_actions": actions, "rollback_slot": slot})
                except httpx.HTTPError:
                    st.error("Could not save recovery permissions. Rollback requires a non-production slot.")
                else:
                    st.session_state["policy_saved"] = True
                    st.rerun()
        if st.session_state.pop("policy_saved", False):
            st.success("Recovery permissions saved.")


def show_service_health(service: dict, incidents: list[dict]) -> None:
    st.subheader("Current service health")
    rate = None
    threshold = service["error_threshold"]
    try:
        health = load_service_health(service["id"])
    except httpx.HTTPError:
        status = "unavailable"
    else:
        status = health["status"]
        rate = health["error_rate"]
        threshold = health["threshold"]
        st.caption(f"Last checked at {datetime.now(UTC):%H:%M:%S} UTC")

    current, limit = st.columns(2)
    current.metric("Current HTTP 5xx rate", f"{rate:.2%}" if rate is not None else "Unavailable", border=True)
    limit.metric("Incident threshold", f"{threshold:.2%}", border=True)
    latest = incidents[0] if incidents else {}
    active = next((record for record in incidents if record.get("active")), None)

    if status == "healthy":
        st.success("The measured error rate is within the configured threshold.")
        if active:
            stages = (
                "Within threshold",
                "See the incident for collected logs",
                "See the incident for its diagnosis",
                "See the incident for its recovery status",
                "Awaiting the next verification check",
            )
        else:
            stages = (
                "Within threshold",
                "No active incident to investigate",
                "No diagnosis needed",
                "No recovery action needed",
                "Recovery verified" if latest.get("verified") else "Current rate is healthy",
            )
    elif status == "elevated":
        st.warning("The measured error rate is above the configured threshold.")
        stages = (
            "Above threshold",
            "See incident evidence" if active else "Waiting for detection",
            "See incident diagnosis" if active else "Waiting for an incident",
            "See incident recommendation" if active else "Waiting for diagnosis",
            "Recovery conditions have not been met",
        )
    else:
        reason = (
            "Prometheus has no request-rate sample yet."
            if status == "no_traffic" else "The registered Prometheus target or metrics are unavailable."
        )
        st.info(reason)
        stages = (
            "No current error rate",
            "See any incident logs below" if incidents else "No incident evidence",
            "See any recorded diagnosis below" if incidents else "No diagnosis",
            "See any recorded action below" if incidents else "No recovery to perform",
            "Waiting for a measured error rate",
        )

    columns = st.columns(5)
    names = ("Monitoring", "Log Analysis", "Root Cause", "Recovery", "Verification")
    for column, name, value in zip(columns, names, stages, strict=True):
        with column.container(border=True, key=f"agent-stage-{name.lower().replace(' ', '-')}"):
            st.markdown(f"**{name}**")
            st.write(value)


@st.fragment(run_every="15s")
def show_incidents():
    try:
        incidents = load_incidents()
    except httpx.HTTPError as error:
        st.error(f"Could not load live incidents. Check the Incident Response API. {error}")
        return
    names = {
        record.get("monitored_service_id", "legacy"): (
            f"{record['service_name']} · {record.get('environment', 'Unspecified')}"
            if record.get("service_name") else "Legacy monitor"
        )
        for record in incidents
    }
    registered = {}
    try:
        services = load_services()
    except httpx.HTTPError:
        st.warning("Could not load registered services. Showing filters from available incidents.")
    else:
        registered = {service["id"]: service for service in services}
        names.update({
            service["id"]: f"{service['name']} · {service['environment']}"
            for service in services
        })

    service_filter = st.selectbox(
        "Filter incidents by service", ["all", *names],
        key="incident-service-filter",
        format_func=lambda key: "All services" if key == "all" else names[key],
    )
    if service_filter != "all":
        incidents = [record for record in incidents if record.get("monitored_service_id", "legacy") == service_filter]
    if service_filter in registered:
        show_service_health(registered[service_filter], incidents)
    elif service_filter == "all" and registered:
        st.caption("Select a registered service to see its current health and agent status.")
    if not incidents:
        st.info(
            "No incidents recorded yet."
            if service_filter == "all"
            else f"No incidents recorded for {names[service_filter]}."
        )
        return

    # ---------- 1. Summary numbers ----------
    summary = summarize(incidents)
    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Total incidents", summary["total"], border=True)
    col2.metric("Active", summary["active"], border=True)
    col3.metric("Resolved", summary["resolved"], border=True)
    col4.metric("Failed", summary["failed"], border=True)
    col5.metric("Avg time to resolve", format_duration(summary["average_time_to_resolve"]), border=True)

    # ---------- 2. Overview table ----------
    st.subheader("All incidents")
    st.dataframe(to_rows(incidents), hide_index=True, width="stretch")

    # ---------- 3. Detail view ----------
    st.subheader("Incident details")
    by_id = {incident["incident_id"]: incident for incident in incidents}
    labels = {
        incident_id: f"{incident_id[:8]} · {record.get('severity', '?')} · {record.get('status', '?')}"
        for incident_id, record in by_id.items()
    }
    selected_id = st.selectbox("Select an incident", list(by_id), format_func=labels.__getitem__)
    incident = by_id[selected_id]

    status = incident.get("status")
    if status == "resolved" and incident.get("verified"):
        st.success("Resolved and verified: the error rate is back to normal.")
    elif status == "failed":
        st.error("Verification did not confirm recovery.")
    elif status == "awaiting_approval":
        st.warning("Waiting for a human to approve the recovery action.")
    else:
        st.info("This incident is open and being handled.")

    if incident.get("stage_note"):
        st.warning(incident["stage_note"])
    if run_id := incident.get("langsmith_run_id"):
        st.caption("LangSmith investigation run ID")
        st.code(run_id, language=None)

    left, right = st.columns(2)

    with left.container(border=True, key="incident-details"):
        st.markdown("#### Detection")
        error_rate = incident.get("metrics", {}).get("error_rate")
        if error_rate is not None:
            st.metric("Error rate at detection", f"{error_rate:.2%}")
        st.write(f"**Detected at:** {incident.get('detected_at', '—')}")
        st.write(f"**Summary:** {incident.get('error_summary', '—')}")

        st.markdown("#### Root cause")
        st.write(incident.get("root_cause", "Not diagnosed yet."))
        st.write(f"**Failure type:** {incident.get('failure_type', '—')}")
        confidence = incident.get("confidence")
        if confidence is not None:
            st.write(f"**Confidence:** {confidence:.0%}")
            st.progress(confidence)
        for item in incident.get("evidence", []):
            st.markdown(f"- {item}")

    with right.container(border=True, key="incident-recovery"):
        st.markdown("#### Recovery")
        st.write(f"**Proposed action:** {incident.get('proposed_action', '—')}")
        if incident.get("proposed_action") in {"restart", "rollback"} and incident.get("recovery_reason"):
            st.write(incident["recovery_reason"])
        if incident.get("service_id"):
            st.write(f"**Recovery target:** {incident['service_id']}")
        if incident.get("rollback_slot"):
            st.write(f"**Azure slot to swap into production:** {incident['rollback_slot']}")
        approved = incident.get("approved")
        approval_text = {True: "Approved", False: "Rejected"}.get(approved)
        if approval_text is None:
            approval_text = "Pending" if status == "awaiting_approval" else "Not required"
        st.write(f"**Approval:** {approval_text}")
        if incident.get("decision_at"):
            st.write(f"**Decision recorded:** {incident['decision_at']}")
        st.write(f"**Result:** {incident.get('action_result', '—')}")

        if status == "awaiting_approval":
            incident_id = incident["incident_id"]
            approve, reject = st.columns(2)
            approved = approve.button("Approve recovery", key=f"approve-{incident_id}", type="primary")
            rejected = reject.button("Reject recovery", key=f"reject-{incident_id}")
            if approved or rejected:
                try:
                    record_decision(incident_id, approved)
                except httpx.HTTPStatusError as error:
                    detail = error.response.json().get("detail") if error.response.headers.get(
                        "content-type", ""
                    ).startswith("application/json") else None
                    st.error(detail or "Could not submit the recovery decision.")
                except httpx.RequestError:
                    st.error("Could not confirm the decision. Refresh the incident before retrying.")
                else:
                    st.rerun()

        st.markdown("#### Verification")
        verified = incident.get("verified")
        verified_text = {True: "Yes", False: "No"}.get(verified, "Not checked yet")
        st.write(f"**Verified:** {verified_text}")
        if (verified_rate := incident.get("verification_error_rate")) is not None:
            st.write(f"**HTTP 5xx at verification:** {verified_rate:.2%}")
        if run_id := incident.get("langsmith_verification_run_id"):
            st.caption("LangSmith verification run ID")
            st.code(run_id, language=None)
        st.write(f"**Resolved at:** {incident.get('resolved_at', '—')}")
        st.write(f"**Time to resolve:** {format_duration(time_to_resolve(incident))}")

    with st.expander("Raw logs"):
        for line in incident.get("logs", []):
            st.code(str(line), language=None)


incidents_tab, services_tab = st.tabs(["Incidents", "Services"])
with incidents_tab:
    show_incidents()
with services_tab:
    show_services()
