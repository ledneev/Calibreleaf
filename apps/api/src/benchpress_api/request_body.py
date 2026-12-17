"""Bound actual request bytes, including JSON handled after a membership precheck."""

import json
from typing import Any, cast

import anyio
from fastapi.exceptions import RequestValidationError
from pydantic import TypeAdapter
from starlette.requests import ClientDisconnect, Request

from benchpress_api.errors import BodyTimeout, PayloadTooLarge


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


def body_schema[T](adapter: TypeAdapter[T]) -> dict[str, Any]:
    """Publish the same small, non-recursive models used by the manual JSON reader."""
    schema = adapter.json_schema()
    definitions: dict[str, Any] = schema.pop("$defs", {})

    def inline(value: Any) -> Any:
        if isinstance(value, dict):
            obj = cast(dict[str, Any], value)
            if "$ref" in obj:
                return inline(definitions[obj["$ref"].removeprefix("#/$defs/")])
            return {key: inline(item) for key, item in obj.items()}
        if isinstance(value, list):
            return [inline(item) for item in cast(list[Any], value)]
        return value

    return {
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": inline(schema)}},
        }
    }


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


async def read_json[T](request: Request, adapter: TypeAdapter[T], *, limit: int = 65_536) -> T:
    """Parse only after CSRF and role checks. Never echo untrusted input or object keys."""
    try:
        if (
            request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            != "application/json"
        ):
            raise ValueError
        with anyio.fail_after(60):
            raw = await read_body(request, limit)
        return adapter.validate_python(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique))
    except TimeoutError:
        raise BodyTimeout from None
    except (ClientDisconnect, ValueError, RecursionError):
        raise RequestValidationError(
            [{"loc": ["body"], "msg": "Invalid request body.", "type": "value_error"}]
        ) from None
