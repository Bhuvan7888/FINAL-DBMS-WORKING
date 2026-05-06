CREATE DATABASE IF NOT EXISTS smart_scheduler
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE smart_scheduler;

SET FOREIGN_KEY_CHECKS = 0;
DROP VIEW IF EXISTS v_doctor_performance;
DROP VIEW IF EXISTS v_daily_queue_status;
DROP TABLE IF EXISTS notifications;
DROP TABLE IF EXISTS delay_log;
DROP TABLE IF EXISTS queue_status;
DROP TABLE IF EXISTS doctor_availability;
DROP TABLE IF EXISTS consultations;
DROP TABLE IF EXISTS appointments;
DROP TABLE IF EXISTS doctors;
DROP TABLE IF EXISTS patients;
SET FOREIGN_KEY_CHECKS = 1;

CREATE TABLE patients (
  patient_id INT AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(100) NOT NULL,
  phone VARCHAR(20) NOT NULL UNIQUE,
  email VARCHAR(120) UNIQUE,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT chk_patient_name CHECK (CHAR_LENGTH(TRIM(name)) >= 2),
  CONSTRAINT chk_patient_phone CHECK (CHAR_LENGTH(TRIM(phone)) >= 7),
  CONSTRAINT chk_patient_email CHECK (email IS NULL OR INSTR(email, '@') > 1)
) ENGINE=InnoDB;

CREATE TABLE doctors (
  doctor_id INT AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(100) NOT NULL,
  specialization VARCHAR(100) NOT NULL,
  avg_consult_time INT NOT NULL DEFAULT 3,
  is_active TINYINT(1) NOT NULL DEFAULT 1,
  CONSTRAINT chk_avg_consult_time CHECK (avg_consult_time BETWEEN 1 AND 90),
  CONSTRAINT chk_doctor_active CHECK (is_active IN (0, 1))
) ENGINE=InnoDB;

CREATE TABLE appointments (
  appointment_id INT AUTO_INCREMENT PRIMARY KEY,
  patient_id INT NOT NULL,
  doctor_id INT NOT NULL,
  scheduled_time DATETIME NOT NULL,
  appointment_type VARCHAR(20) NOT NULL DEFAULT 'SCHEDULED',
  status VARCHAR(30) NOT NULL DEFAULT 'BOOKED',
  priority INT NOT NULL DEFAULT 1,
  check_in_time DATETIME,
  notes VARCHAR(500),
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_app_patient FOREIGN KEY (patient_id) REFERENCES patients(patient_id) ON DELETE CASCADE,
  CONSTRAINT fk_app_doctor FOREIGN KEY (doctor_id) REFERENCES doctors(doctor_id) ON DELETE CASCADE,
  CONSTRAINT chk_app_type CHECK (appointment_type IN ('SCHEDULED', 'WALK_IN', 'EMERGENCY')),
  CONSTRAINT chk_app_status CHECK (status IN ('BOOKED', 'CHECKED_IN', 'IN_CONSULTATION', 'COMPLETED', 'CANCELLED', 'NO_SHOW')),
  CONSTRAINT chk_app_priority CHECK (priority BETWEEN 0 AND 3),
  INDEX idx_app_active_slot (doctor_id, scheduled_time, appointment_type, status),
  INDEX idx_app_doctor_time (doctor_id, scheduled_time),
  INDEX idx_app_patient (patient_id),
  INDEX idx_app_checkin (check_in_time)
) ENGINE=InnoDB;

CREATE TABLE consultations (
  consultation_id INT AUTO_INCREMENT PRIMARY KEY,
  appointment_id INT NOT NULL UNIQUE,
  start_time DATETIME NOT NULL,
  end_time DATETIME,
  duration INT,
  CONSTRAINT fk_consult_app FOREIGN KEY (appointment_id) REFERENCES appointments(appointment_id) ON DELETE CASCADE,
  CONSTRAINT chk_consult_duration CHECK (duration IS NULL OR duration >= 1)
) ENGINE=InnoDB;

