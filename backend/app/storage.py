import uuid
from pathlib import Path

from werkzeug.datastructures import FileStorage


def save_file(file_storage: FileStorage, upload_folder: str) -> tuple[str, int]:
    stored_filename = uuid.uuid4().hex
    dest = Path(upload_folder) / stored_filename
    file_storage.save(str(dest))
    file_size = dest.stat().st_size
    return stored_filename, file_size


def get_file_path(stored_filename: str, upload_folder: str) -> Path:
    return Path(upload_folder) / stored_filename
