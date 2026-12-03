-- SprintForge database, migration 001: the To-Be schema from the team's logical ERD.
--
-- Conventions, following Hoffer, Ramesh and Topi, Modern Database Management 13th ed., Figure 4-6:
--   table names end in _T; every primary and foreign key is a named constraint (Table_PK, Table_FKn).
-- SQLite specifics:
--   - Dates and times are TEXT in ISO 8601, UTC (e.g. 2026-11-05T18:30:00+00:00), matching interview.py.
--   - Durations and time limits are INTEGER seconds.
--   - Files (avatar images, voice samples, consent forms, recordings) are stored as file paths, never as
--     file contents. The files themselves stay in runtime/ on the server (Tier 1 data).
--   - Foreign keys are only enforced when the connection runs PRAGMA foreign_keys = ON (db.py does).
-- controller/db.py runs this file once and records it with PRAGMA user_version = 1.

-- ---------------------------------------------------------------- people (supertype and subtypes)

CREATE TABLE Person_T
    (PersonID           INTEGER     NOT NULL,
     FirstName          TEXT        NOT NULL,
     LastName           TEXT        NOT NULL,
     Email              TEXT        NOT NULL,
     PersonType         TEXT        NOT NULL,   -- subtype discriminator
CONSTRAINT Person_PK PRIMARY KEY (PersonID),
CONSTRAINT Person_Email_UQ UNIQUE (Email),
CONSTRAINT Person_Type_CK CHECK (PersonType IN ('Instructor', 'Student')));

CREATE TABLE Instructor_T
    (InstructorID       INTEGER     NOT NULL,   -- same value as Person_T.PersonID
     Department         TEXT,
     AvatarImage        TEXT,                   -- file path
     VoiceAudio         TEXT,                   -- file path
     ConsentForm        TEXT,                   -- file path
CONSTRAINT Instructor_PK PRIMARY KEY (InstructorID),
CONSTRAINT Instructor_FK1 FOREIGN KEY (InstructorID) REFERENCES Person_T (PersonID) ON DELETE CASCADE);

CREATE TABLE Student_T
    (StudentID          INTEGER     NOT NULL,   -- same value as Person_T.PersonID
     Major              TEXT,
     ConsentForm        TEXT,                   -- file path
CONSTRAINT Student_PK PRIMARY KEY (StudentID),
CONSTRAINT Student_FK1 FOREIGN KEY (StudentID) REFERENCES Person_T (PersonID) ON DELETE CASCADE);

-- ---------------------------------------------------------------- courses, sections, exams

CREATE TABLE Course_T
    (CourseID           INTEGER     NOT NULL,
     CourseTitle        TEXT        NOT NULL,
     CourseCode         TEXT,                   -- "Course" on the ERD, e.g. CIS 484
CONSTRAINT Course_PK PRIMARY KEY (CourseID));

CREATE TABLE Section_T
    (SectionID          INTEGER     NOT NULL,
     CourseID           INTEGER     NOT NULL,
     InstructorID       INTEGER     NOT NULL,
CONSTRAINT Section_PK PRIMARY KEY (SectionID),
CONSTRAINT Section_FK1 FOREIGN KEY (CourseID) REFERENCES Course_T (CourseID) ON DELETE RESTRICT,
CONSTRAINT Section_FK2 FOREIGN KEY (InstructorID) REFERENCES Instructor_T (InstructorID) ON DELETE RESTRICT);

-- Resolves the M:N between SECTION and STUDENT (Hoffer Step 3, many-to-many).
CREATE TABLE Enrollment_T
    (SectionID          INTEGER     NOT NULL,
     StudentID          INTEGER     NOT NULL,
CONSTRAINT Enrollment_PK PRIMARY KEY (SectionID, StudentID),
CONSTRAINT Enrollment_FK1 FOREIGN KEY (SectionID) REFERENCES Section_T (SectionID) ON DELETE CASCADE,
CONSTRAINT Enrollment_FK2 FOREIGN KEY (StudentID) REFERENCES Student_T (StudentID) ON DELETE CASCADE);

CREATE TABLE Exam_T
    (ExamID             INTEGER     NOT NULL,
     SectionID          INTEGER     NOT NULL,
     ExamTitle          TEXT        NOT NULL,
     ExamStartTime      TEXT,
     ExamCloseTime      TEXT,
     QuestionCount      INTEGER,
     Avatar             TEXT,                   -- avatar id from the catalog (config/avatars.json)
     ExamTimeLimit      INTEGER,                -- seconds
CONSTRAINT Exam_PK PRIMARY KEY (ExamID),
CONSTRAINT Exam_FK1 FOREIGN KEY (SectionID) REFERENCES Section_T (SectionID) ON DELETE RESTRICT,
CONSTRAINT Exam_Count_CK CHECK (QuestionCount IS NULL OR QuestionCount > 0),
CONSTRAINT Exam_Limit_CK CHECK (ExamTimeLimit IS NULL OR ExamTimeLimit > 0),
CONSTRAINT Exam_Window_CK CHECK (ExamStartTime IS NULL OR ExamCloseTime IS NULL OR ExamCloseTime > ExamStartTime));

