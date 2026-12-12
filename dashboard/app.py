"""Streamlit dashboard for the Incident Response Agent."""

import httpx
import streamlit as st
from incident_data import (
    format_duration,
    load_incidents,
    record_decision,
    summarize,
    time_to_resolve,
    to_rows,
)

st.set_page_config(page_title="Incident Response Dashboard", layout="wide")
st.title("Incident Response Dashboard")

with st.sidebar:
    st.header("Controls")
    st.button("Refresh data")  # any click re-runs the script, which reloads the data
    st.caption("Live incidents from the Incident Response API.")

try:
    incidents = load_incidents()
except httpx.HTTPError as error:
    st.error(f"Could not load live incidents. Check the Incident Response API. {error}")
    st.stop()
if not incidents:
    st.info("No incidents recorded yet.")
    st.stop()

# ---------- 1. Summary numbers ----------
summary = summarize(incidents)
col1, col2, col3, col4, col5 = st.columns(5)
col1.metric("Total incidents", summary["total"])
col2.metric("Active", summary["active"])
col3.metric("Resolved", summary["resolved"])
col4.metric("Failed", summary["failed"])
col5.metric("Avg time to resolve", format_duration(summary["average_time_to_resolve"]))

# ---------- 2. Overview table ----------
st.subheader("All incidents")
st.dataframe(to_rows(incidents), hide_index=True)

# ---------- 3. Detail view ----------
st.subheader("Incident details")
labels = [
    f"{str(i.get('incident_id', ''))[:8]} · {i.get('severity', '?')} · {i.get('status', '?')}"
    for i in incidents
]
position = st.selectbox(
    "Select an incident", range(len(incidents)), format_func=lambda n: labels[n]
)
incident = incidents[position]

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

if status == "awaiting_approval":
    approve, reject = st.columns(2)
    approved = approve.button("Approve recovery")
    rejected = reject.button("Reject recovery")
    if approved or rejected:
        try:
            record_decision(incident["incident_id"], approved)
        except httpx.HTTPError as error:
            st.error(f"Could not submit the recovery decision. {error}")
        else:
            st.rerun()

left, right = st.columns(2)

with left:
    st.markdown("#### Detection")
    error_rate = incident.get("metrics", {}).get("error_rate")
    if error_rate is not None:
        st.metric("Error rate at detection", f"{error_rate:.0%}")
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

with right:
    st.markdown("#### Recovery")
    st.write(f"**Proposed action:** {incident.get('proposed_action', '—')}")
    approved = incident.get("approved")
    approval_text = {True: "Approved", False: "Rejected"}.get(approved)
    if approval_text is None:
        approval_text = "Pending" if status == "awaiting_approval" else "Not required"
    st.write(f"**Approval:** {approval_text}")
    st.write(f"**Result:** {incident.get('action_result', '—')}")

    st.markdown("#### Verification")
    verified = incident.get("verified")
    verified_text = {True: "Yes", False: "No"}.get(verified, "Not checked yet")
    st.write(f"**Verified:** {verified_text}")
    st.write(f"**Resolved at:** {incident.get('resolved_at', '—')}")
    st.write(f"**Time to resolve:** {format_duration(time_to_resolve(incident))}")

with st.expander("Raw logs"):
    for line in incident.get("logs", []):
        st.code(str(line), language=None)
