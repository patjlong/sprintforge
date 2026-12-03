-- Invented sample rows for checking a new database end to end. No real people, courses or answers.
-- Load with: gateway-venv/bin/python controller/db.py seed   (only works on an empty database)
-- Questions reuse the invented sample bank in config/question-banks/sample-oral-exam.json.

INSERT INTO Person_T (PersonID, FirstName, LastName, Email, PersonType) VALUES
    (1, 'Ada', 'Sample', 'ada.sample@example.edu', 'Instructor'),
    (2, 'Sam', 'Placeholder', 'sam.placeholder@example.edu', 'Student'),
    (3, 'Riley', 'Example', 'riley.example@example.edu', 'Student');

INSERT INTO Instructor_T (InstructorID, Department, AvatarImage, VoiceAudio, ConsentForm) VALUES
    (1, 'Computer Information Systems', NULL, NULL, NULL);

INSERT INTO Student_T (StudentID, Major, ConsentForm) VALUES
    (2, 'Computer Information Systems', NULL),
    (3, 'Finance', NULL);

INSERT INTO Course_T (CourseID, CourseTitle, CourseCode) VALUES
    (1, 'Sample course: Systems Analysis and Design', 'SAMPLE 454');

INSERT INTO Section_T (SectionID, CourseID, InstructorID) VALUES (1, 1, 1);

INSERT INTO Enrollment_T (SectionID, StudentID) VALUES (1, 2), (1, 3);

INSERT INTO Exam_T (ExamID, SectionID, ExamTitle, ExamStartTime, ExamCloseTime, QuestionCount, Avatar, ExamTimeLimit) VALUES
    (1, 1, 'Midterm oral exam (sample)', '2026-11-10T13:00:00+00:00', '2026-11-12T23:00:00+00:00', 2, 'duke-dog', 900);

INSERT INTO ExamDocument_T (DocumentID, CourseID, CourseDocument, QuestionBank) VALUES
    (1, 1, 'runtime/materials/sample-sad/oral-midterm/requirements-notes.md', 'sample-oral-exam');

INSERT INTO QuestionEssential_T (QuestionID, DocumentID, QuestionText, DifficultyLevel) VALUES
    (1, 1, 'What is the difference between a functional requirement and a nonfunctional requirement? Give me one example of each.', 'core'),
    (2, NULL, 'When would you choose an agile approach over a waterfall approach for a project?', 'core');

INSERT INTO Session_T (SessionID, ExamID, StudentID, StartDateTime, EndDateTime, SessionStatus, VerificationMethod, ConsentRecord, ConsentDateTime) VALUES
    (1, 1, 2, '2026-11-10T14:00:00+00:00', '2026-11-10T14:09:30+00:00', 'done', 'campus login', 'text logging agreed; audio and video recording agreed', '2026-11-10T13:59:40+00:00');

INSERT INTO Recording_T (RecordingID, SessionID, FullAudioFilePath, FullVideoFilePath, FullDurationTime, FullRecordedDateTime, DeleteAfterDate) VALUES
    (1, 1, 'runtime/recordings/1/full.wav', NULL, 570, '2026-11-10T14:00:00+00:00', '2027-05-31T00:00:00+00:00');

INSERT INTO Clip_T (ClipID, RecordingID, ClipFilePath, ClipDurationTime, RecordedDateTime) VALUES
    (1, 1, 'runtime/recordings/1/clip-001.wav', 42, '2026-11-10T14:00:35+00:00');

INSERT INTO Transcript_T (AudioTranscriptID, RecordingID, AudioTranscriptionPath, AudioTranscriptionText) VALUES
    (1, 1, 'runtime/recordings/1/transcript.md', 'Sample transcript text.');

INSERT INTO SessionQuestion_T (SessionQuestionID, SessionID, QuestionID, SequenceNumber, QuestionStartTime, InstructorComment) VALUES
    (1, 1, 1, 1, '2026-11-10T14:00:20+00:00', NULL),
    (2, 1, 2, 2, '2026-11-10T14:05:10+00:00', NULL);

INSERT INTO ModelAnswer_T (ModelAnswerID, SessionQuestionID, ConfidenceScore) VALUES
    (1, 1, 0.82),
    (2, 2, 0.64);

INSERT INTO FollowUp_T (FollowUpQuestionID, QuestionID, ModelAnswerID, QuestionText, DifficultyLevel) VALUES
    (1, 1, 1, 'How would you test the nonfunctional requirement you gave?', 'stretch');

INSERT INTO Interaction_T (InteractionID, SessionQuestionID, ActualQuestion) VALUES
    (1, 1, 'What is the difference between a functional requirement and a nonfunctional requirement? Give me one example of each.'),
    (2, 1, 'How would you test the nonfunctional requirement you gave?'),
    (3, 2, 'When would you choose an agile approach over a waterfall approach for a project?');

INSERT INTO Response_T (ResponseID, InteractionID, RecordingID, ResponseStartTime, ResponseEndTime, ConfidenceScore) VALUES
    (1, 1, 1, '2026-11-10T14:00:35+00:00', '2026-11-10T14:01:17+00:00', 0.91),
    (2, 2, 1, '2026-11-10T14:01:40+00:00', '2026-11-10T14:02:15+00:00', 0.88),
    (3, 3, 1, '2026-11-10T14:05:25+00:00', '2026-11-10T14:06:30+00:00', 0.93);

INSERT INTO Evaluation_T (EvaluationID, ResponseID, Grade) VALUES
    (1, 1, 'B+');
INSERT INTO SessionTurn_T (SessionID,TurnNumber,Speaker,TurnKind,TurnText,Superseded)
VALUES (1,1,'student','answer','Invented sample answer.',0);
