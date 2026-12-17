# CLOUDSLEUTH — PERMANENT ENGINEERING RULES

These instructions apply to every phase of the CloudSleuth project.

All AI coding agents must follow these rules before creating, modifying, or deleting project files.

## 1. PROJECT DISCIPLINE

- Inspect the existing project before making changes.
- Read this AGENTS.md file before starting any task.
- Follow the approved development phase.
- Do not skip phases.
- Do not implement future-phase features without approval.
- Do not rebuild working components unnecessarily.
- Do not delete existing functionality without a clear reason.
- Avoid unnecessary dependencies.
- Never claim a feature is complete without testing it.

## 2. CODE QUALITY

- Write clean, modular, maintainable code.
- Use meaningful variable and function names.
- Use type annotations wherever appropriate.
- Avoid unnecessary abstraction.
- Avoid duplicated logic.
- Handle errors explicitly.
- Do not leave placeholder functions.
- Do not leave TODO implementations in completed features.
- Do not suppress failing tests to make a build pass.

## 3. BACKEND RULES

- Keep API routes, business logic, database models, and services separated.
- Use proper request and response schemas.
- Validate all incoming data.
- Use parameterized database queries.
- Use database migrations for schema changes.
- Use structured logging.
- Handle database failures gracefully.
- Use appropriate indexes and constraints.
- Keep secrets in environment variables.
- Never expose internal stack traces or secrets through public API responses.

## 4. AI INVESTIGATION RULES

- AI must never access hidden simulator ground-truth labels.
- AI must never invent logs, commits, metrics, or evidence.
- All evidence must reference actual database records.
- Clearly distinguish facts from hypotheses.
- Include alternative explanations when appropriate.
- Allow the AI to report insufficient evidence.
- Validate structured AI output.
- Handle LLM timeouts and failures.
- Restrict AI tools to approved read-only operations.
- Never provide arbitrary database administration access to the AI.
- Never allow the AI to execute arbitrary code or commands.

## 5. DETECTION ENGINE RULES

- Detection must work independently of the LLM.
- Use historical baselines.
- Avoid future-data leakage.
- Handle missing and irregular data.
- Avoid duplicate incident creation.
- Record why an anomaly was detected.
- Evaluate performance using measurable metrics.
- Never present development targets as measured results.

## 6. REMEDIATION RULES

- All remediation actions must be predefined and allowlisted.
- The AI may recommend actions but must never execute them.
- Human approval is mandatory.
- Validate actions on the backend.
- Prevent duplicate execution.
- Record before-and-after state.
- Verify recovery using fresh metrics.
- Never mark an incident resolved merely because an action executed.
- Keep remediation restricted to the local simulator.

## 7. FRONTEND RULES

- Use a consistent design system.
- Connect components to real backend APIs.
- Never hardcode production dashboard metrics.
- Every visible control must perform its advertised action.
- Implement loading, error, and empty states.
- Use responsive layouts.
- Keep API calls in a centralized client layer.
- Never expose AI provider credentials in browser code.
- Clearly label simulated data and estimates.

## 8. SECURITY RULES

- Never commit secrets or API keys.
- Keep `.env` files out of Git.
- Validate user input.
- Enforce authorization on the backend.
- Use parameterized SQL.
- Restrict database permissions.
- Protect remediation endpoints.
- Maintain audit logs.
- Do not trust frontend-only security checks.

## 9. TESTING RULES

After every meaningful change:
- Run relevant automated tests.
- Run linting.
- Run type checking where applicable.
- Run database migration checks.
- Test failure conditions.
- Fix confirmed regressions.
- Report actual test results.

Never claim tests passed if they were not executed.

## 10. GIT AND DOCUMENTATION

- Use meaningful Git commits.
- Do not commit secrets.
- Do not commit unnecessary generated files.
- Keep README instructions updated.
- Document architecture decisions.
- Document environment variables.
- Document database setup.
- Document how to run tests.
- Document known limitations.

## 11. PHASE COMPLETION REPORT

At the end of each phase, provide:

1. Summary of implementation.
2. Files created or modified.
3. Important architecture decisions.
4. Database changes.
5. Tests executed.
6. Actual test results.
7. Known limitations.
8. Manual verification instructions.

Do not start the next phase automatically.

STOP and wait for explicit user approval.

