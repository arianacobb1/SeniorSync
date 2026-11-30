from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app import create_app


def make_app(tempdir, name="test.db"):
    return create_app({"TESTING": True, "DATABASE": str(Path(tempdir) / name)})


def sign_up(client, email="ariana@example.com", password="correct-horse"):
    response = client.post('/api/signup', json={"email": email, "password": password})
    assert response.status_code == 201, response.get_json()
    return response


class SeniorSyncTest(unittest.TestCase):
    """Assignment features, using a logged-in student."""

    def setUp(self):
        self.tempdir = TemporaryDirectory()
        self.app = make_app(self.tempdir.name)
        self.client = self.app.test_client()
        sign_up(self.client)

    def tearDown(self):
        self.tempdir.cleanup()

    # --- Helpers ---

    def add(self, title, days_from_today, course="CS 401", **extra):
        due_date = (date.today() + timedelta(days=days_from_today)).isoformat()
        response = self.client.post('/api/assignments', json={
            "title": title, "course": course, "due_date": due_date, **extra,
        })
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.get_json()['id']

    def complete(self, assignment_id, done=True):
        response = self.client.patch(f"/api/assignments/{assignment_id}", json={"completed": done})
        self.assertEqual(response.status_code, 200)

    def rows(self):
        return self.client.get('/api/assignments').get_json()

    def summary(self):
        return self.client.get('/api/summary').get_json()

    # --- Adding and completing ---

    def test_add_prioritize_complete(self):
        assignment_id = self.add("Spanish project", 2, course="SPAN 201")
        assignments = self.rows()
        self.assertEqual(len(assignments), 1)
        self.assertEqual(assignments[0]['urgency'], 'due-soon')
        self.assertEqual(self.summary()['due_soon'], 1)
        self.complete(assignment_id)
        self.assertEqual(self.summary()['completed'], 1)

    def test_invalid_input_is_rejected(self):
        for body in (
            {"title": "Test", "course": "CS", "due_date": "not-a-date"},
            {"title": "", "course": "CS", "due_date": date.today().isoformat()},
            {"title": "x" * 121, "course": "CS", "due_date": date.today().isoformat()},
            {"title": "Test", "course": "CS", "due_date": date.today().isoformat(), "notes": "x" * 1001},
        ):
            self.assertEqual(self.client.post('/api/assignments', json=body).status_code, 400, body)

    def test_notes_are_saved(self):
        self.add("Essay", 5, notes="Rubric is on Canvas")
        self.assertEqual(self.rows()[0]['notes'], "Rubric is on Canvas")

    def test_overdue_and_future_dates(self):
        self.add("overdue", -1)
        self.add("upcoming", 10)
        statuses = {row['title']: row['urgency'] for row in self.rows()}
        self.assertEqual(statuses, {'overdue': 'overdue', 'upcoming': 'upcoming'})

    # --- Editing ---

    def test_edit_every_field(self):
        assignment_id = self.add("Draft", 10, course="ENG 220")
        new_due = (date.today() + timedelta(days=1)).isoformat()
        response = self.client.patch(f"/api/assignments/{assignment_id}", json={
            "title": "Final draft", "course": "ENG 221", "due_date": new_due, "notes": "Print 2 copies",
        })
        self.assertEqual(response.status_code, 200)
        row = self.rows()[0]
        self.assertEqual(
            (row['title'], row['course'], row['due_date'], row['notes'], row['urgency']),
            ("Final draft", "ENG 221", new_due, "Print 2 copies", "due-soon"),
        )

    def test_edit_rejects_bad_values(self):
        assignment_id = self.add("Draft", 10)
        for body in ({"title": ""}, {"due_date": "tomorrow"}, {"completed": "yes"}, {}):
            response = self.client.patch(f"/api/assignments/{assignment_id}", json=body)
            self.assertEqual(response.status_code, 400, body)
        self.assertEqual(self.rows()[0]['title'], "Draft")

    def test_edit_unknown_assignment_returns_404(self):
        response = self.client.patch('/api/assignments/999', json={"completed": True})
        self.assertEqual(response.status_code, 404)

    # --- Deleting ---

    def test_delete(self):
        keep = self.add("Keep me", 3)
        gone = self.add("Delete me", 4)
        self.assertEqual(self.client.delete(f"/api/assignments/{gone}", json={}).status_code, 200)
        self.assertEqual([r['id'] for r in self.rows()], [keep])
        self.assertEqual(self.summary()['total'], 1)
        # Deleting it again finds nothing.
        self.assertEqual(self.client.delete(f"/api/assignments/{gone}", json={}).status_code, 404)

    # --- Sorting ---

    def test_assignments_sorted_by_due_date(self):
        # Added out of order on purpose.
        self.add("Later", 10)
        self.add("Overdue", -2)
        self.add("Today", 0)
        self.add("Tomorrow", 1)
        rows = self.rows()
        self.assertEqual([r['title'] for r in rows], ["Overdue", "Today", "Tomorrow", "Later"])
        self.assertEqual([r['days_left'] for r in rows], [-2, 0, 1, 10])

    def test_completed_assignments_sort_last(self):
        early = self.add("Early but done", -5)
        self.add("Later", 7)
        self.add("Soon", 1)
        self.complete(early)
        rows = self.rows()
        self.assertEqual([r['title'] for r in rows], ["Soon", "Later", "Early but done"])
        self.assertEqual(rows[-1]['urgency'], 'completed')

    def test_due_soon_boundary_is_three_days(self):
        self.add("Three days", 3)
        self.add("Four days", 4)
        statuses = {r['title']: r['urgency'] for r in self.rows()}
        self.assertEqual(statuses, {"Three days": "due-soon", "Four days": "upcoming"})

    # --- Summary counters ---

    def test_summary_empty(self):
        self.assertEqual(self.summary(), {"total": 0, "completed": 0, "due_soon": 0, "overdue": 0})

    def test_summary_counts_each_category(self):
        self.add("Overdue 1", -3)
        self.add("Overdue 2", -1)
        self.add("Due today", 0)
        self.add("Due in 3", 3)
        self.add("Upcoming", 12)
        self.complete(self.add("Finished", -4))  # overdue date, but completed
        self.assertEqual(self.summary(), {"total": 6, "completed": 1, "due_soon": 2, "overdue": 2})

    def test_summary_updates_when_completed_and_reopened(self):
        assignment_id = self.add("Essay", -1)
        self.assertEqual(self.summary()['overdue'], 1)
        self.complete(assignment_id)
        self.assertEqual((self.summary()['overdue'], self.summary()['completed']), (0, 1))
        self.complete(assignment_id, done=False)
        self.assertEqual((self.summary()['overdue'], self.summary()['completed']), (1, 0))


