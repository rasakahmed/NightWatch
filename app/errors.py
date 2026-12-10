"""API error type: an HTTP status plus a {"error": code} body."""
from __future__ import annotations


class ApiError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(f"{status} {code}")
        self.status = status
        self.code = code

    def body(self) -> dict:
        return {"error": self.code}


def bad(code: str) -> ApiError:
    return ApiError(400, code)


MALFORMED_JSON = "MALFORMED_JSON"
MISSING_FIELD = "MISSING_FIELD"
INVALID_FIELD = "INVALID_FIELD"
UNKNOWN_TYPE = "UNKNOWN_TYPE"
UNKNOWN_SESSION = "UNKNOWN_SESSION"
UNKNOWN_ACCOUNT = "UNKNOWN_ACCOUNT"
PAYLOAD_MISMATCH = "PAYLOAD_MISMATCH"
STALE_SEQ = "STALE_SEQ"
COMPILATION_FAILED = "COMPILATION_FAILED"
