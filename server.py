#!/usr/bin/env python3
"""Local DOWE routing prototype backed by SQLite."""

import json
import math
import os
import sqlite3
from contextlib import closing
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
DB_NAME = "dowe.db"
DEFAULT_DB_PATH = Path(os.environ.get("DOWE_DB", ROOT / DB_NAME))
SHORT_CONTEXT_GB = 0.25
LONG_CONTEXT_GB = 1.4
LOCAL_RUNTIME_OVERHEAD_GB = 0.25
CLOUD_RUNTIME_OVERHEAD_GB = 0.5
MAX_REQUEST_BYTES = 16_384
MAX_PROMPT_CHARACTERS = 12_000
OPENROUTER_URL = "https://openrouter.ai/api/v1"

MODEL_PROFILES = (
    {
        "name": "DOWE Edge 1.5B · Q4",
        "size_gb": 3.0,
        "local_size": 0.95,
        "cloud_size": 3.2,
    },
    {
        "name": "DOWE Edge 3B · Q4",
        "size_gb": 6.0,
        "local_size": 1.9,
        "cloud_size": 6.4,
    },
    {
        "name": "DOWE Edge 7B · Q4",
        "size_gb": 14.0,
        "local_size": 4.4,
        "cloud_size": 14.8,
    },
)


def connect(db_path):
    connection = sqlite3.connect(db_path, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db(db_path=DEFAULT_DB_PATH):
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(db_path)) as connection:
        with connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS models (
                    id INTEGER PRIMARY KEY,
                    name TEXT,
                    size_gb REAL,
                    local_size REAL,
                    cloud_size REAL
                );
                CREATE TABLE IF NOT EXISTS route_history (
                    id INTEGER PRIMARY KEY,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    memory_budget_gb REAL NOT NULL,
                    workload TEXT NOT NULL,
                    network_available INTEGER NOT NULL,
                    route TEXT NOT NULL,
                    model_id INTEGER REFERENCES models(id),
                    estimated_memory_gb REAL,
                    reason TEXT NOT NULL
                );
                """
            )
            for model in MODEL_PROFILES:
                exists = connection.execute(
                    "SELECT 1 FROM models WHERE name = ? LIMIT 1",
                    (model["name"],),
                ).fetchone()
                if exists is None:
                    connection.execute(
                        """
                        INSERT INTO models (name, size_gb, local_size, cloud_size)
                        VALUES (:name, :size_gb, :local_size, :cloud_size)
                        """,
                        model,
                    )


def list_models(connection):
    return [
        dict(row)
        for row in connection.execute(
            """
            SELECT id, name, size_gb, local_size, cloud_size
            FROM models ORDER BY size_gb
            """
        )
    ]


def provider_configuration():
    return {
        "cloud": bool(os.environ.get("OPENROUTER_API_KEY")),
        "local": bool(
            os.environ.get("DOWE_LOCAL_BASE_URL")
            and os.environ.get("DOWE_LOCAL_MODEL")
        ),
    }


def decide_route(connection, payload, providers=None):
    memory_budget = payload.get("memory_budget_gb")
    if isinstance(memory_budget, bool) or not isinstance(memory_budget, (int, float)):
        raise ValueError("memory_budget_gb must be a number between 0.5 and 1024.")
    memory_budget = float(memory_budget)
    if not math.isfinite(memory_budget) or not 0.5 <= memory_budget <= 1024:
        raise ValueError("memory_budget_gb must be a number between 0.5 and 1024.")

    workload = payload.get("workload")
    if workload not in ("short", "long"):
        raise ValueError("workload must be 'short' or 'long'.")

    network_available = payload.get("network_available", True)
    if not isinstance(network_available, bool):
        raise ValueError("network_available must be true or false.")

    context_memory = LONG_CONTEXT_GB if workload == "long" else SHORT_CONTEXT_GB
    models = list_models(connection)
    local_candidates = [
        model
        for model in models
        if model["local_size"] + context_memory + LOCAL_RUNTIME_OVERHEAD_GB
        <= memory_budget
    ]
    cloud_available = network_available and (
        providers is None or providers.get("cloud", False)
    )
    local_available = bool(local_candidates) and (
        providers is None or providers.get("local", False)
    )

    model = None
    estimated_memory = None
    if local_available:
        model = max(local_candidates, key=lambda candidate: candidate["size_gb"])
        route = "local"
        estimated_memory = (
            model["local_size"] + context_memory + LOCAL_RUNTIME_OVERHEAD_GB
        )
        reason = (
            f"{model['name']} fits the {memory_budget:g} GB device budget, "
            f"including estimated context and runtime overhead."
        )
    elif cloud_available:
        model = max(models, key=lambda candidate: candidate["size_gb"])
        route = "cloud"
        estimated_memory = (
            model["cloud_size"] + context_memory + CLOUD_RUNTIME_OVERHEAD_GB
        )
        if local_candidates:
            reason = (
                "A local profile fits, but no local inference provider is configured; "
                f"route to OpenRouter for {model['name']}."
            )
        else:
            reason = (
                "No local profile fits the selected workload and memory budget; "
                f"route to OpenRouter for {model['name']}."
            )
    else:
        route = "defer"
        if local_candidates:
            reason = (
                "A local profile fits, but no local inference provider is configured "
                "and cloud routing is unavailable."
            )
        else:
            reason = (
                "No local profile fits the selected workload and memory budget, "
                "and cloud routing is unavailable."
            )

    if estimated_memory is not None:
        estimated_memory = round(estimated_memory, 2)

    connection.execute(
        """
        INSERT INTO route_history
            (memory_budget_gb, workload, network_available, route,
             model_id, estimated_memory_gb, reason)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            memory_budget,
            workload,
            int(network_available),
            route,
            model["id"] if model else None,
            estimated_memory,
            reason,
        ),
    )
    connection.commit()

    return {
        "route": route,
        "model": model,
        "memory_scope": route if route != "defer" else None,
        "estimated_memory_gb": estimated_memory,
        "reason": reason,
    }


