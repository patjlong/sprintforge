# Reflection

## Why I built it

SprintForge is my CIS 484 team capstone. I was Scrum Master. I wanted students to practice explaining an answer aloud on a machine we controlled. Faculty can review the recordings and transcripts and make the final grading decision outside the app.

We built on a modified fork of Linly-Talker-Stream. I looked into OpenJev, then built the follow-up router with local Llama 3.2 through Ollama. We also benchmarked Qwen2.5 on a laptop CPU. The exam stack processes answers on local hardware, and the voice runs on the CPU without a cloud fallback.

## What went wrong and what I did

Our AI-assisted approach was put on hold before we wrote product code. We had to show who owned each part of the work, how we would keep project data from leaking, and where people would make the decisions. I set up five agent roles with a human owner for each, three points that required human review, and a data policy that took effect while approval was still pending. I left the ownership sections for teammates to fill in and kept decision records for people to write.

The model sometimes sounded like it was grading a student. It could say "Great answer!" before asking a follow-up. After a Codex review, we widened the filter for model-written lines and added 44 table-driven cases. The filter strips recognized praise and replaces questions that ask students to judge their answers with a neutral follow-up. It can still miss phrasing outside its word list, so the documented workaround for real exams is to use written follow-ups.

The local router chose the right follow-up route on 14 of 24 invented cases without examples. Calibration and a few examples raised that to 19. The same evaluation can now enforce that threshold before we switch the live model.

On the first server install, the files copied and setup stopped at TLS. The installer had saved no error output. We traced the failure to a certificate authority name that exceeded the length limit and capped it in code. For fixes tested on a laptop, we still require a server self-test and a spoken exam on that machine before calling them fixed there.

## How I keep AI-written code honest

I study business information systems, and with limited technical depth and no computer science degree, I direct Claude Code and Codex by reading the code and SQLite schema and mapping the exam flow in diagrams and UML. They wrote most of the code, and I did not review most of it line by line.

I built a single Windows launcher after teammates needed a clearer setup path. The portfolio check passed 332 controller tests and skipped four. SprintForge remains a classroom prototype with a documented lab trial. On the target machine I still want to hear the student experience, especially after a change to speech.

## Skills applied

- Rust: a Windows launcher (`tools/sfopen`) that checks the class server's certificate before it hands over a one-time faculty sign-in ticket, with tests that fail if the ticket could reach a URL, a log or a command line.
- Authentication design in Python: one-time sign-in tickets that expire after 60 seconds and are burned on first use, a shared secret header between internal services, and a name-constrained local certificate authority for the server's HTTPS.
- Local AI stack: Ollama for follow-up routing and optional attainment suggestions, faster-whisper for speech recognition, and a local voice and avatar, all served from one shared GPU server with per-team port ranges and memory caps.
- Ubuntu deployment on a shared server without sudo: user-level systemd units, a setup tool that lists the root steps for the server administrator instead of running them, and a scrub that blocks private terms from release builds.
- PowerShell and Python for a one-click teammate setup with dependency checks and a repeatable test command, plus repository-local Markdown skills so different coding assistants follow the same contribution and review steps.
- SQLite migrations, Vue and Vite, Python `unittest`, `node --test` and Cargo tests, and Git history to separate a source change from something we actually checked in the lab.
