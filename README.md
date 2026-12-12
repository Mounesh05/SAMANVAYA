# <img src="frontend/src/assets/samanvaya-mark.png" alt="" width="36"> Samanvaya

[Get started](#get-started) · [Local setup](#run-locally) · [Developer guide](#developer-guide) · [Resources](#resources)

Samanvaya connects sprint tasks to GitHub pull requests, test results, and release approvals. Teams can trace a change from the board to production, see which issues it introduced, and check exactly which commit QA verified.

**Built with** React, FastAPI, MongoDB, LangGraph, Ollama, and Docker.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/board-dark.png">
  <img src="docs/images/board-light.png" alt="Samanvaya project board showing the customer search fix in Review alongside tasks in progress, awaiting changes, and completed.">
</picture>

*Customer Search demo board with fictional tasks and accounts.*

## Get started

| I want to… | Start with | What you'll need |
| --- | --- | --- |
| Plan a sprint and review a task | [Project board](#project-board) | The [local app](#run-locally) and a team |
| Find issues introduced by a pull request | [PR comparison](#compare-a-pull-request) | A connected GitHub repository and the quality worker |
| Compare two implementations | [Function benchmarks](#algorithm-intelligence) | Docker and the benchmark workers |
| Investigate a failed build | [QA and CI](#qa-and-ci) | Test results or a connected GitHub Actions workflow |
| Require approval before deployment | [Release gate](#release-management) | A deployment workflow and a project gate credential |

## Project board

Create a project, add a sprint, and assign a task. A task can belong to a story or stand on its own. Move it across the board as work progresses. Each transition becomes part of its history.

Take **Return each customer once** in the Review column above. To link the fix to this task, include the task ID in the branch name, pull request title, or description.

```text
Task           TSK-1A2B3C4D
Branch         fix/TSK-1A2B3C4D-duplicate-results
Pull request   Return each customer once in search results
```

When GitHub sync runs, Samanvaya checks that the task belongs to the project and that the PR author maps to the assignee. A merge only moves the task to done if a trusted teammate approved or merged it. Blocked tasks and completed tasks need a manual transition before work resumes.

**Try it locally.** You can use the board without connecting GitHub. Sign in as the assignee, move the task to **In progress**, then **Review**. Switch to a QA account to review the task and either sign off or request changes.

## Code quality

Scan a repository, select individual files, or compare two revisions of a pull request. The comparison groups findings into **new**, **existing**, and **resolved** so you can focus on the changes under review.

### Compare a pull request

In **Code Quality**, choose a connected project, select **PR comparison**, and pick a pull request.

<details>
<summary>Start a comparison through the API</summary>

Send an authenticated `POST /api/code-quality/analyze` request using the [local API docs](http://127.0.0.1:8000/docs).

```json
{
  "repository_id": "PRJ-1234ABCD",
  "file_scope": "pr_comparison",
  "pr_number": 42,
  "analysis_level": "standard"
}
```

Replace `repository_id` with your **Samanvaya project ID** and `42` with a PR number from its linked repository. Use the returned `run_id` to check `GET /api/code-quality/runs/{run_id}`. See the [request and response definitions](backend/api/routes/code_quality.py) for other analysis modes.

</details>

**Quality and risk answer different questions.** The [quality score](backend/intelligence/quality_engine.py) uses available checks for security, testing, complexity, architecture, and duplication. Missing checks are excluded from the weighting. [PR risk](backend/intelligence/pr_risk.py) considers how much changed and which parts of the application changed. Even a small patch can touch a sensitive area.

The quality worker supports Python, JavaScript, and TypeScript. Java, C, and C++ adapters are experimental.

## Algorithm intelligence

Find functions in a codebase, inspect time and space complexity estimates, and compare implementations against a shared requirement.

For example, two sorting functions might perform similarly on random data but behave very differently when the input is already sorted. Run both with the same seed, input sizes, and repetitions. Compare sorted, reversed, random, and duplicate-heavy inputs, then inspect the time or memory measurements alongside the static estimates.

- **[Requirement discovery](backend/intelligence/algorithms/REQUIREMENT_DISCOVERY.md)** connects functions to the behavior you expect.
- **[Behavioral compatibility](backend/intelligence/algorithms/BEHAVIORAL_COMPATIBILITY.md)** checks whether a candidate preserves the behavior specified by a contract.
- **[Benchmarking](backend/benchmark_worker/README.md)** compares up to five candidates in isolated Docker workers. See the [request schema](backend/domain/schemas/algorithm_benchmark.py) for input sizes, repetitions, and measurement options.

## QA and CI

Organize test cases into suites, record each execution, and link defects to the affected case, story, or task. When a build fails, open the workflow attempt to inspect the run and its logs.

Samanvaya can import JUnit results from GitHub Actions. It tracks the commit, workflow run, and attempt so a rerun can be distinguished from the original failure.

### Connect GitHub

Set `GITHUB_TOKEN` in `backend/.env`, link the repository to a project, and map contributors to their GitHub accounts. For webhooks, configure an HTTPS endpoint ending in `/api/webhooks/github` and use the same `GITHUB_WEBHOOK_SECRET` on both sides. Set `GITHUB_POLL_INTERVAL_SECONDS=0` to disable background PR polling.

> [!IMPORTANT]
> **Validate & Save Configuration** links the repository to your project. If you can manage test automation, saving the link can also open a pull request to install the dependency audit workflow.
>
> **Configure QA Automatically** is a separate action. It [sets three Actions secrets](backend/domain/services/qa_workflow_provisioning_service.py) and writes the [QA workflow](backend/integrations/github/qa_templates/samanvaya-qa.yml), [test runner](backend/integrations/github/qa_templates/run_tests.sh), and [JUnit uploader](backend/integrations/github/qa_templates/upload_junit_results.py) directly to the connected repository’s default branch. The provisioning API also accepts an explicit branch.

For direct uploads to `POST /api/qa/test-runs`, configure `QA_TEST_RESULTS_TOKEN` on the server, enable CI for the project and repository, and use the project-scoped upload credential in the workflow.

## Release management

A pull request can pass every check and still produce a different commit when merged. Samanvaya keeps the two revisions separate. In the single-task workflow, QA verifies the merged revision and a different authorized team member makes the DevOps decision.

| Evidence for the requested commit | Release gate |
| --- | --- |
| Tests passed only on the PR head | Blocked |
| QA verified the merge commit, DevOps approval pending | Blocked |
| Both approvals are current and all gate checks pass | Allowed |
| The deployment requests a different commit | Blocked |

A deployment job must call the [release gate action](.github/actions/samanvaya-release-gate/action.yml) and stop if it fails. Approval and successful deployment are recorded separately.

For releases spanning several PRs, enable `RELEASE_MANAGEMENT_ENABLED`, configure the trusted build workflow and test requirements, and initialize the project baseline. The team reviews a versioned release manifest and verifies each included task.

[Connect a deployment job](docs/runbooks/production-release-gate.md) · [Configure multi-PR releases](docs/runbooks/multi-pr-release-management.md) · [Rehearsal workflow](ci/examples/samanvaya-release-rehearsal.example.yml)

## AI-assisted review

Samanvaya uses LangGraph to route requests to specialists for code review, QA, DevOps risk, CI logs, meeting insights, and HR assistance. Ollama runs the language model.

The optional PR review workflow checks claims against recorded observations. A report can confirm that a test failed while leaving the proposed cause open for investigation. Reviewers can inspect the evidence before acting on a suggestion.

With Ollama running, download the model that matches your backend settings. The [minimal local setup](#run-locally) uses `llama3.2` by default.

```powershell
ollama pull llama3.2
ollama list
```

If you used the [example environment](backend/.env.example), run `ollama pull qwen2.5-coder:3b` instead. If you choose another model or server, update `OLLAMA_MODEL` or `OLLAMA_BASE_URL` in `backend/.env` and restart the API.

For manual multi-agent PR analysis, enable both `PR_MULTI_AGENT_INTERNAL_ENABLED` and `PR_MULTI_AGENT_MANUAL_ENABLED` in development or test.

[How AI interprets quality reports](docs/code-quality/AI_INTERPRETATION.md) · [PR review workflow](backend/agents/pr_multi_agent.py)

## Teams and permissions

Each role has its own dashboard. The API checks [permissions](backend/core/permissions.py) and access to the relevant organization, team, or project.

| Role | Typical work |
| --- | --- |
| Platform Administrator | Provision accounts, manage teams, and inspect audit history |
| CEO | Review organization health, delivery risks, and management approvals |
| HR | Maintain employee records, coordinate feedback, and execute approved transfers |
| Project Manager | Plan sprints, manage project scope, and investigate blocked work |
| Team Lead | Review changes, coordinate team delivery, and manage repository mappings |
| Developer | Update assigned tasks, synchronize pull requests, and inspect findings |
| QA | Maintain test suites, execute cases, track defects, and verify release evidence |
| DevOps | Investigate workflow failures, monitor deployments, and review release decisions |

**Employee administration.** For changes that require review, Samanvaya looks for an eligible second approver. If nobody qualifies, it applies the change immediately and records `none_available`. See the [approval rules](backend/domain/services/employee_change_service.py).

**Performance reviews.** Reviewers can combine contribution evidence with human feedback, inspect the assessment history, and replay an earlier revision. The employee being assessed can appeal when the assessment state allows it. See the [assessment lifecycle](backend/intelligence/PERFORMANCE_LIFECYCLE.md).

**Reporting.** Authorized users can export sprint velocity, quality trends, delivery risk, and performance distribution as CSV or JSON. Each export requires a purpose and leaves an audit record.

## Run locally

For a local installation, use **Python 3.12**, **Node.js 22.12 or later in the 22.x series**, **npm**, and **MongoDB**. You can sign in, create a project, and use the board without GitHub, Ollama, or Docker workers.

The commands below use Windows PowerShell and the `development` branch. If you already have that branch checked out, start in the repository root and skip the clone step.

```powershell
git clone --branch development https://github.com/Mounesh05/SAMANVAYA.git
Set-Location SAMANVAYA
```

### 1. Install dependencies

```powershell
py -3.12 -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
npm ci --prefix frontend
npm ci --prefix backend/benchmark_worker --ignore-scripts
```

The last command installs the TypeScript parser used for JavaScript and TypeScript source discovery.

### 2. Choose a MongoDB connection

Choose **one** option and keep the same PowerShell window open for the next step.

**Existing MongoDB server** — Make sure your local server is running on port `27017`.

```powershell
$mongoPort = 27017
```

**Docker Compose** — Start Docker with Linux containers enabled. The [MongoDB service](docker-compose.yml) uses a named volume and listens on port `27018`.

```powershell
docker pull mongo:7
docker tag mongo:7 samanvaya_workbench:7
docker compose up -d mongo
$mongoPort = 27018
```

### 3. Configure the backend

For a fresh installation, create a private `backend/.env` with a generated signing key. If you already have this file, keep it and check that `MONGO_URI` and `DB_NAME` point to the intended database.

```powershell
if ($mongoPort -notin 27017, 27018) { throw "Choose a MongoDB connection first." }
if (-not (Test-Path backend/.env)) {
    $key = backend/.venv/Scripts/python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
    if (-not $key) { throw "Could not generate SECRET_KEY" }
    @(
        "ENVIRONMENT=development"
        "MONGO_URI=mongodb://127.0.0.1:$mongoPort"
        "DB_NAME=samanvaya_local"
        "SECRET_KEY=$key"
    ) | Out-File -FilePath backend/.env -Encoding ascii -NoClobber
    Remove-Variable key
}
```

The minimal configuration leaves algorithm benchmarks and manual multi-agent PR analysis disabled. The [example environment](backend/.env.example) enables both explicitly.

### 4. Create the first accounts

Run the setup script once against an empty user collection. It creates a CEO and a separate Platform Administrator. Prepare two employee IDs, two email addresses, and four distinct passwords. Each person needs an organization password and an individual password. Use at least 12 characters with uppercase and lowercase letters, a digit, and a [supported special character](backend/core/security.py).

```powershell
Set-Location backend
.venv/Scripts/python.exe create_first_user.py
```

### 5. Start the app

**Terminal 1** — Start FastAPI from the `backend` directory.

```powershell
.venv/Scripts/python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

**Terminal 2** — Start Vite from the repository root.

```powershell
npm run dev --prefix frontend
```

Open [Samanvaya](http://localhost:5173) and sign in as the administrator with your employee ID or work email and both passwords. Create the employees and teams you'll use for your first project.

### 6. Verify the installation

Open the [readiness endpoint](http://127.0.0.1:8000/health/ready). Look for `database: connected` and `indexes: ready` under `dependencies`. The API can report `degraded` with HTTP 200 when Ollama is offline. If it returns HTTP 503, check the database port and the API startup logs for missing indexes.

For a quick end-to-end check, follow the [project board example](#project-board) and confirm that QA can see the task submitted for review.

### Optional analysis workers

With Docker running Linux containers, build the worker images from the repository root.

```powershell
docker compose -f docker-compose.workers.yml --profile images build quality-image benchmark-python-image benchmark-node-image
```

Set `ALGORITHM_BENCHMARK_ENABLED=true` in `backend/.env` and restart the API to enable benchmarks. The workers run submitted code with networking disabled, a read-only filesystem, and resource limits.

## Developer guide

| Component | Technology | Entry point |
| --- | --- | --- |
| Web application | React 19, Vite, TanStack Query, Zustand | [Routes](frontend/src/routes/index.jsx) |
| API and background jobs | FastAPI, Pydantic | [Application startup](backend/main.py) |
| Data storage | MongoDB, Motor | [Repositories](backend/repositories) |
| Engineering analysis | Python, TypeScript, Docker | [Analysis engines](backend/intelligence) |
| AI workflows | LangGraph, Ollama | [Agent routing](backend/agents/supervisor.py) |
| Continuous integration | GitHub Actions, JUnit | [CI workflow](.github/workflows/samanvaya-qa.yml) |

### Run tests

Use a dedicated test environment. Run pytest from `backend` so child processes can import application modules. The commands below temporarily expose the analyzer tools and set a test-only QA credential.

```powershell
Push-Location backend
$originalPath = $env:Path
$originalToken = $env:QA_TEST_RESULTS_TOKEN
try {
    $env:Path = "$PWD\.venv\Scripts;$originalPath"
    $env:QA_TEST_RESULTS_TOKEN = [guid]::NewGuid().ToString('N')
    .venv/Scripts/python.exe -m pytest tests
} finally {
    $env:Path = $originalPath
    $env:QA_TEST_RESULTS_TOKEN = $originalToken
    Remove-Variable originalToken
    Pop-Location
}
npm run test --prefix frontend -- --run
npm run lint --prefix frontend
npm run build --prefix frontend
```

<details>
<summary>Optional MongoDB and Docker integration tests</summary>

Set the corresponding environment variables before starting pytest. For restart tests, put `mongod` on your path or set `SAMANVAYA_TEST_MONGOD` to its executable.

| Environment variable | Additional coverage |
| --- | --- |
| `SAMANVAYA_MONGO_TESTS=1` | MongoDB concurrency, leases, and recovery |
| `SAMANVAYA_RELEASE_TEST_MONGO=1` | Release history and concurrent decisions on local MongoDB |
| `SAMANVAYA_DOCKER_BENCHMARK_TESTS=1` | Isolated algorithm execution |
| `SAMANVAYA_CQ_EVIDENCE_IMAGE=samanvaya-quality:3` | Quality evidence from the specified worker image |

</details>

## Resources

| Topic | Guides and tools |
| --- | --- |
| Local development | [Interactive API docs](http://127.0.0.1:8000/docs) · [Liveness](http://127.0.0.1:8000/health/live) · [Readiness](http://127.0.0.1:8000/health/ready) |
| Configuration and access | [Environment variables](backend/.env.example) · [Roles and permissions](docs/RBAC.md) |
| Code review | [AI interpretation of findings](docs/code-quality/AI_INTERPRETATION.md) · [Dependency evidence](docs/runbooks/dependency-evidence.md) |
| Algorithm analysis | [Function discovery](backend/intelligence/algorithms/discovery/README.md) · [Benchmark workers](backend/benchmark_worker/README.md) · [Decision policy](backend/intelligence/algorithms/DECISION_POLICY.md) |
| Delivery and releases | [Production release gate](docs/runbooks/production-release-gate.md) · [Multi-PR releases](docs/runbooks/multi-pr-release-management.md) · [Rehearsal workflow](ci/examples/samanvaya-release-rehearsal.example.yml) |
| Performance reviews | [Evidence and eligibility](backend/intelligence/PERFORMANCE_EVIDENCE.md) · [Human reviews](backend/intelligence/PERFORMANCE_HUMAN.md) · [Assessment history](backend/intelligence/PERFORMANCE_LIFECYCLE.md) |

## License

[MIT](LICENSE)
