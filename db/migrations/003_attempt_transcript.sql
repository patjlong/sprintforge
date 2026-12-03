-- Local roster links are set only for known existing records. Never guess an identity from a name.
ALTER TABLE Student_T ADD COLUMN AppStudentKey TEXT;
CREATE UNIQUE INDEX Student_AppStudentKey_UQ ON Student_T(AppStudentKey);
ALTER TABLE Exam_T ADD COLUMN AppExamKey TEXT;
CREATE UNIQUE INDEX Exam_Section_AppKey_UQ ON Exam_T(SectionID, AppExamKey);
ALTER TABLE Session_T ADD COLUMN SessionCode TEXT;
CREATE UNIQUE INDEX Session_Code_UQ ON Session_T(SessionCode);
-- The examination's ordered text transcript includes prompts, follow-ups, redos and answers.
CREATE TABLE SessionTurn_T (
    SessionID INTEGER NOT NULL REFERENCES Session_T(SessionID) ON DELETE CASCADE,
    TurnNumber INTEGER NOT NULL CHECK(TurnNumber >= 1),
    Speaker TEXT NOT NULL, TurnKind TEXT NOT NULL, TurnText TEXT NOT NULL,
    QuestionCode TEXT, TurnTime TEXT, AudioPath TEXT, Superseded INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (SessionID, TurnNumber)
);
CREATE VIEW ProfessorAttemptTranscript AS
SELECT s.SessionCode, st.AppStudentKey, c.AppCourseKey, e.AppExamKey, s.SessionStatus,
       t.TurnNumber, t.Speaker, t.TurnKind, t.TurnText, t.AudioPath, t.Superseded
FROM Session_T s JOIN Student_T st USING (StudentID)
JOIN Exam_T e USING (ExamID) JOIN Section_T sec USING (SectionID)
JOIN Course_T c USING (CourseID) JOIN SessionTurn_T t USING (SessionID);
