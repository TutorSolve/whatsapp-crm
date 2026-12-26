import logging
import os
import re
import urllib.parse
import requests
from flask import Blueprint, jsonify, Response, stream_with_context, request
from app.core.auth_middleware import require_role
from app.core.config import WHATSAPP_ACCESS_TOKEN

logger = logging.getLogger(__name__)

bp = Blueprint('media', __name__, url_prefix='/api/media')

# Meta media IDs are purely numeric (see Cloud API docs). Rejecting anything
# else here means we never forward attacker-controlled input into a URL we
# call with our own access token.
MEDIA_ID_PATTERN = re.compile(r"^\d+$")

def _format_content_disposition(filename: str | None, force_download: bool, fallback_id: str) -> str | None:
    if not filename and not force_download:
        return None
    raw_name = filename.strip() if filename else f"media_{fallback_id}"
    raw_name = os.path.basename(raw_name).replace("\r", "").replace("\n", "").replace('"', '').strip()
    if not raw_name:
        raw_name = f"media_{fallback_id}"
    safe_ascii = re.sub(r'[^\w\.\-\ ]', '_', raw_name).strip() or f"media_{fallback_id}"
    encoded = urllib.parse.quote(raw_name, safe='')
    disposition = "attachment" if force_download else "inline"
    return f'{disposition}; filename="{safe_ascii}"; filename*=UTF-8\'\'{encoded}'

@bp.route('/<media_id>', methods=['GET'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def proxy_media(media_id):
    if not MEDIA_ID_PATTERN.match(media_id):
        return jsonify({"status": "error", "message": "Invalid media id"}), 400

    if not WHATSAPP_ACCESS_TOKEN:
        return jsonify({"status": "error", "message": "Missing WhatsApp token"}), 500

    headers = {
        "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}"
    }

    # Step 1: Get the download URL from Meta
    meta_url = f"https://graph.facebook.com/v25.0/{media_id}"
    try:
        url_resp = requests.get(meta_url, headers=headers, timeout=10)
        url_resp.raise_for_status()
        url_data = url_resp.json()
        download_url = url_data.get("url")
        mime_type = url_data.get("mime_type", "application/octet-stream")

        if not download_url:
            return jsonify({"status": "error", "message": "Media URL not found in Meta response"}), 404

    except requests.exceptions.RequestException as e:
        status = getattr(e.response, "status_code", 500)
        body = getattr(e.response, "text", str(e))
        logger.warning("Failed to get media info from Meta (HTTP %s): %s", status, body)
        
        # Meta returns 400 with subcode 33 when media has expired (after 30 days)
        if status == 400 and ("error_subcode" in body and "33" in body or "does not exist" in body):
            expired_svg = """<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200" viewBox="0 0 300 200">
              <rect width="300" height="200" fill="#f87171"/>
              <text x="150" y="100" font-family="sans-serif" font-size="16" fill="#ffffff" text-anchor="middle" dominant-baseline="middle">Media Expired</text>
            </svg>"""
            return Response(expired_svg, mimetype='image/svg+xml')
            
        return jsonify({"status": "error", "message": "Failed to get media info from Meta"}), status

    # Step 2: Stream the binary data from Meta to the frontend
    try:
        req_filename = request.args.get('filename')
        force_download = request.args.get('download', '').lower() in ('1', 'true', 'yes')

        # stream=True ensures we don't load huge files into RAM
        media_resp = requests.get(download_url, headers=headers, stream=True, timeout=30)
        media_resp.raise_for_status()

        def generate():
            for chunk in media_resp.iter_content(chunk_size=8192):
                if chunk:
                    yield chunk

        resp = Response(stream_with_context(generate()), content_type=mime_type)
        cd = _format_content_disposition(req_filename, force_download, media_id)
        if cd:
            resp.headers["Content-Disposition"] = cd
        return resp

    except requests.exceptions.RequestException as e:
        status = getattr(e.response, "status_code", 500)
        body = getattr(e.response, "text", str(e))
        logger.warning("Failed to download media from Meta (HTTP %s): %s", status, body)
        return jsonify({"status": "error", "message": "Failed to download media from Meta"}), status


@bp.route('/hosted/<file_id>/<filename>', methods=['GET'])
def serve_hosted_file(file_id, filename):
    """Serve hosted archive/executable (.zip/.exe) files via opaque file_id for WhatsApp download links."""
    if not re.match(r"^[a-zA-Z0-9_-]{8,64}$", file_id):
        return jsonify({"status": "error", "message": "Invalid file id"}), 400

    from app.services.hosted_media_service import HostedFileExpiredError, HostedMediaService

    try:
        result = HostedMediaService.get_hosted_file(file_id)
    except HostedFileExpiredError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 410
    if not result:
        return jsonify({"status": "error", "message": "File not found"}), 404

    file_bytes, mime_type, stored_filename = result
    download_name = stored_filename or filename
    safe_type = mime_type if mime_type in ("application/zip", "application/octet-stream") else "application/octet-stream"
    resp = Response(file_bytes, content_type=safe_type)
    cd = _format_content_disposition(download_name, True, file_id)
    if cd:
        resp.headers["Content-Disposition"] = cd
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp
