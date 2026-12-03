-- Professor accounts for the username and password sign-in (controller/prof_accounts.py, docs/professor-accounts.md).
-- Usernames are unique without regard to case (ASCII letters, digits, dot, dash, underscore; checked in Python).
-- PasswordHash holds "scrypt$<n>$<r>$<p>$<salt base64>$<key base64>": the parameters travel with the hash.
-- PasswordVersion goes up on every password change and every disable, which ends the sign-ins made before it.
-- IsTest marks a public test credential (the seeded Duke account); sfctl status warns while one is enabled.
-- FailedAttempts, LockedUntil, LockoutCount and LastFailedAt (Unix seconds) are the per-account sign-in throttle.
-- InstructorID optionally links the account to the teaching record in Instructor_T.
-- IF NOT EXISTS: the edge and the gateway may both apply this file on a new box at nearly the same moment.
CREATE TABLE IF NOT EXISTS ProfessorAccount_T
    (AccountID          INTEGER     NOT NULL,
     Username           TEXT        NOT NULL COLLATE NOCASE,
     DisplayName        TEXT        NOT NULL,
     PasswordHash       TEXT        NOT NULL,
     PasswordVersion    INTEGER     NOT NULL DEFAULT 1 CHECK (PasswordVersion >= 1),
     IsTest             INTEGER     NOT NULL DEFAULT 0 CHECK (IsTest IN (0, 1)),
     CreatedAt          TEXT        NOT NULL,
     DisabledAt         TEXT,
     FailedAttempts     INTEGER     NOT NULL DEFAULT 0 CHECK (FailedAttempts >= 0),
     LockedUntil        REAL,
     LockoutCount       INTEGER     NOT NULL DEFAULT 0 CHECK (LockoutCount >= 0),
     LastFailedAt       REAL,
     InstructorID       INTEGER,
CONSTRAINT ProfessorAccount_PK PRIMARY KEY (AccountID),
CONSTRAINT ProfessorAccount_FK1 FOREIGN KEY (InstructorID) REFERENCES Instructor_T (InstructorID) ON DELETE SET NULL);

CREATE UNIQUE INDEX IF NOT EXISTS ProfessorAccount_Username_UQ ON ProfessorAccount_T (Username COLLATE NOCASE);

-- One-time facts about the accounts table: test_account_seeded (the Duke test account was created once and is
-- never created again) and legacy_owner (the account that owns records saved before accounts existed).
CREATE TABLE IF NOT EXISTS ProfessorAccountMeta_T
    (MetaKey            TEXT        NOT NULL,
     MetaValue          TEXT        NOT NULL,
CONSTRAINT ProfessorAccountMeta_PK PRIMARY KEY (MetaKey));
