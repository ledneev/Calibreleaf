from starlette.requests import Request

from benchpress_api.errors import PayloadTooLarge


async def read_body(request: Request, limit: int) -> bytes:
    """Bound the actual bytes read, including for a missing or inaccurate length header."""
    declared = request.headers.get("content-length", "")
    if declared.isascii() and declared.isdecimal():
        size = declared.lstrip("0") or "0"
        if len(size) > len(str(limit)) or int(size) > limit:
            raise PayloadTooLarge
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise PayloadTooLarge
        body.extend(chunk)
    return bytes(body)
