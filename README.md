# SeniorSync

SeniorSync is a student assignment dashboard built with Flask, vanilla HTML/CSS/JavaScript, and a SQL database: SQLite on your own computer, Supabase (PostgreSQL) once it's deployed.

## Features

- Student accounts: sign up, log in, log out. Each student only sees their own assignments.
- Add assignments with a course, due date, and optional notes.
- Edit or delete any assignment.
- Assignments sorted by due date, with overdue and due-soon items highlighted.
- Check off finished work, filter by course, and hide completed items.
- Summary counts: total, due in 3 days, overdue, completed.

## Run it on your Mac

First-time setup (run from the `SeniorSync` folder):

```bash
python3 -m venv .venv
source .venv/bin/activate       # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Start the app:

```bash
python app.py
```

Open <http://127.0.0.1:5001>, click **Sign up**, and make an account. Press `Ctrl+C` in the terminal to stop the server. Next time, you only need to `cd` into the folder, run `source .venv/bin/activate`, and start the app.

**Why port 5001?** On macOS, the AirPlay Receiver already uses port 5000. Use `127.0.0.1` rather than `localhost` in the address bar.

Locally, the database is created automatically in `instance/seniorsync.sqlite3` and is ignored by git. If you have a database from the version before accounts existed, the app will tell you to delete it.

Run tests with `python -m unittest discover -s tests -v`.

## Optional demo data

`seed_demo.py` adds eight sample assignments (overdue, due soon, upcoming and completed) to **one account**. Sign up in the app first, then:

```bash
SENIORSYNC_DB=instance/demo.sqlite3 python seed_demo.py you@example.com
SENIORSYNC_DB=instance/demo.sqlite3 python app.py
```

It only adds rows to that account, never deletes or changes anything, and skips samples it already added. Leave off the `SENIORSYNC_DB=...` part to use your normal database.

## Deploy it to a public URL (Supabase + Render)

### 1. Create the Supabase database

1. Sign up at [supabase.com](https://supabase.com) and create a new project. Save the **database password** you choose.
2. Click **Connect** at the top of the project. Copy the **Session pooler** connection string (it contains `pooler.supabase.com:5432`). Render can't use the "direct connection" one.
3. Replace `[YOUR-PASSWORD]` in it with your database password.

You don't need to create any tables: SeniorSync creates them the first time it starts.

### 2. Put the code on GitHub

Commit and push your changes with GitHub Desktop (or `git push`). Render deploys from the `main` branch by default.

### 3. Deploy on Render

1. Sign up at [render.com](https://render.com) with your GitHub account.
2. Click **New > Blueprint**, and pick the SeniorSync repository. Render reads `render.yaml`.
3. When it asks for `DATABASE_URL`, paste your Supabase connection string. `SECRET_KEY` is generated for you.
4. Click **Deploy**. After a few minutes you get a public `https://...onrender.com` link.

Free Render apps go to sleep after 15 minutes without visitors, so the first visit after a break can take up to a minute to load.

## API

| Request | Purpose |
| --- | --- |
| `POST /api/signup` | Create an account (`email`, `password`) and log in |
| `POST /api/login` | Log in |
| `POST /api/logout` | Log out |
| `GET /api/me` | Who is logged in |
| `GET /api/assignments` | Your assignments with calculated urgency |
| `POST /api/assignments` | Add an assignment |
| `PATCH /api/assignments/<id>` | Edit `title`, `course`, `due_date`, `notes`, and/or `completed` |
| `DELETE /api/assignments/<id>` | Delete an assignment |
| `GET /api/summary` | Total, completed, overdue and due-soon counts |

## Security notes

- Passwords are hashed (never stored as plain text) with Werkzeug's password hashing.
- Every assignment query is filtered by the logged-in user's id, so students can't read or change each other's work, even by guessing ids (covered by tests).
- Login cookies are HTTP-only, `SameSite=Lax`, and HTTPS-only in production. All changes must be sent as JSON, which blocks forged cross-site form posts.
- On Supabase, Row Level Security is turned on for every table with no policies, so Supabase's public web API can't read the data. Only the Flask app's own database connection can.
- Not included yet: password reset, email verification, and limits on repeated login attempts.
