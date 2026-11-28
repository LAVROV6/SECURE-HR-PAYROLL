-- Step 1 of the MySQL setup. Run as the MySQL administrator (on Ubuntu: `sudo mysql`).
-- Normally executed by deploy/setup_mysql.sh, which substitutes the three random passwords.
-- The backend runs on the SAME computer as MySQL, so every account is restricted to 'localhost'
-- (Unix-socket connections only): the database is never reachable over the network.

CREATE DATABASE IF NOT EXISTS hrdb CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS hrdb_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;

-- Schema owner: used ONLY to run Alembic migrations (CREATE / ALTER / DROP / INDEX / REFERENCES).
CREATE USER IF NOT EXISTS 'hr_migrator'@'localhost' IDENTIFIED BY '@MIGRATOR_PW@';
ALTER USER 'hr_migrator'@'localhost' IDENTIFIED BY '@MIGRATOR_PW@';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, DROP, INDEX, REFERENCES ON hrdb.* TO 'hr_migrator'@'localhost';

-- Application account: data access only. Table-level grants are added in step 2 (after the tables exist).
CREATE USER IF NOT EXISTS 'hr_app'@'localhost' IDENTIFIED BY '@APP_PW@';
ALTER USER 'hr_app'@'localhost' IDENTIFIED BY '@APP_PW@';

-- Automated test account: full rights on the separate hrdb_test database only (never on hrdb).
CREATE USER IF NOT EXISTS 'hr_test'@'localhost' IDENTIFIED BY '@TEST_PW@';
ALTER USER 'hr_test'@'localhost' IDENTIFIED BY '@TEST_PW@';
GRANT ALL PRIVILEGES ON hrdb_test.* TO 'hr_test'@'localhost';

-- Hardening that is safe on a fresh Ubuntu install (no effect if already done).
DROP USER IF EXISTS ''@'localhost';
DROP DATABASE IF EXISTS test;
FLUSH PRIVILEGES;
