from datetime import datetime, timedelta

from pymysql.err import IntegrityError

from .database import all_rows, execute, insert, one

GRACE_MINUTES = 10
SLOT_STEP_MINUTES = 15
ACTIVE_STATUSES = ("BOOKED", "CHECKED_IN", "IN_CONSULTATION")


def now():
    return datetime.now().replace(second=0, microsecond=0)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M")


def parse_dt(value):
    if isinstance(value, datetime):
        return value.replace(second=0, microsecond=0)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "")[:16])
    except (TypeError, ValueError) as exc:
        raise ValueError("Use a valid date and time") from exc


def round_up_to_slot(dt, step_minutes=SLOT_STEP_MINUTES):
    rounded = dt.replace(second=0, microsecond=0)
    remainder = rounded.minute % step_minutes
    if remainder:
        rounded += timedelta(minutes=step_minutes - remainder)
    return rounded


def mark_no_shows(conn, doctor_id=None, day=None):
    filters = [
        "status = 'BOOKED'",
        "appointment_type = 'SCHEDULED'",
        "check_in_time IS NULL",
    ]
    params = []
    if doctor_id:
        filters.append("doctor_id = %s")
        params.append(doctor_id)
    if day:
        filters.append("DATE(scheduled_time) = DATE(%s)")
        params.append(day)

    rows = all_rows(
        conn,
        f"SELECT appointment_id, scheduled_time FROM appointments WHERE {' AND '.join(filters)}",
        params,
    )
    current = now()
    for row in rows:
        if current > parse_dt(row["scheduled_time"]) + timedelta(minutes=GRACE_MINUTES):
            execute(conn, "UPDATE appointments SET status = 'NO_SHOW' WHERE appointment_id = %s", (row["appointment_id"],))
            execute(conn, "DELETE FROM queue_status WHERE appointment_id = %s", (row["appointment_id"],))
            insert(
                conn,
                "INSERT INTO notifications(appointment_id, message) VALUES (%s, %s)",
                (row["appointment_id"], "Marked no-show after the grace period expired."),
            )


def shift_for_unavailability(conn, doctor_id, cursor_time, planned_minutes=0):
    rows = all_rows(
        conn,
        """SELECT break_start_time, break_duration
           FROM doctor_availability
           WHERE doctor_id = %s AND status = 'UNAVAILABLE'
           ORDER BY break_start_time""",
        (doctor_id,),
    )
    adjusted = cursor_time
    while True:
        moved = False
        planned_end = adjusted + timedelta(minutes=planned_minutes)
        for row in rows:
            start = parse_dt(row["break_start_time"])
            end = start + timedelta(minutes=int(row["break_duration"]))
            starts_inside_break = start <= adjusted < end
            overlaps_upcoming_break = planned_minutes and adjusted < start < planned_end
            if starts_inside_break or overlaps_upcoming_break:
                adjusted = end
                moved = True
                break
        if not moved:
            return adjusted


def recalc_queue(conn, doctor_id, day):
    mark_no_shows(conn, doctor_id, day)
    doctor = one(conn, "SELECT avg_consult_time FROM doctors WHERE doctor_id = %s", (doctor_id,))
    avg_minutes = int(doctor["avg_consult_time"]) if doctor else 12

    execute(
        conn,
        """DELETE qs
           FROM queue_status qs
           JOIN appointments a ON a.appointment_id = qs.appointment_id
           WHERE a.doctor_id = %s AND DATE(a.scheduled_time) = DATE(%s)""",
        (doctor_id, day),
    )

    rows = all_rows(
        conn,
        """SELECT *
           FROM appointments
           WHERE doctor_id = %s
             AND DATE(scheduled_time) = DATE(%s)
             AND status IN ('BOOKED', 'CHECKED_IN', 'IN_CONSULTATION')
           ORDER BY
             CASE
               WHEN status = 'IN_CONSULTATION' THEN 0
               WHEN appointment_type = 'EMERGENCY' THEN 1
               WHEN appointment_type = 'SCHEDULED' THEN 2
               ELSE 3
             END,
             CASE
               WHEN appointment_type = 'SCHEDULED' THEN scheduled_time
               ELSE COALESCE(check_in_time, scheduled_time)
             END,
             scheduled_time,
             appointment_id""",
        (doctor_id, day),
    )

    day_start = parse_dt(str(day)[:10] + "T00:00")
    cursor_time = max(now(), day_start)
    for position, row in enumerate(rows, start=1):
        scheduled = parse_dt(row["scheduled_time"])
        if row["appointment_type"] == "SCHEDULED":
            cursor_time = max(cursor_time, scheduled)
        if row["status"] == "IN_CONSULTATION":
            active = one(
                conn,
                "SELECT start_time FROM consultations WHERE appointment_id = %s AND end_time IS NULL",
                (row["appointment_id"],),
            )
            cursor_time = parse_dt(active["start_time"]) if active else cursor_time
        if row["status"] != "IN_CONSULTATION":
            cursor_time = shift_for_unavailability(conn, doctor_id, cursor_time, avg_minutes)

        insert(
            conn,
            """INSERT INTO queue_status(appointment_id, queue_position, estimated_time)
               VALUES (%s, %s, %s)""",
            (row["appointment_id"], position, cursor_time),
        )
        cursor_time += timedelta(minutes=avg_minutes)


