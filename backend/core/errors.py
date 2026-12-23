from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.views import exception_handler


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "conflict"
    default_detail = "Resource state conflict."


def handler(exc, context):
    resp = exception_handler(exc, context)
    if resp is None:
        return None
    detail = resp.data
    code = getattr(exc, "default_code", "error")
    msg = detail.get("detail") if isinstance(detail, dict) and "detail" in detail else None
    resp.data = {"error": {"code": str(getattr(exc, "get_codes", lambda: code)() if not isinstance(detail, dict) else code),
                           "message": str(msg) if msg else "Request failed.",
                           "details": None if msg else detail}}
    return resp
