"""Rotating, signed QR tokens.

A token binds one session occurrence to one physical center for one time
slot of ``rotation`` seconds. Tokens are HMAC-signed with the server secret,
so they cannot be forged, and expire after at most two slots (the current
one plus a single grace slot for scanning latency). A screenshot shared
later is therefore useless.
"""
import base64
import hashlib
import hmac
import io
import time

import qrcode
import qrcode.image.svg
from django.conf import settings


class InvalidToken(Exception):
    pass


def current_slot(rotation, now=None):
    now = time.time() if now is None else now
    return int(now // rotation)


def _signature(message):
    key = hashlib.sha256(("qr-token:" + settings.SECRET_KEY).encode()).digest()
    digest = hmac.new(key, message.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest[:16]).decode().rstrip("=")


def make_token(occurrence_id, center_id, rotation, now=None):
    slot = current_slot(rotation, now)
    message = f"{occurrence_id}.{center_id}.{slot}"
    return f"{message}.{_signature(message)}"


def verify_token(token, rotation, now=None, grace_slots=1):
    """Return (occurrence_id, center_id) for a valid, fresh token or raise InvalidToken."""
    try:
        occ_id, center_id, slot, signature = token.split(".")
        occ_id, center_id, slot = int(occ_id), int(center_id), int(slot)
    except (ValueError, AttributeError):
        raise InvalidToken("Malformed QR code.")
    if not hmac.compare_digest(signature, _signature(f"{occ_id}.{center_id}.{slot}")):
        raise InvalidToken("This QR code is not valid.")
    now_slot = current_slot(rotation, now)
    if slot > now_slot or now_slot - slot > grace_slots:
        raise InvalidToken("This QR code has expired. Scan the code currently on the classroom screen.")
    return occ_id, center_id


def qr_svg(data):
    """Render ``data`` as an inline SVG string (no image library needed)."""
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    buffer = io.BytesIO()
    img.save(buffer)
    return buffer.getvalue().decode()