def list_history(connection, limit=8):
    return [
        dict(row)
        for row in connection.execute(
            """
            SELECT h.id, h.created_at, h.memory_budget_gb, h.workload,
                   h.network_available, h.route, h.estimated_memory_gb,
                   h.reason, m.name AS model_name
            FROM route_history h
            LEFT JOIN models m ON m.id = h.model_id
            ORDER BY h.id DESC
            LIMIT ?
            """,
            (limit,),
        )
    ]


class ProviderError(Exception):
    def __init__(self, message, status=503):
        super().__init__(message)
        self.status = status


def request_completion(base_url, model_name, prompt, api_key=None, referer=None):
    request = Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=json.dumps(
            {
                "model": model_name,
                "messages": [{"role": "user", "content": prompt}],
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    if api_key:
        request.add_header("Authorization", f"Bearer {api_key}")
    if referer:
        request.add_header("HTTP-Referer", referer)
    if base_url.rstrip("/") == OPENROUTER_URL:
        request.add_header("X-Title", "DOWE Hybrid Runtime")

    try:
        with urlopen(request, timeout=90) as response:
            result = json.loads(response.read())
    except HTTPError as error:
        try:
            provider_error = json.loads(error.read()).get("error", {})
            message = provider_error.get("message", "The model provider rejected the request.")
        except (json.JSONDecodeError, AttributeError):
            message = "The model provider rejected the request."
        raise ProviderError(f"Model provider error ({error.code}): {message[:400]}", 502) from error
    except (URLError, TimeoutError) as error:
        raise ProviderError("Could not reach the configured model provider.", 502) from error
    except json.JSONDecodeError as error:
        raise ProviderError("The model provider returned an invalid response.", 502) from error

    try:
        content = result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise ProviderError("The model provider response did not contain a completion.", 502) from error
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    if not isinstance(content, str) or not content.strip():
        raise ProviderError("The model provider returned an empty completion.", 502)
    return content


def run_prompt(route_result, prompt):
    if route_result["route"] == "defer":
        raise ProviderError(route_result["reason"])
    if route_result["route"] == "cloud":
        api_key = os.environ.get("OPENROUTER_API_KEY")
        if not api_key:
            raise ProviderError(
                "Cloud routing selected, but OPENROUTER_API_KEY is not configured."
            )
        return request_completion(
            OPENROUTER_URL,
            os.environ.get("OPENROUTER_MODEL", "openai/gpt-4o-mini"),
            prompt,
            api_key=api_key,
            referer=os.environ.get(
                "OPENROUTER_HTTP_REFERER", "http://localhost:4173"
            ),
        )

    local_url = os.environ.get("DOWE_LOCAL_BASE_URL")
    local_model = os.environ.get("DOWE_LOCAL_MODEL")
    if not local_url or not local_model:
        raise ProviderError(
            "Local routing selected, but no local model is configured. "
            "Set DOWE_LOCAL_BASE_URL and DOWE_LOCAL_MODEL."
        )
    return request_completion(
        local_url,
        local_model,
        prompt,
        api_key=os.environ.get("DOWE_LOCAL_API_KEY"),
    )


def execution_details(route):
    if route == "cloud":
        return {
            "provider": "OpenRouter",
            "provider_model": os.environ.get(
                "OPENROUTER_MODEL", "openai/gpt-4o-mini"
            ),
        }
    return {
        "provider": "local",
        "provider_model": os.environ["DOWE_LOCAL_MODEL"],
    }


def make_handler(db_path):
    class RequestHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(ROOT), **kwargs)

        def send_json(self, status, payload):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlsplit(self.path).path
            if not path.startswith("/api/"):
                return super().do_GET()
            if path not in ("/api/health", "/api/models", "/api/history"):
                return self.send_json(404, {"error": "API endpoint not found."})

            with closing(connect(db_path)) as connection:
                if path == "/api/health":
                    payload = {
                        "status": "ok",
                        "service": "dowe-local-router",
                        "cloud_configured": bool(os.environ.get("OPENROUTER_API_KEY")),
                        "local_configured": bool(
                            os.environ.get("DOWE_LOCAL_BASE_URL")
                            and os.environ.get("DOWE_LOCAL_MODEL")
                        ),
                    }
                elif path == "/api/models":
                    payload = {"models": list_models(connection)}
                else:
                    payload = {"history": list_history(connection)}
            self.send_json(200, payload)

        def do_POST(self):
            path = urlsplit(self.path).path
            if path not in ("/api/route", "/api/chat"):
                return self.send_json(404, {"error": "API endpoint not found."})
            try:
                content_length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self.send_json(400, {"error": "Invalid Content-Length."})
            if content_length <= 0 or content_length > MAX_REQUEST_BYTES:
                return self.send_json(413, {"error": "Request body is empty or too large."})
            try:
                payload = json.loads(self.rfile.read(content_length))
                if not isinstance(payload, dict):
                    raise ValueError("Request body must be a JSON object.")
                if path == "/api/chat":
                    prompt = payload.get("prompt")
                    if not isinstance(prompt, str) or not prompt.strip():
                        raise ValueError("prompt must be a non-empty string.")
                    if len(prompt) > MAX_PROMPT_CHARACTERS:
                        raise ValueError(
                            f"prompt must be at most {MAX_PROMPT_CHARACTERS} characters."
                        )
                with closing(connect(db_path)) as connection:
                    result = decide_route(connection, payload, provider_configuration())
            except (json.JSONDecodeError, UnicodeDecodeError):
                return self.send_json(400, {"error": "Request body must be valid JSON."})
            except ValueError as error:
                return self.send_json(400, {"error": str(error)})
            if path == "/api/chat":
                try:
                    result["response"] = run_prompt(result, prompt.strip())
                    result["execution"] = execution_details(result["route"])
                except ProviderError as error:
                    return self.send_json(error.status, {"error": str(error), "route": result})
            self.send_json(200, result)

    return RequestHandler


def serve(host="127.0.0.1", port=4173, db_path=DEFAULT_DB_PATH):
    init_db(db_path)
    server = ThreadingHTTPServer((host, port), make_handler(db_path))
    print(f"DOWE Hybrid Runtime available at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping DOWE Hybrid Runtime.")
    finally:
        server.server_close()


if __name__ == "__main__":
    serve(
        host=os.environ.get("DOWE_HOST", "127.0.0.1"),
        port=int(os.environ.get("DOWE_PORT", os.environ.get("PORT", "4173"))),
    )
