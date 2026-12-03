# Reflection

## Skills applied

- Rust: a Windows launcher (`tools/sfopen`) that checks the class server's certificate before it hands over a one-time faculty sign-in ticket, with tests that fail if the ticket could reach a URL, a log or a command line.
- Authentication design in Python: one-time sign-in tickets that expire after 60 seconds and are burned on first use, a shared secret header between internal services, and a name-constrained local certificate authority for the server's HTTPS.
- Local AI stack: Ollama for follow-up routing and optional attainment suggestions, faster-whisper for speech recognition, and a local voice and avatar, all served from one shared GPU server with per-team port ranges and memory caps.
- Ubuntu deployment on a shared server without sudo: user-level systemd units, a setup tool that lists the root steps for the server administrator instead of running them, and a scrub that blocks private terms from release builds.
- PowerShell and Python for a one-click teammate setup with dependency checks and a repeatable test command, plus repository-local Markdown skills so different coding assistants follow the same contribution and review steps.
- SQLite migrations, Vue and Vite, Python `unittest`, `node --test` and Cargo tests, and Git history to separate a source change from something we actually checked in the lab.

## What I learned

- I started with setup instructions spread across scripts and documents. I changed that to one Windows entry point after teammates needed a clearer way to tell which checks applied to their laptops.
- A local model still needs boundaries. The useful split was having the exam engine control the conversation and giving the faculty client the evidence for the academic decision.
- Voice made small interface decisions matter. A visible hold-to-talk control gives students a clear way to decide when they are recording.
- A passing build tells me what compiled. I still need to see and hear the session on the target machine to evaluate the avatar and audio.

## Real-world use and career relevance

I see the same decisions in internal AI tools for training and assessment. Teams need to know what is collected, where it is processed, who can review it, and which decisions a person owns. As I move into AI roles from cybersecurity and GRC, I want to be able to implement those controls and show what evidence supports them.
