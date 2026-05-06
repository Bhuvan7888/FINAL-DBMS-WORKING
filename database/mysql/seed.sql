USE smart_scheduler;

INSERT INTO doctors(name, specialization, avg_consult_time) VALUES
  ('Dr. Asha Mehta', 'Cardiology', 3),
  ('Dr. Kabir Anand', 'Orthopedics', 4),
  ('Dr. Naina Rao', 'Dermatology', 3);

INSERT INTO patients(name, phone, email) VALUES
  ('Riya Sharma', '9876543210', 'riya@example.com'),
  ('Arjun Malhotra', '9876543211', 'arjun@example.com'),
  ('Meera Kapoor', '9876543212', 'meera@example.com'),
  ('Ishaan Verma', '9876543213', 'ishaan@example.com'),
  ('Tara Singh', '9876543214', 'tara@example.com');

SET @base = DATE_ADD(NOW(), INTERVAL 30 MINUTE);
SET @base = TIMESTAMP(DATE(@base), MAKETIME(HOUR(@base), FLOOR(MINUTE(@base) / 15) * 15, 0));

INSERT INTO appointments(patient_id, doctor_id, scheduled_time, appointment_type, status, notes) VALUES
  (1, 1, @base, 'SCHEDULED', 'BOOKED', 'Seed booking'),
  (2, 1, DATE_ADD(@base, INTERVAL 15 MINUTE), 'SCHEDULED', 'BOOKED', 'Seed booking'),
  (3, 1, DATE_ADD(@base, INTERVAL 30 MINUTE), 'SCHEDULED', 'BOOKED', 'Seed booking'),
  (4, 2, DATE_ADD(@base, INTERVAL 15 MINUTE), 'SCHEDULED', 'BOOKED', 'Seed booking'),
  (5, 3, DATE_ADD(@base, INTERVAL 30 MINUTE), 'SCHEDULED', 'BOOKED', 'Seed booking');

INSERT INTO queue_status(appointment_id, queue_position, estimated_time)
SELECT appointment_id, queue_position, scheduled_time
FROM (
  SELECT
    appointment_id,
    scheduled_time,
    ROW_NUMBER() OVER (PARTITION BY doctor_id ORDER BY scheduled_time, appointment_id) AS queue_position
  FROM appointments
  WHERE status IN ('BOOKED', 'CHECKED_IN', 'IN_CONSULTATION')
) ranked;
