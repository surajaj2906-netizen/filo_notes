UPDATE users SET verified=1 WHERE role='student' AND verified=0;
DELETE FROM tokens WHERE purpose IN ('otp','verify');
PRAGMA user_version=3;
