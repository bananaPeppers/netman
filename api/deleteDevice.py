# =====================================================================================================================================================
# Written by: Samip Kafle
# Date: Sat Nov 07 2026
# Description: API to delete a device and every record that references it
# (network stats, blocked domains, safe mode, events, pairing codes)
# =====================================================================================================================================================

from flask import jsonify, request, session

from api import bp
from api.targetCheck import owned_target
from extensions import db
from models import BlockedDomain, Device, Event, NetworkStats, PairingCode, SafeMode


@bp.route("/manage/deleteDevice", methods=["POST"])
def delete_device():
    if "user_id" not in session:
        return jsonify(error="Not authenticated"), 401

    data = request.get_json(silent=True) or {}
    target = owned_target({"device_id": data.get("device_id")})
    if not target:
        return jsonify(error="Device not found"), 404
    device = db.session.get(Device, target[1])
    device_id = device.device_id

    # wipe every record that references this device before the device itself,
    # since the actual table constraints aren't guaranteed to cascade
    NetworkStats.query.filter_by(device_id=device_id).delete()
    BlockedDomain.query.filter_by(device_id=device_id).delete()
    SafeMode.query.filter_by(device_id=device_id).delete()
    Event.query.filter_by(device_id=device_id).delete()
    PairingCode.query.filter_by(device_id=device_id).delete()

    db.session.delete(device)
    db.session.commit()

    return jsonify(device_id=device_id), 200
