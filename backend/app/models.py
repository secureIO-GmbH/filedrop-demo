from dataclasses import dataclass


@dataclass
class FileRecord:
    id: int
    token: str
    original_filename: str
    stored_filename: str
    content_type: str
    file_size: int
    uploaded_at: str

    @classmethod
    def from_row(cls, row) -> "FileRecord":
        return cls(
            id=row["id"],
            token=row["token"],
            original_filename=row["original_filename"],
            stored_filename=row["stored_filename"],
            content_type=row["content_type"],
            file_size=row["file_size"],
            uploaded_at=row["uploaded_at"],
        )
