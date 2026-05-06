from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pymysql.err import IntegrityError, OperationalError

from .database import db_session
from .schemas import (
    AppointmentAction,
    AppointmentCreate,
    AvailabilityCreate,
    PatientCreate,
    RescheduleRequest,
)
from .scheduler import (
    add_unavailability,
    appointments_payload,
    book_appointment,
    cancel_appointment,
    create_patient,
    doctors_payload,
    finish_consultation,
    patients_payload,
    queue_payload,
    recalc_all,
    reports_payload,
    reschedule_appointment,
    start_consultation,
    process_checkin,
)
from .settings import FRONTEND_DIST, settings


app = FastAPI(
    title="Smart Appointment and Dynamic Scheduling API",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def api_error(exc):
    if isinstance(exc, OperationalError):
        return HTTPException(
            status_code=503,
            detail="MySQL is unavailable. Start MySQL and load database/mysql/schema.sql plus database/mysql/seed.sql.",
        )
    if isinstance(exc, IntegrityError):
        return HTTPException(status_code=409, detail=f"Database constraint failed: {exc.args[-1]}")
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


@app.get("/api/health")
def health():
    try:
        with db_session() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 AS ok")
                cur.fetchone()
        return {"ok": True, "database": settings.mysql_database}
    except Exception as exc:
        raise api_error(exc) from exc


@app.get("/api/bootstrap")
def bootstrap():
    try:
        with db_session() as conn:
            recalc_all(conn)
            return {
                "doctors": doctors_payload(conn),
                "patients": patients_payload(conn),
                "queue": queue_payload(conn),
                "reports": reports_payload(conn),
            }
    except Exception as exc:
        raise api_error(exc) from exc


@app.get("/api/queue")
def get_queue(doctor_id: int | None = Query(default=None)):
    try:
        with db_session() as conn:
            recalc_all(conn)
            return queue_payload(conn, doctor_id)
    except Exception as exc:
        raise api_error(exc) from exc


@app.get("/api/reports")
def get_reports():
    try:
        with db_session() as conn:
            recalc_all(conn)
            return reports_payload(conn)
    except Exception as exc:
        raise api_error(exc) from exc


@app.get("/api/appointments")
def get_appointments():
    try:
        with db_session() as conn:
            return appointments_payload(conn)
    except Exception as exc:
        raise api_error(exc) from exc


@app.post("/api/patients")
def post_patient(payload: PatientCreate):
    try:
        with db_session() as conn:
            patient_id = create_patient(conn, payload)
            return {"patient_id": patient_id}
    except Exception as exc:
        raise api_error(exc) from exc


@app.post("/api/appointments")
def post_appointment(payload: AppointmentCreate):
    try:
        with db_session() as conn:
            appointment = book_appointment(conn, payload)
            return {**appointment, "queue": queue_payload(conn)}
    except Exception as exc:
        raise api_error(exc) from exc


@app.post("/api/checkin")
def post_checkin(payload: AppointmentAction):
    try:
        with db_session() as conn:
            process_checkin(conn, payload.appointment_id)
            return {"ok": True, "queue": queue_payload(conn)}
    except Exception as exc:
        raise api_error(exc) from exc


@app.post("/api/consultations/start")
def post_start_consultation(payload: AppointmentAction):
    try:
        with db_session() as conn:
            start_consultation(conn, payload.appointment_id)
            return {"ok": True, "queue": queue_payload(conn)}
    except Exception as exc:
        raise api_error(exc) from exc


@app.post("/api/consultations/finish")
def post_finish_consultation(payload: AppointmentAction):
    try:
        with db_session() as conn:
            finish_consultation(conn, payload.appointment_id)
            return {"ok": True, "queue": queue_payload(conn), "reports": reports_payload(conn)}
    except Exception as exc:
        raise api_error(exc) from exc


@app.post("/api/appointments/cancel")
def post_cancel(payload: AppointmentAction):
    try:
        with db_session() as conn:
            cancel_appointment(conn, payload.appointment_id)
            return {"ok": True, "queue": queue_payload(conn)}
    except Exception as exc:
        raise api_error(exc) from exc


@app.post("/api/appointments/reschedule")
def post_reschedule(payload: RescheduleRequest):
    try:
        with db_session() as conn:
            result = reschedule_appointment(conn, payload)
            return {**result, "queue": queue_payload(conn)}
    except Exception as exc:
        raise api_error(exc) from exc


@app.post("/api/availability")
def post_availability(payload: AvailabilityCreate):
    try:
        with db_session() as conn:
            availability_id = add_unavailability(conn, payload)
            return {"availability_id": availability_id, "queue": queue_payload(conn)}
    except Exception as exc:
        raise api_error(exc) from exc


assets_dir = FRONTEND_DIST / "assets"
if assets_dir.exists():
    app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def serve_frontend(path: str):
    requested = FRONTEND_DIST / path
    if path and requested.exists() and requested.is_file():
        return FileResponse(requested)
    index = FRONTEND_DIST / "index.html"
    if index.exists():
        return FileResponse(index)
    raise HTTPException(
        status_code=404,
        detail="Frontend build not found. Run `npm install && npm run build` inside the frontend folder.",
    )