CREATE TABLE ExamDocument_T
    (DocumentID         INTEGER     NOT NULL,
     CourseID           INTEGER     NOT NULL,
     CourseDocument     TEXT,                   -- file path
     QuestionBank       TEXT,
CONSTRAINT ExamDocument_PK PRIMARY KEY (DocumentID),
CONSTRAINT ExamDocument_FK1 FOREIGN KEY (CourseID) REFERENCES Course_T (CourseID) ON DELETE RESTRICT);

CREATE TABLE QuestionEssential_T
    (QuestionID         INTEGER     NOT NULL,
     DocumentID         INTEGER,                -- null when the instructor wrote the question by hand
     QuestionText       TEXT        NOT NULL,
     DifficultyLevel    TEXT,
CONSTRAINT QuestionEssential_PK PRIMARY KEY (QuestionID),
CONSTRAINT QuestionEssential_FK1 FOREIGN KEY (DocumentID) REFERENCES ExamDocument_T (DocumentID) ON DELETE SET NULL);

-- ---------------------------------------------------------------- the exam session

CREATE TABLE Session_T
    (SessionID          INTEGER     NOT NULL,
     ExamID             INTEGER     NOT NULL,
     StudentID          INTEGER     NOT NULL,
     StartDateTime      TEXT,
     EndDateTime        TEXT,
     SessionStatus      TEXT        NOT NULL,
     VerificationMethod TEXT,
     ConsentRecord      TEXT,
     ConsentDateTime    TEXT,
CONSTRAINT Session_PK PRIMARY KEY (SessionID),
CONSTRAINT Session_FK1 FOREIGN KEY (ExamID) REFERENCES Exam_T (ExamID) ON DELETE RESTRICT,
CONSTRAINT Session_FK2 FOREIGN KEY (StudentID) REFERENCES Student_T (StudentID) ON DELETE RESTRICT,
CONSTRAINT Session_Time_CK CHECK (StartDateTime IS NULL OR EndDateTime IS NULL OR EndDateTime >= StartDateTime));

-- 1:1 with SESSION, so SessionID is unique here.
CREATE TABLE Recording_T
    (RecordingID          INTEGER   NOT NULL,
     SessionID            INTEGER   NOT NULL,
     FullAudioFilePath    TEXT,
     FullVideoFilePath    TEXT,
     FullDurationTime     INTEGER,              -- seconds
     FullRecordedDateTime TEXT,
     DeleteAfterDate      TEXT,
CONSTRAINT Recording_PK PRIMARY KEY (RecordingID),
CONSTRAINT Recording_Session_UQ UNIQUE (SessionID),
CONSTRAINT Recording_FK1 FOREIGN KEY (SessionID) REFERENCES Session_T (SessionID) ON DELETE CASCADE);

CREATE TABLE Clip_T
    (ClipID             INTEGER     NOT NULL,
     RecordingID        INTEGER     NOT NULL,
     ClipFilePath       TEXT,
     ClipDurationTime   INTEGER,                -- seconds
     RecordedDateTime   TEXT,
CONSTRAINT Clip_PK PRIMARY KEY (ClipID),
CONSTRAINT Clip_FK1 FOREIGN KEY (RecordingID) REFERENCES Recording_T (RecordingID) ON DELETE CASCADE);

-- 1:1 with RECORDING, so RecordingID is unique here.
CREATE TABLE Transcript_T
    (AudioTranscriptID      INTEGER NOT NULL,
     RecordingID            INTEGER NOT NULL,
     AudioTranscriptionPath TEXT,
     AudioTranscriptionText TEXT,
CONSTRAINT Transcript_PK PRIMARY KEY (AudioTranscriptID),
CONSTRAINT Transcript_Recording_UQ UNIQUE (RecordingID),
CONSTRAINT Transcript_FK1 FOREIGN KEY (RecordingID) REFERENCES Recording_T (RecordingID) ON DELETE CASCADE);

-- ---------------------------------------------------------------- questions asked in a session

CREATE TABLE SessionQuestion_T
    (SessionQuestionID  INTEGER     NOT NULL,
     SessionID          INTEGER     NOT NULL,
     QuestionID         INTEGER     NOT NULL,
     SequenceNumber     INTEGER     NOT NULL,
     QuestionStartTime  TEXT,
     InstructorComment  TEXT,
CONSTRAINT SessionQuestion_PK PRIMARY KEY (SessionQuestionID),
CONSTRAINT SessionQuestion_Order_UQ UNIQUE (SessionID, SequenceNumber),
CONSTRAINT SessionQuestion_FK1 FOREIGN KEY (SessionID) REFERENCES Session_T (SessionID) ON DELETE CASCADE,
CONSTRAINT SessionQuestion_FK2 FOREIGN KEY (QuestionID) REFERENCES QuestionEssential_T (QuestionID) ON DELETE RESTRICT,
CONSTRAINT SessionQuestion_Seq_CK CHECK (SequenceNumber > 0));

