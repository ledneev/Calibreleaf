from typing import Any

from benchpress_api.main import create_app
from benchpress_api.settings import Settings


def test_operation_ids_are_handler_names() -> None:
    schema: dict[str, Any] = create_app(Settings(environment="dev")).openapi()

    assert schema["paths"]["/health"]["get"]["operationId"] == "health"


def test_operation_ids_are_unique() -> None:
    schema: dict[str, Any] = create_app(Settings(environment="dev")).openapi()
    ids = [op["operationId"] for path in schema["paths"].values() for op in path.values()]

    assert len(ids) == len(set(ids))
