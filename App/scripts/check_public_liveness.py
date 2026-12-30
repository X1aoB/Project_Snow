"""One loopback probe, sent to the isolated CI container over docker exec."""
from contextlib import closing
from http.client import HTTPConnection
import json


def live() -> bool:
    with closing(HTTPConnection("127.0.0.1", 8000, timeout=2)) as connection:
        connection.request("GET", "/public/v1/health/live")
        response = connection.getresponse()
        if response.status != 200:
            return False
        payload = json.load(response)
        return isinstance(payload, dict) and payload.get("status") == "ok"


if __name__ == "__main__":
    raise SystemExit(0 if live() else 1)
