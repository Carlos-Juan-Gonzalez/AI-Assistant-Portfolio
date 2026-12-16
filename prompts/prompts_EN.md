# Prompts (EN)

Prompts used to build the project, oldest first. Each entry starts with its creation date and time (`YYYY-MM-DD_HH-mm-ss`). The Spanish version is in `prompts_ES.md` and must stay in sync.

## 2026-12-16_10-41-00 — Email classification agent

We are going to create an agent responsible for classifying messages that could not be classified programmatically using keyword rules.

The agent itself will not perform the initial classification. This will happen beforehand, and only messages that could not be classified by the programmatic system will be passed to the agent.

The agent will have the following tools:

- `classify_by_keywords`: Executes the programmatic classification rules.
- `get_email_details`: Retrieves the full email content.
- `list_available_labels`: Retrieves the available Gmail labels.
- `apply_label`: Applies a Gmail label.
- `mark_as_read`: Marks a message as read.
- `move_to_spam`: Moves a message to spam.
- `move_to_trash`: Moves a message to the trash. This action requires user authorization, so it will not directly call the Gmail API. Instead, it will move the message to the `Trash` label, allowing us to recover it later through the frontend and decide what to do with it.

### Workflow

The structure will be as follows:

1. **Email ingestion:** Emails are retrieved by the worker.
2. **Programmatic classification:** The keyword rules are applied to classify incoming messages.
3. **Automatic processing:** Messages successfully classified by the programmatic system are processed automatically.
4. **LLM classification:** Messages that could not be classified are passed to an LLM. The agent will analyze their content, context, and intent.
5. **Structured result:** The agent will return a structured result containing:
   - The expected category.
   - The action to be performed.
   - A confidence score indicating how reliable the classification is.
   - A brief explanation of the decision, which will be recorded in the logs.
6. **Action execution:** Finally, the corresponding actions will be executed through the Gmail API.

These actions will include applying labels, marking messages as read, archiving messages when necessary, moving messages to spam when appropriate, and applying the `Trash` label to messages that should be deleted.

---

## 2026-12-16_11-01-53 — Project documentation (CLAUDE.md) and structured logging system

I want you to analyze the existing project and prepare a `CLAUDE.md` file together with a structured logging system, particularly focused on tracking AI agent activity.

Do not start implementing anything until you have inspected the repository and identified its current architecture.

### 1. CLAUDE.md

Create a `CLAUDE.md` file containing the essential information and development guidelines for this project.

It must include:

- **Project overview:** A brief description of the application, its purpose and its main functionality.
- **Initialization commands:** Basic commands required to initialize, run and work with the project.
- **Project structure:** A description of the current directory and module structure.
- **Architecture:** Important architectural decisions, conventions and dependencies between components.
- **Development guidelines:** Coding standards, typing requirements, error handling and dependency injection conventions.
- **Protected resources:** Files and configurations that must not be modified without authorization.
- **Dependency management:** Rules regarding the introduction or modification of dependencies.

#### Project structure maintenance

The project structure documented in `CLAUDE.md` must always reflect the actual repository.

Whenever new components, modules or files are introduced, review the existing structure and update the documentation if necessary.

Do not document hypothetical components as if they already existed.

### 2. Architecture and Technical Conventions

Document and preserve the following architectural requirements:

#### Python and typing

- Use type hints throughout the codebase.
- Prefer strongly typed interfaces and structured data models.
- Avoid unnecessary use of `Any`.
- Use the existing typing conventions consistently.

#### Dependency injection and database sessions

- Use dependency injection for database access.
- Follow the existing session factory architecture.
- Inject database sessions into repositories and services where appropriate.
- Avoid creating database sessions arbitrarily inside business logic.
- Maintain proper session lifecycle and transaction management.

#### Error handling and retries

- Use `tenacity` for retryable external API operations.
- Implement appropriate retry policies for transient API failures.
- Use exponential backoff where appropriate.
- Avoid retrying non-recoverable errors or non-idempotent operations without safeguards.
- Handle exceptions explicitly and consistently.

#### Project-specific modules

