from pathlib import Path

from flask import Blueprint, abort, current_app, jsonify, request, send_file

from .database import get_db
from .models import FileRecord
from .storage import get_file_path, save_file
from .utils import generate_token

main = Blueprint("main", __name__)


@main.route("/upload", methods=["POST"])
def upload_file():
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]
    if not file.filename:
        return jsonify({"error": "No file selected"}), 400

    original_filename = file.filename
    content_type = file.content_type or "application/octet-stream"

    stored_filename, file_size = save_file(file, current_app.config["UPLOAD_FOLDER"])
    token = generate_token()

    db = get_db()
    db.execute(
        "INSERT INTO files (token, original_filename, stored_filename, content_type, file_size)"
        " VALUES (?, ?, ?, ?, ?)",
        (token, original_filename, stored_filename, content_type, file_size),
    )
    db.commit()

    download_url = f"{current_app.config['BASE_URL']}/download/{token}"
    return jsonify({"download_url": download_url}), 200


@main.route("/download/<token>")
def download_file(token):
    db = get_db()
    row = db.execute("SELECT * FROM files WHERE token = ?", (token,)).fetchone()
    if row is None:
        abort(404)

    record = FileRecord.from_row(row)
    file_path: Path = get_file_path(record.stored_filename, current_app.config["UPLOAD_FOLDER"])

    if not file_path.exists():
        abort(404)

    return send_file(
        str(file_path),
        mimetype=record.content_type or "application/octet-stream",
        as_attachment=True,
        download_name=record.original_filename,
    )
