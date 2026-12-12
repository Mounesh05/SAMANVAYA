# <img src="frontend/src/assets/samanvaya-mark.png" alt="" width="36"> Samanvaya

**Software delivery and engineering intelligence**

Samanvaya connects sprint planning, code review, testing, and release approval. Engineering teams can trace a task to the exact commit QA verified. Project leads can see where work is blocked, and executives can review risks and incidents across projects.

**Built with** React, FastAPI, MongoDB, LangGraph, Ollama, and Docker.

[Product tour](#product-tour) · [Executive overview](#executive-overview) · [Run locally](#run-locally) · [Developer guide](#developer-guide) · [Resources](#resources)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/board-dark.png">
  <img src="docs/images/board-light.png" alt="Samanvaya project board showing the customer search fix in Review alongside tasks in progress, awaiting changes, and completed.">
</picture>

*Customer Search project board. The board and executive dashboard use fictional data. The analysis reports show results from running the workers on sample Python code.*

## Product tour

| Question | Where to look |
| --- | --- |
| Who owns the change, and what is waiting for review? | [Project board](#project-board) |
| Which issues did this pull request introduce? | [Code quality](#code-quality) |
| Does a faster implementation preserve expected behavior? | [Algorithm intelligence](#algorithm-intelligence) |
| Which tests ran against the merged revision? | [QA and CI](#qa-and-ci) |
| Can this exact build go to production? | [Release management](#release-management) |
| Which projects need intervention? | [Executive overview](#executive-overview) |

## Project board

A customer appears twice in search results. The team schedules a fix, assigns it to a developer, and moves the task into review. On the board above, that task is **Return each customer once**.

Include the task ID in the branch name, pull request title, or description to connect the work to GitHub.

```text
Task           TSK-1A2B3C4D
Branch         fix/TSK-1A2B3C4D-duplicate-results
Pull request   Return each customer once in search results
```

GitHub sync checks the project and matches the PR author to the task assignee. A merge can move the task to **Done** when a trusted teammate approved or merged the change. Reopening completed work or resuming a blocked task requires a manual transition.

**Try it locally.** Create a project, sprint, and task. Sign in as the assignee and move the task from **In progress** to **Review**. A QA user can then sign off or request changes. No GitHub connection is required.

## Code quality

Scan a repository, select files, or compare the base and head revisions of a pull request. The comparison separates **new**, **existing**, and **resolved** findings. For the search fix, this lets a reviewer focus on findings introduced by the patch while QA checks whether the duplicate result is gone.

**Quality** measures the code using available security, testing, complexity, architecture, and duplication checks. The [scoring engine](backend/intelligence/quality_engine.py) excludes missing checks from the weighting.

**Change risk** helps reviewers decide where to focus. The [PR assessment](backend/intelligence/pr_risk.py) considers change size and the areas affected. A small patch to a sensitive component can warrant a closer review.

The quality worker supports Python, JavaScript, and TypeScript. Java, C, and C++ adapters are experimental.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/quality-dark.png">
  <img src="docs/images/quality-light.png" alt="Python scan with five findings. The duplication check passed. Test coverage and dependency vulnerabilities were not measured.">
</picture>

*Why did a score of 96/100 fail the quality gate? The scan found two high-severity issues in the sample code. The gate allows none.*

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

## Algorithm intelligence

Find functions in a codebase, inspect time and space complexity estimates, and compare implementations against a shared requirement.

In a sample benchmark, Python's `sorted()` and insertion sort both passed all 12 numeric sorting cases. **`sorted()` was faster overall**, while **insertion sort had lower peak tracked allocations**.

<details>
<summary>View the benchmark results and test conditions</summary>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/algorithm-dark.png">
  <img src="docs/images/algorithm-light.png" alt="Python sorted had a timing score of 0.306 ms and peak tracked allocations of 12,200 bytes. Insertion sort scored 1.574 ms and 8,428 bytes.">
</picture>

The Docker worker tested lists of 100, 500, and 1,000 numbers with random, sorted, reversed, and duplicate-heavy inputs. The run used seed 42 and five repetitions per case. The timing score is the geometric mean of the case medians. These measurements apply to the sampled inputs and do not establish asymptotic complexity.

</details>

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

The search fix passes CI on the pull request. If merging it creates a different commit, the team needs test results for that revision. QA verifies the merge commit, then a separate DevOps reviewer decides whether to approve the release.

| Evidence for the requested commit | Release gate |
| --- | --- |
| Tests passed only on the PR head | Blocked |
| QA verified the merge commit, DevOps approval pending | Blocked |
| Both approvals are current and all gate checks pass | Allowed |
| The deployment requests a different commit | Blocked |

A deployment job must call the [release gate action](.github/actions/samanvaya-release-gate/action.yml) and stop if it fails. Approval and successful deployment are recorded separately.

For releases spanning several PRs, enable `RELEASE_MANAGEMENT_ENABLED`, configure the trusted build workflow and test requirements, and initialize the project baseline. The team reviews a versioned release manifest and verifies each included task.

[Connect a deployment job](docs/runbooks/production-release-gate.md) · [Configure multi-PR releases](docs/runbooks/multi-pr-release-management.md) · [Rehearsal workflow](ci/examples/samanvaya-release-rehearsal.example.yml)

## Executive overview

The executive dashboard ranks projects by critical risks, then by open risks and incidents. It also shows new risks and incidents over the past 30 days.

In this fictional portfolio, **Customer Search** is one of three projects needing attention. Its sprint is 65% complete, with five open risks and one incident. A project lead can investigate the underlying work, while the CEO can print the briefing for a review meeting.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/executive-dark.png">
  <img src="docs/images/executive-light.png" alt="Executive overview of ten fictional projects. Three need attention, including Customer Search with one critical risk. Charts show daily incidents and portfolio health.">
</picture>

**Reading the metrics.** The [delivery confidence](backend/api/roles/ceo.py) figure of 80% is the average completion percentage across active sprints with available data. It measures progress to date. It does not predict the probability of an on-time release.

Authorized users can export sprint velocity, quality trends, delivery risk, and performance distribution as CSV or JSON. Each export requires a purpose and leaves an audit record.

## AI-assisted review

Samanvaya uses LangGraph to route requests to specialists for code review, QA, DevOps risk, CI logs, meeting insights, and HR assistance. Ollama runs the language model.

The optional PR review workflow checks claims against recorded observations. A report can confirm that a test failed while leaving the proposed cause open for investigation. Reviewers can inspect the evidence before acting on a suggestion.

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

### Optional AI setup

With Ollama running, download the model that matches your backend settings. The [minimal local setup](#run-locally) uses `llama3.2` by default.

```powershell
ollama pull llama3.2
ollama list
```

If you used the [example environment](backend/.env.example), run `ollama pull qwen2.5-coder:3b` instead. If you choose another model or server, update `OLLAMA_MODEL` or `OLLAMA_BASE_URL` in `backend/.env` and restart the API.

For manual multi-agent PR analysis, enable both `PR_MULTI_AGENT_INTERNAL_ENABLED` and `PR_MULTI_AGENT_MANUAL_ENABLED` in development or test.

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

The first row opens local tools after you [start the backend](#5-start-the-app). The remaining links open files in this repository.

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