Pay particular attention to the existing architecture and responsibilities of:

- Gmail integration.
- Gmail agents.
- Email processing.
- Email-related exceptions.
- Keyword rules and programmatic classification.
- Email repositories, services and tools.

Inspect the actual implementation of these components before documenting their responsibilities or relationships.

### 3. Structured Logging System

Design and implement a structured logging system using **structlog**.

The logging system must cover the entire application, with particular attention to AI agents.

#### General logging requirements

- Use `structlog` as the standard logging library.
- Never use `print()` for debugging or application logging.
- Use structured key-value logs.
- Include timestamps, severity levels and relevant contextual information.
- Log exceptions with their traceback.
- Avoid duplicate or unnecessary logging.
- Never expose credentials, API keys, OAuth tokens or other sensitive information.

#### Agent logging

Every operation performed by an agent must be traceable.

The logging system should capture, whenever applicable:

- Agent initialization and execution.
- Agent identifier.
- Execution or correlation ID.
- Input email identifiers.
- Tools invoked.
- Tool execution arguments, excluding sensitive information.
- Tool execution results.
- Classification decisions.
- Selected category and action.
- Confidence scores.
- Classification reasoning or decision summary.
- Errors and exceptions.
- Execution duration.
- Final execution status.

It must be possible to reconstruct the sequence of operations performed during an agent execution.

#### Log organization

Organize logs logically so that agent activity can be distinguished from general application and worker activity.

Evaluate the existing Docker and application setup before deciding how logs should be stored and exposed.

Ensure logs remain accessible during development and do not introduce unnecessary infrastructure or dependencies.

### 4. Security and Protected Files

The following resources are strictly protected:

- `credentials.json`.
- OAuth credentials and token files.
- API keys.
- `.env` files.
- Any other files containing authentication information or secrets.

**Do not modify, overwrite, delete, regenerate or expose these resources without explicit user authorization.**

This restriction also applies to modifying authentication scopes or OAuth configuration.

### 5. Dependency Management

Do not install, remove, upgrade or downgrade dependencies without notifying me and obtaining explicit approval.

Before proposing a new dependency:

1. Explain why it is necessary.
2. Check whether existing dependencies can provide the required functionality.
3. Explain its architectural impact.
4. Wait for my approval before making changes.

### 6. Implementation Workflow

Follow this process:

1. Inspect the complete existing project structure.
2. Identify the current architecture and relevant modules.
3. Review existing logging implementations and conventions.
4. Identify any missing information required to document the project accurately.
5. Ask me questions if important architectural decisions or project details are unclear.
6. Propose the logging architecture before implementing it if significant decisions are required.
7. Create or update `CLAUDE.md` based on the actual repository.
8. Implement the structured logging system using `structlog`.
9. Integrate logging into the relevant application components, particularly agents, tools and workers.
10. Add or update tests where appropriate.
11. Review the project structure and update `CLAUDE.md` to reflect the final implementation.

### 7. General Restrictions

- Do not make assumptions about undocumented architecture.
- Do not unnecessarily restructure existing modules.
- Do not duplicate existing functionality.
- Do not introduce dependencies without approval.
- Do not modify protected configuration or credential files.
- Do not use `print()` under any circumstances for application logging.
- Do not make changes outside the scope of this task without discussing them first.

Before finishing, provide a summary of the changes, the logging architecture implemented, the files modified and any outstanding decisions.

### 8. Save Prompts

All prompts used to create the project (like this one) must be saved in the existing `prompts/` directory located at the project root.

- Save the Spanish version in `prompts/prompts_ES`.
- Save the English version in `prompts/prompts_EN`.
- Each prompt must include its creation date and time.
- Preserve previous prompts rather than overwriting them (and change the format of the existing ones).
- Keep both language versions synchronized, ensuring they represent the same instructions and task.
- Use a consistent date and time format: `YYYY-MM-DD_HH-mm-ss`.

---

## 2026-12-16_11-20-30 — README structure and documentation rule

Let's leave the OAuth refresh token as it is for now.

Structure the README and add to CLAUDE.md that the project structure in the README must be updated whenever it changes.
