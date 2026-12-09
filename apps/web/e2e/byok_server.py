"""Run the real API against a disposable DB and a network-free Groq transport."""

import os

import httpx2
import uvicorn

from benchpress_api.cli import uvicorn_options
from benchpress_api.main import create_app


def _groq(request: httpx2.Request) -> httpx2.Response:
    assert str(request.url) == "https://api.groq.com/openai/v1/models"
    value = request.headers["Authorization"]
    if value.endswith("-rejected"):
        return httpx2.Response(401)
    if value.endswith("-timeout"):
        raise httpx2.ReadTimeout("Synthetic timeout", request=request)
    return httpx2.Response(200)


if __name__ == "__main__":
    options = uvicorn_options(
        host="127.0.0.1", port=int(os.environ.get("BENCHPRESS_WEB_API_PORT", "8000")), reload=False
    )
    options.update(app=create_app(provider_transport=httpx2.MockTransport(_groq)), factory=False)
    uvicorn.run(**options)
