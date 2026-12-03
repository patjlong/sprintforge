-- Keep the application's stable course slug distinct from a mutable title or course code.
-- Existing rows have no slug until their identity is established.
ALTER TABLE Course_T ADD COLUMN AppCourseKey TEXT;
CREATE UNIQUE INDEX Course_AppCourseKey_UQ ON Course_T(AppCourseKey);