def recalc_all(conn):
    execute(
        conn,
        """DELETE qs
           FROM queue_status qs
           JOIN appointments a ON a.appointment_id = qs.appointment_id
           WHERE a.status NOT IN ('BOOKED', 'CHECKED_IN', 'IN_CONSULTATION')""",
    )
    pairs = all_rows(
        conn,
        """SELECT DISTINCT doctor_id, DATE(scheduled_time) AS day
           FROM appointments
           WHERE status IN ('BOOKED', 'CHECKED_IN', 'IN_CONSULTATION')""",
    )
    for pair in pairs:
        recalc_queue(conn, pair["doctor_id"], pair["day"])


def recalc_for_appointment(conn, appointment_id):
    row = one(
        conn,
        "SELECT doctor_id, DATE(scheduled_time) AS day FROM appointments WHERE appointment_id = %s",
        (appointment_id,),
    )
    if row:
        recalc_queue(conn, row["doctor_id"], row["day"])


def next_available_slot(conn, doctor_id, requested_at, exclude_appointment_id=None):
    candidate = round_up_to_slot(requested_at)
    for _ in range(96):
        params = [doctor_id, candidate]
        extra = ""
        if exclude_appointment_id is not None:
            extra = "AND appointment_id <> %s"
            params.append(exclude_appointment_id)
        conflict = one(
            conn,
            f"""SELECT appointment_id
                FROM appointments
                WHERE doctor_id = %s
                  AND scheduled_time = %s
                  AND appointment_type = 'SCHEDULED'
                  AND status IN ('BOOKED', 'CHECKED_IN', 'IN_CONSULTATION')
                  {extra}""",
            params,
        )
        if not conflict:
            return candidate
        candidate += timedelta(minutes=SLOT_STEP_MINUTES)
    raise ValueError("No available scheduled slot found in the next 24 hours")


def create_patient(conn, payload):
    return insert(
        conn,
        "INSERT INTO patients(name, phone, email) VALUES (%s, %s, %s)",
        (payload.name.strip(), payload.phone.strip(), payload.email or None),
    )