-- 1:1 with SESSION_QUESTION, so SessionQuestionID is unique here.
CREATE TABLE ModelAnswer_T
    (ModelAnswerID      INTEGER     NOT NULL,
     SessionQuestionID  INTEGER     NOT NULL,
     ConfidenceScore    REAL,
CONSTRAINT ModelAnswer_PK PRIMARY KEY (ModelAnswerID),
CONSTRAINT ModelAnswer_SQ_UQ UNIQUE (SessionQuestionID),
CONSTRAINT ModelAnswer_FK1 FOREIGN KEY (SessionQuestionID) REFERENCES SessionQuestion_T (SessionQuestionID) ON DELETE CASCADE);

CREATE TABLE FollowUp_T
    (FollowUpQuestionID INTEGER     NOT NULL,
     QuestionID         INTEGER     NOT NULL,
     ModelAnswerID      INTEGER     NOT NULL,
     QuestionText       TEXT        NOT NULL,
     DifficultyLevel    TEXT,
CONSTRAINT FollowUp_PK PRIMARY KEY (FollowUpQuestionID),
CONSTRAINT FollowUp_FK1 FOREIGN KEY (QuestionID) REFERENCES QuestionEssential_T (QuestionID) ON DELETE CASCADE,
CONSTRAINT FollowUp_FK2 FOREIGN KEY (ModelAnswerID) REFERENCES ModelAnswer_T (ModelAnswerID) ON DELETE CASCADE);

CREATE TABLE Interaction_T
    (InteractionID      INTEGER     NOT NULL,
     SessionQuestionID  INTEGER     NOT NULL,
     ActualQuestion     TEXT        NOT NULL,   -- what the avatar actually said
CONSTRAINT Interaction_PK PRIMARY KEY (InteractionID),
CONSTRAINT Interaction_FK1 FOREIGN KEY (SessionQuestionID) REFERENCES SessionQuestion_T (SessionQuestionID) ON DELETE CASCADE);

-- 1:1 with INTERACTION, so InteractionID is unique here.
-- RecordingID is nullable so a response (and its evaluation) survives when a recording is purged.
CREATE TABLE Response_T
    (ResponseID         INTEGER     NOT NULL,
     InteractionID      INTEGER     NOT NULL,
     RecordingID        INTEGER,
     ResponseStartTime  TEXT,
     ResponseEndTime    TEXT,
     ConfidenceScore    REAL,
CONSTRAINT Response_PK PRIMARY KEY (ResponseID),
CONSTRAINT Response_Interaction_UQ UNIQUE (InteractionID),
CONSTRAINT Response_FK1 FOREIGN KEY (InteractionID) REFERENCES Interaction_T (InteractionID) ON DELETE CASCADE,
CONSTRAINT Response_FK2 FOREIGN KEY (RecordingID) REFERENCES Recording_T (RecordingID) ON DELETE SET NULL,
CONSTRAINT Response_Time_CK CHECK (ResponseStartTime IS NULL OR ResponseEndTime IS NULL OR ResponseEndTime >= ResponseStartTime));

-- 1:1 with RESPONSE, so ResponseID is unique here. The grade is entered by the instructor.
CREATE TABLE Evaluation_T
    (EvaluationID       INTEGER     NOT NULL,
     ResponseID         INTEGER     NOT NULL,
     Grade              TEXT,
CONSTRAINT Evaluation_PK PRIMARY KEY (EvaluationID),
CONSTRAINT Evaluation_Response_UQ UNIQUE (ResponseID),
CONSTRAINT Evaluation_FK1 FOREIGN KEY (ResponseID) REFERENCES Response_T (ResponseID) ON DELETE CASCADE);

-- ---------------------------------------------------------------- indexes on foreign keys
-- SQLite does not index foreign keys on its own. Columns already covered by a primary key or a
-- unique constraint above are left out.

CREATE INDEX Section_Course_IX           ON Section_T (CourseID);
CREATE INDEX Section_Instructor_IX       ON Section_T (InstructorID);
CREATE INDEX Enrollment_Student_IX       ON Enrollment_T (StudentID);
CREATE INDEX Exam_Section_IX             ON Exam_T (SectionID);
CREATE INDEX ExamDocument_Course_IX      ON ExamDocument_T (CourseID);
CREATE INDEX QuestionEssential_Doc_IX    ON QuestionEssential_T (DocumentID);
CREATE INDEX Session_Exam_IX             ON Session_T (ExamID);
CREATE INDEX Session_Student_IX          ON Session_T (StudentID);
CREATE INDEX Clip_Recording_IX           ON Clip_T (RecordingID);
CREATE INDEX SessionQuestion_Question_IX ON SessionQuestion_T (QuestionID);
CREATE INDEX FollowUp_Question_IX        ON FollowUp_T (QuestionID);
CREATE INDEX FollowUp_ModelAnswer_IX     ON FollowUp_T (ModelAnswerID);
CREATE INDEX Interaction_SQ_IX           ON Interaction_T (SessionQuestionID);
CREATE INDEX Response_Recording_IX       ON Response_T (RecordingID);
