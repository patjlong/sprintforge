# Stage 04: Deploy

Put the integrated build on the Room 2011 server and record what was actually checked there.

## Inputs

- [deploy/CONTEXT.md](../../../../deploy/CONTEXT.md): the deploy map. The USB stick path stays in
  the [sprintforge-usb skill](../../../../.agents/skills/sprintforge-usb/SKILL.md) and CONTRACT.md
  section 10.
- [CONTRACT.md](../../../../deploy/ubuntu/CONTRACT.md) section 3 and "Class server update" for
  ports; do not copy them here.
- [references/room-2011-server.md](references/room-2011-server.md): the grader flow on the class
  server and the open questions for the server administrator.
- The integration receipt: `../03-integrate/output/sprint-<n>-integration.md`.

## Process

1. Confirm the commit to deploy matches the integration receipt.
2. Follow the deploy steps in the server reference.
3. Run the health checks and smoke checks it lists.
4. Write down every check you could not run on the server.

## Checkpoints

- The server administrator controls sudo and every system change on the shared server. Ask before any of them.
- Use only the team ports in CONTRACT.md section 3; never stop another team's services.
- Questions for the server administrator go through Pat; agents never send them.

## Audit

- The receipt names the exact commit, the host, each check run and its result.
- "Not verified" is listed explicitly, never left out.

## Outputs

- `output/sprint-<n>-deploy.md`: SHA, host, checks run with results, not verified.
