USE smart_scheduler;

DROP FUNCTION IF EXISTS calc_avg_duration;
DROP FUNCTION IF EXISTS check_grace;
DROP FUNCTION IF EXISTS get_wait_time;
DROP FUNCTION IF EXISTS next_slot;
DROP PROCEDURE IF EXISTS recalc_queue;
DROP PROCEDURE IF EXISTS book_appointment;
DROP PROCEDURE IF EXISTS process_checkin;
DROP PROCEDURE IF EXISTS notify_patients;

DELIMITER //

CREATE FUNCTION calc_avg_duration(p_doctor_id INT)
RETURNS INT
READS SQL DATA
BEGIN
  DECLARE v_avg INT;

  SELECT ROUND(AVG(duration))
  INTO v_avg
  FROM (
    SELECT c.duration
    FROM consultations c
    JOIN appointments a ON a.appointment_id = c.appointment_id
    WHERE a.doctor_id = p_doctor_id
      AND c.duration IS NOT NULL
    ORDER BY c.consultation_id DESC
    LIMIT 10
  ) recent;

  RETURN COALESCE(v_avg, 3);
END//

CREATE FUNCTION check_grace(p_appointment_id INT, p_arrival_time DATETIME)
RETURNS VARCHAR(20)
READS SQL DATA
BEGIN
  DECLARE v_scheduled DATETIME;

  SELECT scheduled_time
  INTO v_scheduled
  FROM appointments
  WHERE appointment_id = p_appointment_id;

  IF p_arrival_time <= DATE_ADD(v_scheduled, INTERVAL 10 MINUTE) THEN
    RETURN 'WITHIN_GRACE';
  END IF;

  RETURN 'LATE';
END//

CREATE FUNCTION get_wait_time(p_appointment_id INT)
RETURNS INT
READS SQL DATA
BEGIN
  DECLARE v_eta DATETIME;

  SELECT estimated_time
  INTO v_eta
  FROM queue_status
  WHERE appointment_id = p_appointment_id;

  RETURN GREATEST(0, TIMESTAMPDIFF(MINUTE, NOW(), v_eta));
END//

CREATE FUNCTION next_slot(
  p_doctor_id INT,
  p_from_time DATETIME,
  p_ignore_appointment_id INT
)
RETURNS DATETIME
READS SQL DATA
BEGIN
  DECLARE v_slot DATETIME;
  DECLARE v_count INT DEFAULT 1;
  DECLARE v_attempts INT DEFAULT 0;

  SET v_slot = DATE_ADD(
    DATE_FORMAT(p_from_time, '%Y-%m-%d %H:00:00'),
    INTERVAL CEIL(MINUTE(p_from_time) / 15) * 15 MINUTE
  );

  WHILE v_count > 0 AND v_attempts < 96 DO
    SELECT COUNT(*)
    INTO v_count
    FROM appointments
    WHERE doctor_id = p_doctor_id
      AND scheduled_time = v_slot
      AND appointment_type = 'SCHEDULED'
      AND status IN ('BOOKED', 'CHECKED_IN', 'IN_CONSULTATION')
      AND (p_ignore_appointment_id IS NULL OR appointment_id <> p_ignore_appointment_id);

    IF v_count = 0 THEN
      RETURN v_slot;
    END IF;

    SET v_slot = DATE_ADD(v_slot, INTERVAL 15 MINUTE);
    SET v_attempts = v_attempts + 1;
  END WHILE;

  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'No available scheduled slot found in the next 24 hours.';
  RETURN v_slot;
END//

