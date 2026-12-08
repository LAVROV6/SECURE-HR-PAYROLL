-- Step 2 of the MySQL setup. Run as the MySQL administrator AFTER `alembic upgrade head` created the tables.
-- Least privilege for the application account 'hr_app':
--   * SELECT/INSERT/UPDATE only on the tables it needs; no CREATE/ALTER/DROP, no GRANT;
--   * DELETE only where the application really deletes rows;
--   * audit_log: SELECT and INSERT only -> the application cannot alter or erase audit history.

GRANT SELECT ON hrdb.alembic_version TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.users TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.roles TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.permissions TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE, DELETE ON hrdb.role_permissions TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.user_public_keys TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE, DELETE ON hrdb.request_nonces TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.refresh_tokens TO 'hr_app'@'localhost';
GRANT SELECT, INSERT ON hrdb.audit_log TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.departments TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.employees TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.employment_contracts TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.employee_salary_rates TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE, DELETE ON hrdb.pay_items TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.payment_runs TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.payroll_records TO 'hr_app'@'localhost';
-- Tables added by migrations 0002-0010
GRANT SELECT, INSERT, UPDATE ON hrdb.payroll_record_items TO 'hr_app'@'localhost';
-- approval_events is approval history: insert-only, like audit_log
GRANT SELECT, INSERT ON hrdb.approval_events TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.system_settings TO 'hr_app'@'localhost';
-- DELETE: cancelling approved leave removes the ON_LEAVE rows the system generated
GRANT SELECT, INSERT, UPDATE, DELETE ON hrdb.attendance_records TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.leave_types TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.leave_allocations TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.leave_requests TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.employment_events TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.lifecycle_tasks TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.payments TO 'hr_app'@'localhost';
GRANT SELECT, INSERT, UPDATE ON hrdb.department_budgets TO 'hr_app'@'localhost';
-- migration 0012: forgot-password requests (no DELETE: rows are the reset history)
GRANT SELECT, INSERT, UPDATE ON hrdb.password_reset_requests TO 'hr_app'@'localhost';
-- migration 0013: two-factor recovery codes (DELETE: codes are replaced at re-enrolment and on an admin 2FA reset)
GRANT SELECT, INSERT, UPDATE, DELETE ON hrdb.mfa_recovery_codes TO 'hr_app'@'localhost';

-- Append-only audit log, enforced by the database itself (defence in depth: even an account that
-- had UPDATE/DELETE rights could not change history through normal SQL).
DROP TRIGGER IF EXISTS hrdb.audit_no_update;
DROP TRIGGER IF EXISTS hrdb.audit_no_delete;
CREATE TRIGGER hrdb.audit_no_update BEFORE UPDATE ON hrdb.audit_log
  FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'audit_log is append-only';
CREATE TRIGGER hrdb.audit_no_delete BEFORE DELETE ON hrdb.audit_log
  FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'audit_log is append-only';
FLUSH PRIVILEGES;