CREATE TABLE doctor_availability (
  availability_id INT AUTO_INCREMENT PRIMARY KEY,
  doctor_id INT NOT NULL,
  break_start_time DATETIME NOT NULL,
  break_duration INT NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'UNAVAILABLE',
  reason VARCHAR(250),
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_avail_doctor FOREIGN KEY (doctor_id) REFERENCES doctors(doctor_id) ON DELETE CASCADE,
  CONSTRAINT chk_break_duration CHECK (break_duration > 0),
  CONSTRAINT chk_avail_status CHECK (status IN ('AVAILABLE', 'UNAVAILABLE')),
  INDEX idx_avail_doctor_time (doctor_id, break_start_time)
) ENGINE=InnoDB;

CREATE TABLE queue_status (
  queue_id INT AUTO_INCREMENT PRIMARY KEY,
  appointment_id INT NOT NULL UNIQUE,
  queue_position INT NOT NULL,
  estimated_time DATETIME NOT NULL,
  last_updated DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_queue_app FOREIGN KEY (appointment_id) REFERENCES appointments(appointment_id) ON DELETE CASCADE,
  CONSTRAINT chk_queue_position CHECK (queue_position > 0),
  INDEX idx_queue_order (queue_position, estimated_time)
) ENGINE=InnoDB;

CREATE TABLE delay_log (
  delay_id INT AUTO_INCREMENT PRIMARY KEY,
  doctor_id INT NOT NULL,
  appointment_id INT,
  delay_minutes INT NOT NULL,
  message VARCHAR(500) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_delay_doctor FOREIGN KEY (doctor_id) REFERENCES doctors(doctor_id) ON DELETE CASCADE,
  CONSTRAINT fk_delay_app FOREIGN KEY (appointment_id) REFERENCES appointments(appointment_id) ON DELETE SET NULL,
  CONSTRAINT chk_delay_minutes CHECK (delay_minutes > 0),
  INDEX idx_delay_doctor (doctor_id, created_at)
) ENGINE=InnoDB;

CREATE TABLE notifications (
  notification_id INT AUTO_INCREMENT PRIMARY KEY,
  appointment_id INT NOT NULL,
  message VARCHAR(500) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  read_at DATETIME,
  CONSTRAINT fk_note_app FOREIGN KEY (appointment_id) REFERENCES appointments(appointment_id) ON DELETE CASCADE,
  INDEX idx_notifications_appointment (appointment_id, created_at)
) ENGINE=InnoDB;

CREATE VIEW v_daily_queue_status AS
SELECT
  a.appointment_id,
  p.name AS patient_name,
  d.name AS doctor_name,
  d.specialization,
  a.scheduled_time,
  a.appointment_type,
  a.status,
  q.queue_position,
  q.estimated_time
FROM appointments a
JOIN patients p ON p.patient_id = a.patient_id
JOIN doctors d ON d.doctor_id = a.doctor_id
LEFT JOIN queue_status q ON q.appointment_id = a.appointment_id;

CREATE VIEW v_doctor_performance AS
SELECT
  d.doctor_id,
  d.name,
  d.specialization,
  COUNT(a.appointment_id) AS total_appointments,
  SUM(CASE WHEN a.status = 'COMPLETED' THEN 1 ELSE 0 END) AS completed_appointments,
  ROUND(AVG(c.duration), 1) AS actual_avg_duration
FROM doctors d
LEFT JOIN appointments a ON a.doctor_id = d.doctor_id
LEFT JOIN consultations c ON c.appointment_id = a.appointment_id AND c.duration IS NOT NULL
GROUP BY d.doctor_id, d.name, d.specialization;

DELIMITER //

