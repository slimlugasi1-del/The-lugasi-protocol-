import os
import json
import sqlite3
import tempfile
import threading
import unittest
from io import BytesIO
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import server
from server import decide_route, init_db, make_handler


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(
            os.environ,
            {
                "OPENROUTER_API_KEY": "",
                "DOWE_LOCAL_BASE_URL": "",
                "DOWE_LOCAL_MODEL": "",
            },
        )
        self.environment.start()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "dowe.db"
        init_db(self.db_path)

    def tearDown(self):
        self.temp_dir.cleanup()
        self.environment.stop()

    def route(self, budget, workload="short", online=True):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        try:
            return decide_route(
                connection,
                {
                    "memory_budget_gb": budget,
                    "workload": workload,
                    "network_available": online,
                },
            )
        finally:
            connection.close()

    def test_selects_largest_local_profile_that_fits(self):
        result = self.route(4, "long")
        self.assertEqual(result["route"], "local")
        self.assertIn("3B", result["model"]["name"])
        self.assertLessEqual(result["estimated_memory_gb"], 4)

    def test_db_name_and_models_schema_match_profile_fields(self):
        self.assertEqual(server.DB_NAME, "dowe.db")
        with sqlite3.connect(self.db_path) as connection:
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(models)")
            }
        self.assertTrue(
            {"id", "name", "size_gb", "local_size", "cloud_size"} <= columns
        )

    def test_init_db_preserves_existing_models_schema(self):
        legacy_path = Path(self.temp_dir.name) / "existing.db"
        with sqlite3.connect(legacy_path) as connection:
            connection.execute(
                """
                CREATE TABLE models (
                    id INTEGER PRIMARY KEY,
                    name TEXT,
                    size_gb REAL,
                    local_size REAL,
                    cloud_size REAL
                )
                """
            )
        init_db(legacy_path)
        init_db(legacy_path)
        with sqlite3.connect(legacy_path) as connection:
            columns = [
                row[1] for row in connection.execute("PRAGMA table_info(models)")
            ]
            count = connection.execute(
                "SELECT COUNT(*) FROM models WHERE name LIKE 'DOWE Edge %'"
            ).fetchone()[0]
        self.assertEqual(columns, ["id", "name", "size_gb", "local_size", "cloud_size"])
        self.assertEqual(count, len(server.MODEL_PROFILES))

    def test_routes_to_cloud_when_long_context_exceeds_local_budget(self):
        result = self.route(2, "long")
        self.assertEqual(result["route"], "cloud")
        self.assertEqual(result["memory_scope"], "cloud")

    def test_defers_when_no_local_profile_fits_offline(self):
        result = self.route(2, "long", online=False)
        self.assertEqual(result["route"], "defer")
        self.assertIsNone(result["model"])
        self.assertIsNone(result["estimated_memory_gb"])

    def test_rejects_invalid_route_inputs(self):
        with sqlite3.connect(self.db_path) as connection:
            with self.assertRaisesRegex(ValueError, "memory_budget_gb"):
                decide_route(connection, {"memory_budget_gb": float("nan"), "workload": "short"})
            with self.assertRaisesRegex(ValueError, "workload"):
                decide_route(connection, {"memory_budget_gb": 4, "workload": "huge"})


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(
            os.environ,
            {
                "OPENROUTER_API_KEY": "",
                "DOWE_LOCAL_BASE_URL": "",
                "DOWE_LOCAL_MODEL": "",
            },
        )
        self.environment.start()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "dowe.db"
        init_db(self.db_path)
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(self.db_path)
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp_dir.cleanup()
        self.environment.stop()

    def test_api_lists_models_routes_and_persists_history(self):
        with urlopen(f"{self.base_url}/api/models") as response:
            models = json.load(response)["models"]
        self.assertEqual(len(models), 3)

        request = Request(
            f"{self.base_url}/api/route",
            data=json.dumps(
                {
                    "memory_budget_gb": 2,
                    "workload": "short",
                    "network_available": True,
                }
            ).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request) as response:
            result = json.load(response)
        self.assertEqual(result["route"], "defer")
        self.assertIsNone(result["model"])

        with urlopen(f"{self.base_url}/api/history") as response:
            history = json.load(response)["history"]
        self.assertEqual(history[0]["route"], "defer")
        self.assertIsNone(history[0]["model_name"])

    def test_chat_uses_openrouter_and_does_not_save_prompt(self):
        completion = BytesIO(
            json.dumps(
                {"choices": [{"message": {"content": "Cloud response"}}]}
            ).encode()
        )
        with patch.dict(
            os.environ,
            {"OPENROUTER_API_KEY": "test-key", "OPENROUTER_MODEL": "test/model"},
        ):
            with patch("server.urlopen", return_value=completion) as upstream:
                request = Request(
                    f"{self.base_url}/api/chat",
                    data=json.dumps(
                        {
                            "prompt": "private test prompt",
                            "memory_budget_gb": 2,
                            "workload": "short",
                            "network_available": True,
                        }
                    ).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(request) as response:
                    result = json.load(response)

        self.assertEqual(result["route"], "cloud")
        self.assertEqual(result["response"], "Cloud response")
        self.assertEqual(result["execution"]["provider"], "OpenRouter")
        self.assertEqual(result["execution"]["provider_model"], "test/model")
        upstream_request = upstream.call_args.args[0]
        self.assertEqual(upstream_request.get_header("Authorization"), "Bearer test-key")
        self.assertEqual(
            json.loads(upstream_request.data)["model"],
            "test/model",
        )
        self.assertNotIn("prompt", result)

    def test_api_returns_clear_validation_error(self):
        request = Request(
            f"{self.base_url}/api/route",
            data=b'{"memory_budget_gb":2,"workload":"invalid"}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as error:
            urlopen(request)
        self.assertEqual(error.exception.code, 400)
        self.assertIn("workload", json.load(error.exception)["error"])

    def test_openrouter_request_parses_completion(self):
        completion = BytesIO(
            json.dumps(
                {"choices": [{"message": {"content": "Hello from a mocked provider"}}]}
            ).encode()
        )
        with patch("server.urlopen", return_value=completion) as upstream:
            answer = server.request_completion(
                server.OPENROUTER_URL,
                "test/model",
                "hello",
                api_key="test-key",
                referer="http://localhost:4173",
            )
        self.assertEqual(answer, "Hello from a mocked provider")
        headers = {
            name.lower(): value
            for name, value in upstream.call_args.args[0].header_items()
        }
        self.assertEqual(headers["http-referer"], "http://localhost:4173")


if __name__ == "__main__":
    unittest.main()
