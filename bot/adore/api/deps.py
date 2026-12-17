import hmac
import os

from fastapi import Request


class APIException(Exception):
    def __init__(self, payload: dict, status_code: int = 400):
        self.payload = payload
        self.status_code = status_code


def get_bot(request: Request):
    return request.app.state.bot


def verify_token(request: Request):
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise APIException({"error": "unauthorized"}, status_code=401)

    provided = auth[len("Bearer ") :].strip()
    token = os.getenv("INTERNAL_API_TOKEN") or ""

    if not hmac.compare_digest(provided, token):
        raise APIException({"error": "unauthorized"}, status_code=401)