CREATE TRIGGER trg_before_appointment_validate
BEFORE INSERT ON appointments
FOR EACH ROW
BEGIN
  IF NEW.appointment_type = 'EMERGENCY' THEN
    SET NEW.priority = 0;
  ELSEIF NEW.appointment_type = 'SCHEDULED' THEN
    SET NEW.priority = 1;
  ELSEIF NEW.appointment_type = 'WALK_IN' THEN
    SET NEW.priority = 2;
  END IF;

  IF NEW.appointment_type = 'SCHEDULED'
     AND NEW.status IN ('BOOKED', 'CHECKED_IN', 'IN_CONSULTATION')
     AND EXISTS (
       SELECT 1
       FROM appointments
       WHERE doctor_id = NEW.doctor_id
         AND scheduled_time = NEW.scheduled_time
         AND appointment_type = 'SCHEDULED'
         AND status IN ('BOOKED', 'CHECKED_IN', 'IN_CONSULTATION')
     ) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Doctor already has an active scheduled appointment at this time.';
  END IF;
END//

CREATE TRIGGER trg_before_appointment_update_validate
BEFORE UPDATE ON appointments
FOR EACH ROW
BEGIN
  IF NEW.appointment_type = 'EMERGENCY' THEN
    SET NEW.priority = 0;
  ELSEIF NEW.appointment_type = 'SCHEDULED' THEN
    SET NEW.priority = 1;
  ELSEIF NEW.appointment_type = 'WALK_IN' THEN
    SET NEW.priority = 2;
  END IF;

  IF OLD.status = 'COMPLETED' AND NEW.status <> 'COMPLETED' THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Completed appointments cannot move back to another status.';
  END IF;

  IF OLD.status = 'CANCELLED' AND NEW.status NOT IN ('CANCELLED', 'BOOKED') THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Cancelled appointments can only remain cancelled or be rescheduled.';
  END IF;

  IF NEW.appointment_type = 'SCHEDULED'
     AND NEW.status IN ('BOOKED', 'CHECKED_IN', 'IN_CONSULTATION')
     AND EXISTS (
       SELECT 1
       FROM appointments
       WHERE appointment_id <> NEW.appointment_id
         AND doctor_id = NEW.doctor_id
         AND scheduled_time = NEW.scheduled_time
         AND appointment_type = 'SCHEDULED'
         AND status IN ('BOOKED', 'CHECKED_IN', 'IN_CONSULTATION')
     ) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Doctor already has an active scheduled appointment at this time.';
  END IF;
END//

CREATE TRIGGER trg_before_consultation_duration
BEFORE INSERT ON consultations
FOR EACH ROW
BEGIN
  IF NEW.end_time IS NOT NULL THEN
    SET NEW.duration = GREATEST(1, TIMESTAMPDIFF(MINUTE, NEW.start_time, NEW.end_time));
  END IF;
END//

CREATE TRIGGER trg_before_consultation_update_duration
BEFORE UPDATE ON consultations
FOR EACH ROW
BEGIN
  IF NEW.end_time IS NOT NULL THEN
    SET NEW.duration = GREATEST(1, TIMESTAMPDIFF(MINUTE, NEW.start_time, NEW.end_time));
  END IF;
END//

CREATE TRIGGER trg_after_consultation_notify
AFTER UPDATE ON consultations
FOR EACH ROW
BEGIN
  IF NEW.end_time IS NOT NULL AND OLD.end_time IS NULL THEN
    INSERT INTO notifications(appointment_id, message)
    VALUES (NEW.appointment_id, 'Consultation completed. Thank you for visiting.');
  END IF;
END//

CREATE TRIGGER trg_after_cancel_release
AFTER UPDATE ON appointments
FOR EACH ROW
BEGIN
  IF NEW.status = 'CANCELLED' AND OLD.status <> 'CANCELLED' THEN
    DELETE FROM queue_status WHERE appointment_id = NEW.appointment_id;
    INSERT INTO notifications(appointment_id, message)
    VALUES (NEW.appointment_id, 'Appointment cancelled and slot released for reuse.');
  END IF;
END//

CREATE TRIGGER trg_after_delay_notify
AFTER INSERT ON delay_log
FOR EACH ROW
BEGIN
  IF NEW.appointment_id IS NOT NULL THEN
    INSERT INTO notifications(appointment_id, message)
    VALUES (NEW.appointment_id, NEW.message);
  END IF;
END//

DELIMITER ;
