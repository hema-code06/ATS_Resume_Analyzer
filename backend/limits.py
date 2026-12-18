"""Small, framework-free helpers for request size limits (easy to unit test)."""
import config


class UploadTooLarge(ValueError):
    pass


def file_size(fileobj) -> int:
    pos = fileobj.tell()
    fileobj.seek(0, 2)
    size = fileobj.tell()
    fileobj.seek(pos)
    return size


def check_file_size(fileobj, max_bytes: int = None) -> int:
    """Raise UploadTooLarge when the file is bigger than the limit (default 5 MB)."""
    max_bytes = config.max_upload_bytes() if max_bytes is None else max_bytes
    size = file_size(fileobj)
    if size > max_bytes:
        mb = max_bytes / (1024 * 1024)
        raise UploadTooLarge(
            f"File is too large ({size / (1024 * 1024):.1f} MB). The limit is {mb:g} MB."
        )
    return size


MULTIPART_OVERHEAD = 64 * 1024
JSON_BODY_LIMIT = 256 * 1024


def body_limit_for(content_type: str) -> int:
    """Largest request body (bytes) accepted for a content type."""
    if (content_type or "").lower().startswith("multipart/"):
        return config.max_upload_bytes() + MULTIPART_OVERHEAD
    return JSON_BODY_LIMIT


def too_large_message(content_type: str) -> str:
    if (content_type or "").lower().startswith("multipart/"):
        return f"File is too large. The limit is {config.max_upload_bytes() / (1024 * 1024):g} MB."
    return "Request is too large."