def book_appointment(conn, payload):
    patient_id = int(payload.patient_id)
    doctor_id = int(payload.doctor_id)
    appointment_type = payload.appointment_type.upper()
    if appointment_type not in ("SCHEDULED", "WALK_IN", "EMERGENCY"):
        raise ValueError("Appointment type must be SCHEDULED, WALK_IN, or EMERGENCY")
    if not one(conn, "SELECT 1 FROM patients WHERE patient_id = %s", (patient_id,)):
        raise ValueError("Patient not found")
    if not one(conn, "SELECT 1 FROM doctors WHERE doctor_id = %s AND is_active = 1", (doctor_id,)):
        raise ValueError("Doctor not found or inactive")

    requested_time = parse_dt(payload.scheduled_time or iso(now()))
    arrival_time = now()
    scheduled_time = arrival_time
    if appointment_type == "SCHEDULED":
        scheduled_time = next_available_slot(conn, doctor_id, requested_time)

    priority = 0 if appointment_type == "EMERGENCY" else (2 if appointment_type == "WALK_IN" else 1)
    status = "CHECKED_IN" if appointment_type in ("WALK_IN", "EMERGENCY") else "BOOKED"
    check_in_time = arrival_time if appointment_type in ("WALK_IN", "EMERGENCY") else None

    try:
        appointment_id = insert(
            conn,
            """INSERT INTO appointments(
                 patient_id, doctor_id, scheduled_time, appointment_type,
                 status, priority, check_in_time, notes
               )
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (patient_id, doctor_id, scheduled_time, appointment_type, status, priority, check_in_time, payload.notes),
        )
    except IntegrityError as exc:
        raise ValueError("Schedule conflict: slot was taken. Please choose another slot.") from exc

    recalc_for_appointment(conn, appointment_id)
    return {
        "appointment_id": appointment_id,
        "requested_time": iso(requested_time),
        "scheduled_time": iso(scheduled_time),
        "adjusted": scheduled_time != requested_time,
    }


def process_checkin(conn, appointment_id):
    row = one(conn, "SELECT * FROM appointments WHERE appointment_id = %s FOR UPDATE", (appointment_id,))
    if not row:
        raise ValueError("Appointment not found")
    if row["status"] not in ("BOOKED", "NO_SHOW"):
        raise ValueError("Only booked or no-show appointments can be checked in")

    arrival = now()
    scheduled = parse_dt(row["scheduled_time"])
    if arrival <= scheduled + timedelta(minutes=GRACE_MINUTES) and row["status"] != "NO_SHOW":
        execute(
            conn,
            "UPDATE appointments SET status = 'CHECKED_IN', check_in_time = %s WHERE appointment_id = %s",
            (arrival, appointment_id),
        )
    else:
        execute(
            conn,
            """UPDATE appointments
               SET status = 'CHECKED_IN', appointment_type = 'WALK_IN', priority = 2, check_in_time = %s
               WHERE appointment_id = %s""",
            (arrival, appointment_id),
        )
        insert(
            conn,
            "INSERT INTO notifications(appointment_id, message) VALUES (%s, %s)",
            (appointment_id, "Late arrival converted to walk-in according to grace-period rules."),
        )
    recalc_for_appointment(conn, appointment_id)


def start_consultation(conn, appointment_id):
    row = one(conn, "SELECT doctor_id, status FROM appointments WHERE appointment_id = %s FOR UPDATE", (appointment_id,))
    if not row or row["status"] not in ("CHECKED_IN", "BOOKED"):
        raise ValueError("Appointment must be booked or checked in before consultation starts")
    active = one(
        conn,
        """SELECT a.appointment_id
           FROM appointments a
           JOIN consultations c ON c.appointment_id = a.appointment_id
           WHERE a.doctor_id = %s
             AND a.status = 'IN_CONSULTATION'
             AND c.end_time IS NULL""",
        (row["doctor_id"],),
    )
    if active:
        raise ValueError(f"Doctor already has appointment #{active['appointment_id']} in consultation")

    start = now()
    execute(
        conn,
        "UPDATE appointments SET status = 'IN_CONSULTATION', check_in_time = COALESCE(check_in_time, %s) WHERE appointment_id = %s",
        (start, appointment_id),
    )
    insert(
        conn,
        "INSERT INTO consultations(appointment_id, start_time) VALUES (%s, %s)",
        (appointment_id, start),
    )
    recalc_for_appointment(conn, appointment_id)


def finish_consultation(conn, appointment_id):
    row = one(
        conn,
        """SELECT c.consultation_id, c.start_time, a.doctor_id
           FROM consultations c
           JOIN appointments a ON a.appointment_id = c.appointment_id
           WHERE c.appointment_id = %s AND c.end_time IS NULL
           FOR UPDATE""",
        (appointment_id,),
    )
    if not row:
        raise ValueError("No active consultation found")

    end_time = now()
    duration = max(1, int((end_time - parse_dt(row["start_time"])).total_seconds() // 60))
    execute(
        conn,
        "UPDATE consultations SET end_time = %s, duration = %s WHERE consultation_id = %s",
        (end_time, duration, row["consultation_id"]),
    )
    execute(conn, "UPDATE appointments SET status = 'COMPLETED' WHERE appointment_id = %s", (appointment_id,))
    execute(conn, "DELETE FROM queue_status WHERE appointment_id = %s", (appointment_id,))

    avg = one(
        conn,
        """SELECT ROUND(AVG(duration)) AS avg_duration
           FROM (
             SELECT c.duration
             FROM consultations c
             JOIN appointments a ON a.appointment_id = c.appointment_id
             WHERE a.doctor_id = %s AND c.duration IS NOT NULL
             ORDER BY c.consultation_id DESC
             LIMIT 10
           ) recent""",
        (row["doctor_id"],),
    )
    if avg and avg["avg_duration"]:
        execute(
            conn,
            "UPDATE doctors SET avg_consult_time = %s WHERE doctor_id = %s",
            (int(avg["avg_duration"]), row["doctor_id"]),
        )
    recalc_queue(conn, row["doctor_id"], iso(end_time)[:10])


def cancel_appointment(conn, appointment_id):
    row = one(conn, "SELECT status FROM appointments WHERE appointment_id = %s FOR UPDATE", (appointment_id,))
    if not row:
        raise ValueError("Appointment not found")
    if row["status"] in ("COMPLETED", "IN_CONSULTATION"):
        raise ValueError("Completed or active consultations cannot be cancelled")
    execute(conn, "UPDATE appointments SET status = 'CANCELLED' WHERE appointment_id = %s", (appointment_id,))
    execute(conn, "DELETE FROM queue_status WHERE appointment_id = %s", (appointment_id,))
    recalc_for_appointment(conn, appointment_id)


def reschedule_appointment(conn, payload):
    row = one(
        conn,
        "SELECT doctor_id, status, scheduled_time FROM appointments WHERE appointment_id = %s FOR UPDATE",
        (payload.appointment_id,),
    )
    if not row:
        raise ValueError("Appointment not found")
    if row["status"] in ("COMPLETED", "IN_CONSULTATION"):
        raise ValueError("Completed or active consultations cannot be rescheduled")

    requested_time = parse_dt(payload.scheduled_time)
    new_time = next_available_slot(conn, row["doctor_id"], requested_time, payload.appointment_id)
    execute(
        conn,
        """UPDATE appointments
           SET scheduled_time = %s, status = 'BOOKED', appointment_type = 'SCHEDULED',
               priority = 1, check_in_time = NULL
           WHERE appointment_id = %s""",
        (new_time, payload.appointment_id),
    )
    recalc_queue(conn, row["doctor_id"], str(row["scheduled_time"])[:10])
    if iso(new_time)[:10] != str(row["scheduled_time"])[:10]:
        recalc_queue(conn, row["doctor_id"], iso(new_time)[:10])
    return {
        "ok": True,
        "appointment_id": payload.appointment_id,
        "requested_time": iso(requested_time),
        "scheduled_time": iso(new_time),
        "adjusted": new_time != requested_time,
    }


def add_unavailability(conn, payload):
    start = parse_dt(payload.break_start_time) if payload.break_start_time else now()
    reason = payload.reason or "Break / emergency"
    availability_id = insert(
        conn,
        """INSERT INTO doctor_availability(doctor_id, break_start_time, break_duration, status, reason)
           VALUES (%s, %s, %s, 'UNAVAILABLE', %s)""",
        (payload.doctor_id, start, payload.break_duration, reason),
    )
    impacted = all_rows(
        conn,
        """SELECT appointment_id
           FROM appointments
           WHERE doctor_id = %s
             AND status IN ('BOOKED', 'CHECKED_IN')
             AND scheduled_time >= %s""",
        (payload.doctor_id, start),
    )
    for row in impacted:
        insert(
            conn,
            "INSERT INTO notifications(appointment_id, message) VALUES (%s, %s)",
            (row["appointment_id"], f"Doctor unavailable for {payload.break_duration} minutes. Estimated time was recalculated."),
        )
    insert(
        conn,
        "INSERT INTO delay_log(doctor_id, delay_minutes, message) VALUES (%s, %s, %s)",
        (payload.doctor_id, payload.break_duration, reason),
    )
    recalc_queue(conn, payload.doctor_id, iso(start)[:10])
    return availability_id


def doctors_payload(conn):
    return all_rows(conn, "SELECT * FROM doctors ORDER BY name")


def patients_payload(conn):
    return all_rows(conn, "SELECT * FROM patients ORDER BY created_at DESC")


def queue_payload(conn, doctor_id=None):
    where = "(DATE(a.scheduled_time) = CURDATE() OR a.status IN ('BOOKED', 'CHECKED_IN', 'IN_CONSULTATION'))"
    params = []
    if doctor_id:
        where += " AND a.doctor_id = %s"
        params.append(doctor_id)
    items = all_rows(
        conn,
        f"""SELECT
              a.appointment_id,
              a.patient_id,
              a.doctor_id,
              a.scheduled_time,
              a.appointment_type,
              a.status,
              a.priority,
              a.check_in_time,
              a.notes,
              a.created_at,
              q.queue_position,
              q.estimated_time,
              p.name AS patient_name,
              p.phone,
              d.name AS doctor_name,
              d.specialization
            FROM appointments a
            JOIN patients p ON p.patient_id = a.patient_id
            JOIN doctors d ON d.doctor_id = a.doctor_id
            LEFT JOIN queue_status q ON q.appointment_id = a.appointment_id
            WHERE {where}
            ORDER BY a.status IN ('COMPLETED','CANCELLED','NO_SHOW'),
                     d.name,
                     q.queue_position IS NULL,
                     q.queue_position,
                     a.scheduled_time""",
        params,
    )
    notifications = all_rows(
        conn,
        """SELECT n.*, p.name AS patient_name
           FROM notifications n
           JOIN appointments a ON a.appointment_id = n.appointment_id
           JOIN patients p ON p.patient_id = a.patient_id
           ORDER BY n.created_at DESC
           LIMIT 8""",
    )
    return {"items": items, "notifications": notifications}


def appointments_payload(conn):
    return all_rows(
        conn,
        """SELECT a.appointment_id, p.name AS patient_name, d.name AS doctor_name, a.scheduled_time, a.status
           FROM appointments a
           JOIN patients p ON p.patient_id = a.patient_id
           JOIN doctors d ON d.doctor_id = a.doctor_id
           ORDER BY a.created_at DESC
           LIMIT 50""",
    )


def reports_payload(conn):
    stats = one(
        conn,
        """SELECT
             COUNT(*) AS total,
             COALESCE(SUM(status = 'BOOKED'), 0) AS booked,
             COALESCE(SUM(status = 'CHECKED_IN'), 0) AS checked_in,
             COALESCE(SUM(status = 'IN_CONSULTATION'), 0) AS in_consultation,
             COALESCE(SUM(status = 'COMPLETED'), 0) AS completed,
             COALESCE(SUM(status = 'CANCELLED'), 0) AS cancelled,
             COALESCE(SUM(status = 'NO_SHOW'), 0) AS no_show
           FROM appointments""",
    )
    high_volume = all_rows(
        conn,
        """SELECT d.name, COUNT(a.appointment_id) AS appointment_count
           FROM doctors d
           JOIN appointments a ON a.doctor_id = d.doctor_id
           GROUP BY d.doctor_id, d.name
           HAVING COUNT(a.appointment_id) >= 2
           ORDER BY appointment_count DESC""",
    )
    performance = all_rows(conn, "SELECT * FROM v_doctor_performance ORDER BY name")
    above_avg_wait = all_rows(
        conn,
        """WITH waits AS (
             SELECT p.name AS patient_name,
                    d.name AS doctor_name,
                    q.estimated_time,
                    a.scheduled_time,
                    TIMESTAMPDIFF(MINUTE, a.scheduled_time, q.estimated_time) AS delay_minutes
             FROM appointments a
             JOIN queue_status q ON q.appointment_id = a.appointment_id
             JOIN patients p ON p.patient_id = a.patient_id
             JOIN doctors d ON d.doctor_id = a.doctor_id
           )
           SELECT *
           FROM waits
           WHERE delay_minutes > (SELECT COALESCE(AVG(delay_minutes), 0) FROM waits)
           ORDER BY delay_minutes DESC
           LIMIT 6""",
    )
    return {
        "stats": stats,
        "highVolumeDoctors": high_volume,
        "performance": performance,
        "aboveAverageWait": above_avg_wait,
    }
