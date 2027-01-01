"""HTTP-level integration tests using temporary, isolated SQLite databases."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


class TrackerAPITest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db_path = Path(self.temp.name) / "test.sqlite3"
        self.client = TestClient(create_app(self.db_path))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def create(self, **changes):
        data = {"company": "Example Labs", "role": "Backend Developer", **changes}
        response = self.client.post("/applications", json=data)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def move(self, application_id, status):
        return self.client.patch(f"/applications/{application_id}/status", json={"status": status})

    def test_health_and_openapi(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})
        self.assertIn("/applications", self.client.get("/openapi.json").json()["paths"])

    def test_create_and_get_normalizes_input(self):
        response = self.client.post("/applications", json={"company": " Example Labs ", "role": " Backend Engineer ", "location": "Hyderabad"})
        self.assertEqual(response.status_code, 201)
        result = response.json()
        self.assertEqual(result["company"], "Example Labs")
        self.assertEqual(result["role"], "Backend Engineer")
        self.assertEqual(result["status"], "saved")
        self.assertEqual(response.headers["location"], f"/applications/{result['id']}")
        self.assertEqual(self.client.get(response.headers["location"]).json(), result)
        event = self.client.get(f"/applications/{result['id']}/history").json()[0]
        self.assertIsNone(event["previous_status"])
        self.assertEqual(event["new_status"], "saved")

    def test_reject_invalid_creation(self):
        cases = [
            {"company": " ", "role": "Developer"},
            {"company": "A" * 121, "role": "Developer"},
            {"company": "Example Labs"},
            {"company": "Example Labs", "role": "Developer", "status": "accepted"},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assertEqual(self.client.post("/applications", json=case).status_code, 422)
        self.assertEqual(self.client.get("/applications").json()["total"], 0)

    def test_patch_fields_and_clear_optional_value(self):
        application = self.create(notes="Call for details", location="Remote")
        target = f"/applications/{application['id']}"
        result = self.client.patch(target, json={"role": "API Engineer", "notes": None})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["role"], "API Engineer")
        self.assertIsNone(result.json()["notes"])
        self.assertEqual(result.json()["location"], "Remote")
        self.assertEqual(result.json()["created_at"], application["created_at"])
        self.assertNotEqual(result.json()["updated_at"], application["updated_at"])
        self.assertEqual(self.client.patch(target, json={}).json(), result.json())
        self.assertEqual(self.client.patch(target, json={"company": None}).status_code, 422)
        self.assertEqual(self.client.patch(target, json={"status": "offer"}).status_code, 422)

    def test_status_workflow_and_idempotent_retries(self):
        application = self.create()
        application_id = application["id"]
        for next_status in ("applied", "screening", "interview", "offer", "accepted"):
            result = self.move(application_id, next_status)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["status"], next_status)
            self.assertEqual(self.move(application_id, next_status).json(), result.json())
        history = self.client.get(f"/applications/{application_id}/history").json()
        self.assertEqual([event["new_status"] for event in history], ["saved", "applied", "screening", "interview", "offer", "accepted"])
        self.assertEqual([event["previous_status"] for event in history], [None, "saved", "applied", "screening", "interview", "offer"])
        self.assertEqual(self.move(application_id, "applied").status_code, 409)

    def test_invalid_transition_is_non_mutating(self):
        application = self.create()
        application_id = application["id"]
        self.assertEqual(self.move(application_id, "accepted").status_code, 409)
        self.assertEqual(self.move(application_id, "not-a-status").status_code, 422)
        self.assertEqual(self.client.get(f"/applications/{application_id}").json(), application)
        self.assertEqual(len(self.client.get(f"/applications/{application_id}/history").json()), 1)

    def test_filter_search_and_pagination(self):
        first = self.create(company="Example Labs", role="Python Engineer")
        self.create(company="Fictional Labs", role="Frontend Engineer")
        latest = self.create(company="Example Labs", role="QA Engineer")
        self.assertEqual(self.move(first["id"], "applied").status_code, 200)
        page = self.client.get("/applications", params={"limit": 1}).json()
        self.assertEqual(page["total"], 3)
        self.assertEqual(page["items"][0]["id"], latest["id"])
        self.assertEqual(self.client.get("/applications", params={"limit": 1, "offset": 3}).json()["items"], [])
        page = self.client.get("/applications", params={"company": "example", "q": "python", "status": "applied"}).json()
        self.assertEqual(page["total"], 1)
        self.assertEqual(page["items"][0]["id"], first["id"])
        for key, value in [("limit", 0), ("offset", -1), ("status", "invalid"), ("limit", 101)]:
            self.assertEqual(self.client.get("/applications", params={key: value}).status_code, 422)

    def test_summary_counts_current_status_and_empty_categories(self):
        expected = {name: 0 for name in ("saved", "applied", "screening", "interview", "offer", "accepted", "rejected", "withdrawn")}
        response = self.client.get("/applications/summary")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"total": 0, "by_status": expected})
        first = self.create()
        second = self.create()
        self.create()
        self.assertEqual(self.move(first["id"], "applied").status_code, 200)
        self.assertEqual(self.move(first["id"], "interview").status_code, 200)
        self.assertEqual(self.move(second["id"], "withdrawn").status_code, 200)
        expected.update(saved=1, interview=1, withdrawn=1)
        self.assertEqual(self.client.get("/applications/summary").json(), {"total": 3, "by_status": expected})
        self.assertEqual(self.client.delete(f"/applications/{second['id']}").status_code, 204)
        expected["withdrawn"] = 0
        self.assertEqual(self.client.get("/applications/summary").json(), {"total": 2, "by_status": expected})

    def test_search_literals_and_sql_injection(self):
        literal = self.create(company="100% Fictional", role="Data_Engineer")
        self.create(company="Sample Company", role="Data Engineer")
        for query in ("%", "_"):
            result = self.client.get("/applications", params={"q": query}).json()
            self.assertEqual([item["id"] for item in result["items"]], [literal["id"]])
        result = self.client.get("/applications", params={"q": "' OR 1=1 --"}).json()
        self.assertEqual(result["total"], 0)
        self.assertEqual(self.client.get("/applications").json()["total"], 2)

    def test_delete_cascades_and_missing_is_404(self):
        application = self.create()
        target = f"/applications/{application['id']}"
        self.assertEqual(self.client.delete(target).status_code, 204)
        for response in (self.client.get(target), self.client.get(target + "/history"), self.client.delete(target), self.client.patch(target, json={"role": "Engineer"}), self.move(application["id"], "applied")):
            self.assertEqual(response.status_code, 404)
        with sqlite3.connect(self.db_path) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM status_events").fetchone()[0], 0)

    def test_persistence_across_app_restart(self):
        result = self.create()
        with TestClient(create_app(self.db_path)) as reopened:
            self.assertEqual(reopened.get(f"/applications/{result['id']}").json(), result)


if __name__ == "__main__":
    unittest.main()
