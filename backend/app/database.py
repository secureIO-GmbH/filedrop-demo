import sqlite3

from flask import g


def get_db():
    from flask import current_app

    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE_PATH"])
        g.db.row_factory = sqlite3.Row
    return g.db


def close_db(e=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(app):
    with app.app_context():
        db = get_db()
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS files (
                id               INTEGER  PRIMARY KEY AUTOINCREMENT,
                token            TEXT     UNIQUE NOT NULL,
                original_filename TEXT    NOT NULL,
                stored_filename  TEXT     NOT NULL,
                content_type     TEXT,
                file_size        INTEGER,
                uploaded_at      DATETIME DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        db.commit()
