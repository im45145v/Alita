import json
import logging

from alita.logging_config import JsonFormatter


def test_json_formatter_emits_only_allowlisted_context() -> None:
    record = logging.LogRecord(
        name="alita.api",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="http_request_completed",
        args=(),
        exc_info=None,
    )
    record.request_id = "request-123"
    record.http_status = 200
    record.secret = "must-not-be-serialized"

    formatted = json.loads(JsonFormatter().format(record))

    assert formatted["message"] == "http_request_completed"
    assert formatted["request_id"] == "request-123"
    assert formatted["http_status"] == 200
    assert "secret" not in formatted