class AccountTest(unittest.TestCase):
    """Signing up, logging in, and keeping each student's data private."""

    def setUp(self):
        self.tempdir = TemporaryDirectory()
        self.app = make_app(self.tempdir.name)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_must_log_in_to_see_assignments(self):
        client = self.app.test_client()
        self.assertEqual(client.get('/api/me').get_json(), {"logged_in": False})
        for method, path in (("get", "/api/assignments"), ("get", "/api/summary")):
            self.assertEqual(getattr(client, method)(path).status_code, 401)
        self.assertEqual(client.post('/api/assignments', json={}).status_code, 401)
        self.assertEqual(client.delete('/api/assignments/1', json={}).status_code, 401)

    def test_signup_login_logout(self):
        client = self.app.test_client()
        sign_up(client, "Ariana@Example.com")
        self.assertEqual(client.get('/api/me').get_json(), {"logged_in": True, "email": "ariana@example.com"})
        client.post('/api/logout', json={})
        self.assertEqual(client.get('/api/assignments').status_code, 401)
        bad = client.post('/api/login', json={"email": "ariana@example.com", "password": "wrong-password"})
        self.assertEqual(bad.status_code, 401)
        good = client.post('/api/login', json={"email": "ARIANA@example.com", "password": "correct-horse"})
        self.assertEqual(good.status_code, 200)
        self.assertEqual(client.get('/api/assignments').status_code, 200)

    def test_login_error_does_not_reveal_which_emails_exist(self):
        client = self.app.test_client()
        sign_up(client)
        client.post('/api/logout', json={})
        wrong_password = client.post('/api/login', json={"email": "ariana@example.com", "password": "nope-nope"})
        no_account = client.post('/api/login', json={"email": "nobody@example.com", "password": "nope-nope"})
        self.assertEqual(wrong_password.get_json(), no_account.get_json())

    def test_signup_validation(self):
        client = self.app.test_client()
        self.assertEqual(client.post('/api/signup', json={"email": "not-an-email", "password": "long-enough"}).status_code, 400)
        self.assertEqual(client.post('/api/signup', json={"email": "a@b.co", "password": "short"}).status_code, 400)
        sign_up(client, "a@b.co")
        self.assertEqual(client.post('/api/signup', json={"email": "A@B.co", "password": "long-enough"}).status_code, 409)

    def test_passwords_are_not_stored_in_plain_text(self):
        sign_up(self.app.test_client(), password="correct-horse")
        stored = self.app.extensions["seniorsync_db"].one("SELECT password_hash FROM users")
        self.assertNotIn("correct-horse", stored["password_hash"])

    def test_students_only_see_and_change_their_own_work(self):
        ariana, nyla = self.app.test_client(), self.app.test_client()
        sign_up(ariana, "ariana@example.com")
        sign_up(nyla, "nyla@example.com")
        due = date.today().isoformat()
        mine = ariana.post('/api/assignments', json={"title": "Mine", "course": "CS 401", "due_date": due}).get_json()['id']
        nyla.post('/api/assignments', json={"title": "Hers", "course": "CS 401", "due_date": due})

        self.assertEqual([r['title'] for r in ariana.get('/api/assignments').get_json()], ["Mine"])
        self.assertEqual([r['title'] for r in nyla.get('/api/assignments').get_json()], ["Hers"])
        self.assertEqual(nyla.get('/api/summary').get_json()['total'], 1)
        # Nyla can't edit or delete Ariana's assignment, even knowing its id.
        self.assertEqual(nyla.patch(f'/api/assignments/{mine}', json={"title": "Hacked"}).status_code, 404)
        self.assertEqual(nyla.delete(f'/api/assignments/{mine}', json={}).status_code, 404)
        self.assertEqual(ariana.get('/api/assignments').get_json()[0]['title'], "Mine")

    def test_changes_must_be_sent_as_json(self):
        client = self.app.test_client()
        sign_up(client)
        response = client.post('/api/assignments', data={"title": "x", "course": "y", "due_date": "2030-01-01"})
        self.assertEqual(response.status_code, 415)


class SeedDemoTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = TemporaryDirectory()
        self.app = make_app(self.tempdir.name, "demo.db")
        self.client = self.app.test_client()
        sign_up(self.client, "demo@example.com")

    def tearDown(self):
        self.tempdir.cleanup()

    def test_seed_keeps_existing_data_and_skips_duplicates(self):
        from seed_demo import DEMO_ASSIGNMENTS, seed
        self.client.post('/api/assignments', json={
            "title": "My real assignment", "course": "CS 401", "due_date": date.today().isoformat(),
        })
        added, skipped = seed(self.app, "demo@example.com")
        self.assertEqual((added, skipped), (len(DEMO_ASSIGNMENTS), 0))
        # Running it again adds nothing new.
        self.assertEqual(seed(self.app, "demo@example.com"), (0, len(DEMO_ASSIGNMENTS)))
        rows = self.client.get('/api/assignments').get_json()
        self.assertEqual(len(rows), len(DEMO_ASSIGNMENTS) + 1)
        self.assertIn("My real assignment", [r['title'] for r in rows])
        # Every dashboard category has at least one example.
        summary = self.client.get('/api/summary').get_json()
        for key in ("completed", "due_soon", "overdue"):
            self.assertGreater(summary[key], 0, key)
        self.assertIn('upcoming', {r['urgency'] for r in rows})

    def test_seed_only_touches_that_account(self):
        from seed_demo import seed
        other = self.app.test_client()
        sign_up(other, "someone@example.com")
        seed(self.app, "demo@example.com")
        self.assertEqual(other.get('/api/assignments').get_json(), [])

    def test_seed_needs_an_existing_account(self):
        from seed_demo import seed
        with self.assertRaises(SystemExit):
            seed(self.app, "nobody@example.com")


if __name__ == '__main__':
    unittest.main()
