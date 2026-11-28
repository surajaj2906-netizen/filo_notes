DELETE FROM tokens WHERE purpose='reset' OR purpose LIKE 'device:%';
DELETE FROM reset_requests;
DROP TABLE IF EXISTS recovery_keys;
PRAGMA user_version=7;
