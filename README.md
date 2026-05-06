# Smart Appointment and Dynamic Scheduling System

A DBMS project for hospital and clinic appointment management. It supports patient registration, doctor-wise appointment booking, walk-ins, emergency priority, live queue positions, no-shows, grace-period check-ins, doctor unavailability, cancellation, rescheduling, consultation tracking, notifications, and reporting.

## Tech Stack

- Frontend: React + Vite
- Backend: FastAPI
- DBMS: MySQL
- DBMS submission artifact: Oracle PL/SQL script

## Project Structure

```text
frontend/                         React + Vite dashboard
  src/                            UI source code
  package.json                    Frontend scripts and dependencies
  vite.config.js                  Vite dev server and /api proxy

backend/                          FastAPI service
  app/main.py                     API routes and static frontend serving
  app/scheduler.py                Scheduling, queue, and workflow logic
  app/database.py                 MySQL connection helpers
  app/schemas.py                  Request validation models
  app/settings.py                 Environment-based configuration
  requirements.txt                Python dependencies
  .env.example                    MySQL environment template

database/
  mysql/schema.sql                MySQL tables, constraints, indexes, views, triggers
  mysql/seed.sql                  Demo doctors, patients, appointments, queue rows
  mysql/routines.sql              MySQL stored functions and procedures
  plsql/oracle_plsql_project.sql  Oracle PL/SQL submission script
sql/oracle_plsql_project.sql      Compatibility copy of the Oracle PL/SQL script
```

Generated folders such as `frontend/node_modules/`, `frontend/dist/`, `backend/.venv/`, `__pycache__/`, local database files, and zip files are ignored.

## 1. Create The MySQL Database

Start MySQL, then run these from the project root:

```bash
mysql -u root -p < database/mysql/schema.sql
mysql -u root -p < database/mysql/seed.sql
mysql -u root -p < database/mysql/routines.sql
```

If your MySQL user is not `root`, replace `root` with your username.

## 2. Configure The Backend

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `backend/.env` if your MySQL password, host, port, user, or database name differs:

```text
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_USER=root
MYSQL_PASSWORD=your_mysql_password
MYSQL_DATABASE=smart_scheduler
```

Run FastAPI:

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Health check:

```text
http://127.0.0.1:8000/api/health
```

## 3. Run The Frontend In Development

Use a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open:

```text
http://127.0.0.1:5173
```

Vite proxies `/api` calls to FastAPI on `http://127.0.0.1:8000`.

## 4. Production-Style Run

Build the frontend:

```bash
cd frontend
npm install
npm run build
```

Then run FastAPI:

```bash
cd ../backend
source .venv/bin/activate
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open:

```text
http://127.0.0.1:8000
```

FastAPI serves `frontend/dist/` when the build exists.

## Main API Routes

- `GET /api/health`
- `GET /api/bootstrap`
- `GET /api/queue`
- `GET /api/reports`
- `GET /api/appointments`
- `POST /api/patients`
- `POST /api/appointments`
- `POST /api/checkin`
- `POST /api/consultations/start`
- `POST /api/consultations/finish`
- `POST /api/appointments/cancel`
- `POST /api/appointments/reschedule`
- `POST /api/availability`

## Database Features

The MySQL implementation includes:

- Normalized tables for patients, doctors, appointments, consultations, doctor availability, queue status, delay logs, and notifications
- Primary keys, foreign keys, unique constraints, check constraints, cascade rules, and indexes
- Generated-column unique key to prevent active scheduled double-booking
- Views for daily queue status and doctor performance
- Triggers for priority validation, status validation, consultation duration, completion notifications, cancellation slot release, and delay notification
- Stored functions and procedures for average duration, grace-period checks, next-slot search, wait time calculation, queue recalculation, booking, check-in, and notifications

## Oracle PL/SQL Submission

The Oracle PL/SQL version is kept here:

```text
database/plsql/oracle_plsql_project.sql
```

Run it in Oracle SQL Developer or SQL*Plus:

```sql
@database/plsql/oracle_plsql_project.sql
```

If your submission checklist still points to the old project layout, the same script is also available at:

```sql
@sql/oracle_plsql_project.sql
```

## Validation Commands

```bash
cd backend
python3 -m compileall app

cd ../frontend
npm install
npm run build
```

## Package For Submission

Run from the project root:

```bash
zip -r smart-appointment-dynamic-scheduling-system.zip . \
  -x "frontend/node_modules/*" "frontend/dist/*" "backend/.venv/*" "__pycache__/*" "*/__pycache__/*" "*.DS_Store" "*.zip"
```
