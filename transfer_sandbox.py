"""Copy existing sandbox rules and logs from the local backend to an empty private beta."""

import getpass
import json
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def request_json(url: str, payload: dict | None = None, token: str | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{url} returned HTTP {error.code}: {detail}") from error
    except URLError as error:
        raise RuntimeError(f"Could not connect to {url}: {error.reason}") from error


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python transfer_sandbox.py https://your-service.onrender.com")
        return 2

    source_url = input("Local backend URL [http://127.0.0.1:8000]: ").strip() or "http://127.0.0.1:8000"
    target_url = sys.argv[1].rstrip("/")
    source_url = source_url.rstrip("/")

    try:
        source_config = request_json(f"{source_url}/api/auth/config")
        source_token = None
        if source_config.get("required"):
            source_password = getpass.getpass("Local backend password (not displayed): ")
            source_session = request_json(f"{source_url}/api/auth/login", {"password": source_password})
            source_token = source_session.get("accessToken")
            if not source_token:
                raise RuntimeError("The source did not issue an access token.")
        backup = request_json(f"{source_url}/api/sandbox/backup", token=source_token)
        target_config = request_json(f"{target_url}/api/auth/config")
        target_token = None
        if target_config.get("required"):
            password = getpass.getpass("Private beta password (not displayed): ")
            session = request_json(f"{target_url}/api/auth/login", {"password": password})
            target_token = session.get("accessToken")
            if not target_token:
                raise RuntimeError("The target did not issue an access token.")

        result = request_json(f"{target_url}/api/sandbox/restore", backup, target_token)
        print(
            "Transferred "
            f"{result['rules']} rules, {result['events']} events, "
            f"and {result['auditLogs']} audit records."
        )
        return 0
    except (HTTPError, RuntimeError, KeyError, ValueError) as error:
        print(f"Transfer failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
