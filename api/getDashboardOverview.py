# =====================================================================================================================================================
# Written by: Samip Kafle
# Date: Thu Nov 13 2026
# Description: API to get aggregated network stats across all of a user's devices, for the dashboard overview page
#              (traffic totals, per-device traffic split, per-device uptime, and an all-devices traffic series).
# =====================================================================================================================================================

from datetime import datetime, timedelta, timezone

from flask import jsonify, request, session
from sqlalchemy import func

from api import bp
from blueprints.common import ONLINE_WINDOW_SECONDS
from extensions import db
from models import Device, NetworkStats

# =====================================================================================================================================================
# global variables and stuffs
# =====================================================================================================================================================

# one shared time window drives every card on the page: the range selector
# picks it, same options the device activity page offers
ALLOWED_MINUTES = {10, 30, 60, 1440}
DEFAULT_MINUTES = 10

# the "Network Traffic (All Devices)" line chart is split into this many buckets
SERIES_BUCKETS = 12

# the monitor reports roughly every this many seconds; used to turn sample
# counts into an uptime percentage (samples present / samples expected)
SAMPLE_INTERVAL_SEC = 5


# current time in EST (same fixed UTC-5 offset the security stats endpoint uses)
def _est_now():
    return datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=5)


@bp.route("/dashboard/overview", methods=["GET"])

# =====================================================================================================================================================
# main function: aggregate every owned device's stats into the shape the overview page's charts expect
# =====================================================================================================================================================
def dashboard_overview():

    # ----------------------------------------------- step 1: auth + load the user's devices ------------------------------------------------
    if "user_id" not in session:
        return jsonify(error="Not authenticated"), 401

    # selected time window (query param, validated against the allowed set)
    try:
        minutes = int(request.args.get("minutes"))
    except (TypeError, ValueError):
        minutes = DEFAULT_MINUTES
    if minutes not in ALLOWED_MINUTES:
        minutes = DEFAULT_MINUTES

    devices = Device.query.filter_by(user_id=session["user_id"]).all()
    device_ids = [d.device_id for d in devices]

    # no devices yet -> empty payload the frontend renders as blank charts
    if not device_ids:
        return jsonify(
            minutes=minutes,
            totals={"sent": 0, "received": 0, "total": 0},
            devices=[],
            uptime=[],
            series=[],
        ), 200

    now = _est_now()
    totals_cutoff = now - timedelta(minutes=minutes)

    # ------------------------------- step 2: per-device byte totals + sample counts over the 24h window -------------------------------
    rows = (
        db.session.query(
            NetworkStats.device_id,
            func.coalesce(func.sum(NetworkStats.incoming_bytes), 0),
            func.coalesce(func.sum(NetworkStats.outgoing_bytes), 0),
            func.count(NetworkStats.id),
        )
        .filter(
            NetworkStats.device_id.in_(device_ids),
            NetworkStats.timestamp >= totals_cutoff,
        )
        .group_by(NetworkStats.device_id)
        .all()
    )
    by_id = {r[0]: r for r in rows}

    # online cutoff uses real (naive UTC) wall clock, same as the rest of the app
    online_cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        seconds=ONLINE_WINDOW_SECONDS
    )

    # expected number of samples if the device reported for the whole window
    expected_samples = (minutes * 60) / SAMPLE_INTERVAL_SEC

    sent_total = 0
    received_total = 0
    per_device = []
    uptime = []

    for d in devices:
        row = by_id.get(d.device_id)
        in_bytes = int(row[1]) if row else 0
        out_bytes = int(row[2]) if row else 0
        samples = int(row[3]) if row else 0

        sent_total += out_bytes
        received_total += in_bytes

        name = d.device_name or "unnamed"

        per_device.append({"name": name, "bytes": in_bytes + out_bytes})

        pct = min(100.0, samples / expected_samples * 100) if expected_samples else 0.0
        uptime.append({
            "name": name,
            "percent": round(pct, 1),
            "online": bool(d.last_online and d.last_online >= online_cutoff),
        })

    # ------------------------------------------- step 3: all-devices traffic series -------------------------------------------
    series = _traffic_series(device_ids, now, minutes)

    # ----------------------------------------------------- step 4: respond -----------------------------------------------------
    return jsonify(
        minutes=minutes,
        totals={
            "sent": sent_total,
            "received": received_total,
            "total": sent_total + received_total,
        },
        devices=per_device,
        uptime=uptime,
        series=series,
    ), 200


# =====================================================================================================================================================
# all-devices traffic series: sum inbound/outbound bytes of every owned device into 12 time buckets
# =====================================================================================================================================================
def _traffic_series(device_ids, now, minutes):
    cutoff = now - timedelta(minutes=minutes)
    slot = (minutes * 60) / SERIES_BUCKETS

    rows = (
        db.session.query(
            NetworkStats.timestamp,
            NetworkStats.incoming_bytes,
            NetworkStats.outgoing_bytes,
        )
        .filter(
            NetworkStats.device_id.in_(device_ids),
            NetworkStats.timestamp >= cutoff,
        )
        .all()
    )

    buckets = [{"inbound": 0, "outbound": 0} for _ in range(SERIES_BUCKETS)]
    for ts, in_b, out_b in rows:
        idx = int((ts - cutoff).total_seconds() / slot)
        idx = min(max(idx, 0), SERIES_BUCKETS - 1)
        buckets[idx]["inbound"] += int(in_b or 0)
        buckets[idx]["outbound"] += int(out_b or 0)

    series = []
    for i, b in enumerate(buckets):
        end = cutoff + timedelta(seconds=slot * (i + 1))
        series.append({
            "label": end.strftime("%H:%M"),
            "inbound": b["inbound"],
            "outbound": b["outbound"],
        })
    return series