CREATE PROCEDURE recalc_queue(IN p_doctor_id INT, IN p_day DATE)
BEGIN
  DECLARE done BOOL DEFAULT FALSE;
  DECLARE v_appointment_id INT;
  DECLARE v_scheduled DATETIME;
  DECLARE v_type VARCHAR(20);
  DECLARE v_status VARCHAR(30);
  DECLARE v_position INT DEFAULT 0;
  DECLARE v_cursor_time DATETIME;
  DECLARE v_avg INT DEFAULT calc_avg_duration(p_doctor_id);
  DECLARE v_break_end DATETIME;

  DECLARE c_queue CURSOR FOR
    SELECT appointment_id, scheduled_time, appointment_type, status
    FROM appointments
    WHERE doctor_id = p_doctor_id
      AND DATE(scheduled_time) = p_day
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
      appointment_id;

  DECLARE CONTINUE HANDLER FOR NOT FOUND SET done = TRUE;

  DELETE qs
  FROM queue_status qs
  JOIN appointments a ON a.appointment_id = qs.appointment_id
  WHERE a.doctor_id = p_doctor_id
    AND DATE(a.scheduled_time) = p_day;

  SET v_cursor_time = GREATEST(NOW(), TIMESTAMP(p_day, '00:00:00'));

  OPEN c_queue;
  queue_loop: LOOP
    FETCH c_queue INTO v_appointment_id, v_scheduled, v_type, v_status;
    IF done THEN
      LEAVE queue_loop;
    END IF;

    SET v_position = v_position + 1;

    IF v_type = 'SCHEDULED' THEN
      SET v_cursor_time = GREATEST(v_cursor_time, v_scheduled);
    END IF;

    SELECT MAX(DATE_ADD(break_start_time, INTERVAL break_duration MINUTE))
    INTO v_break_end
    FROM doctor_availability
    WHERE doctor_id = p_doctor_id
      AND status = 'UNAVAILABLE'
      AND v_cursor_time BETWEEN break_start_time AND DATE_ADD(break_start_time, INTERVAL break_duration MINUTE);

    IF v_break_end IS NOT NULL THEN
      SET v_cursor_time = v_break_end;
    END IF;

    INSERT INTO queue_status(appointment_id, queue_position, estimated_time)
    VALUES (v_appointment_id, v_position, v_cursor_time);

    SET v_cursor_time = DATE_ADD(v_cursor_time, INTERVAL v_avg MINUTE);
  END LOOP;
  CLOSE c_queue;
END//

CREATE PROCEDURE book_appointment(
  IN p_patient_id INT,
  IN p_doctor_id INT,
  IN p_scheduled_time DATETIME,
  IN p_appointment_type VARCHAR(20),
  IN p_notes VARCHAR(500),
  OUT p_appointment_id INT
)
BEGIN
  DECLARE v_type VARCHAR(20);
  DECLARE v_status VARCHAR(30) DEFAULT 'BOOKED';
  DECLARE v_checkin DATETIME DEFAULT NULL;
  DECLARE v_scheduled DATETIME;

  SET v_type = UPPER(p_appointment_type);
  SET v_scheduled = p_scheduled_time;

  START TRANSACTION;

  IF v_type = 'EMERGENCY' OR v_type = 'WALK_IN' THEN
    SET v_status = 'CHECKED_IN';
    SET v_checkin = NOW();
    SET v_scheduled = NOW();
  ELSE
    SET v_scheduled = next_slot(p_doctor_id, p_scheduled_time, NULL);
  END IF;

  INSERT INTO appointments(patient_id, doctor_id, scheduled_time, appointment_type, status, check_in_time, notes)
  VALUES (p_patient_id, p_doctor_id, v_scheduled, v_type, v_status, v_checkin, p_notes);

  SET p_appointment_id = LAST_INSERT_ID();
  CALL recalc_queue(p_doctor_id, DATE(v_scheduled));
  COMMIT;
END//

CREATE PROCEDURE process_checkin(IN p_appointment_id INT, IN p_arrival_time DATETIME)
BEGIN
  DECLARE v_doctor_id INT;
  DECLARE v_day DATE;

  START TRANSACTION;

  SELECT doctor_id, DATE(scheduled_time)
  INTO v_doctor_id, v_day
  FROM appointments
  WHERE appointment_id = p_appointment_id
  FOR UPDATE;

  IF check_grace(p_appointment_id, p_arrival_time) = 'WITHIN_GRACE' THEN
    UPDATE appointments
    SET status = 'CHECKED_IN', check_in_time = p_arrival_time
    WHERE appointment_id = p_appointment_id;
  ELSE
    UPDATE appointments
    SET status = 'CHECKED_IN',
        appointment_type = 'WALK_IN',
        check_in_time = p_arrival_time
    WHERE appointment_id = p_appointment_id;

    INSERT INTO notifications(appointment_id, message)
    VALUES (p_appointment_id, 'Late arrival converted to walk-in after grace period.');
  END IF;

  CALL recalc_queue(v_doctor_id, v_day);
  COMMIT;
END//

CREATE PROCEDURE notify_patients(IN p_doctor_id INT, IN p_day DATE, IN p_message VARCHAR(500))
BEGIN
  INSERT INTO notifications(appointment_id, message)
  SELECT appointment_id, p_message
  FROM appointments
  WHERE doctor_id = p_doctor_id
    AND DATE(scheduled_time) = p_day
    AND status IN ('BOOKED', 'CHECKED_IN');
END//

DELIMITER ;
