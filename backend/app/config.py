import os


class Config:
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", "/var/filedrop/uploads")
    DATABASE_PATH = os.environ.get("DATABASE_PATH", "/var/filedrop/db/filedrop.db")
    BASE_URL = os.environ.get("BASE_URL", "http://localhost").rstrip("/")
    MAX_CONTENT_LENGTH = None
