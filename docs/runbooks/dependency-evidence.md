# Automated dependency evidence

Connect the GitHub repository to a Samanvaya project and open **Dependency evidence** on the GitHub Integration page. The panel discovers manifest locations and existing workflow producers at the default branch revision. Review the selected branches, schedule, artifact retention, workflow permissions and SHA-256 before approving.

## Set up collection

1. Configure the existing backend GitHub read integration with repository Contents, Actions and Pull requests read permissions. Collection needs outbound GitHub API access and outbound HTTPS to GitHub artifact storage.
2. Automatic setup PR creation uses `GITHUB_TOKEN`, which then needs Contents, Workflows and Pull requests write permissions. To keep the always-on token read-only, set a separate repository-scoped `GITHUB_EVIDENCE_SETUP_TOKEN` with those write permissions instead; it takes precedence.
3. In **Dependency evidence**, review the YAML and select **Approve reviewed workflow**. For manual installation, copy the YAML, add `.github/workflows/samanvaya-evidence.yml` on a new branch, open a pull request, and register its number in the panel.
4. Have the repository owner or an authorized repository administrator review and merge the setup PR through the normal GitHub process. Samanvaya checks the PR, the single workflow file it added, its exact fingerprint on the default branch, and the active Actions workflow.
5. Run the workflow on an approved branch or wait for its next push or scheduled run. Use **Synchronize evidence** to reconcile immediately. Startup and periodic reconciliation also collect eligible completed runs while the artifacts are available.
6. Open the evidence details to inspect the component, manifest hashes, auditor version, GitHub run, attempt and artifact digest. Start a new Code Quality analysis at the audited commit to see applicable advisories and grounded recommendations.

## Workflow shape

The preview contains the complete workflow. This excerpt shows the trigger and permission policy for a repository that selected two branches and a weekly schedule.

```yaml
name: Samanvaya Dependency Evidence
on:
  push:
    branches: ["main", "testing"]
  pull_request:
    branches: ["main", "testing"]
  workflow_dispatch:
  schedule:
    - cron: "0 4 * * 1"
permissions:
  contents: read
```

The discovery job reads regular Git blobs at the exact checkout revision and emits a bounded component matrix. Each component job audits in a temporary directory and publishes an artifact named `dependency-advisories-<component>-<run>-<attempt>` with `quality-evidence.json` and its native report. Operational failures and skipped inputs have explicit states. Scheduled runs execute on the repository’s default branch.

## Coverage and trust

- Python requirements files are measured as exact pins only. Unpinned requirements, markers and requirements options can leave coverage partial or unavailable. Supported PEP 751 locks provide verified package versions for a resolved inventory. Pipenv, Poetry, uv, PDM and unsupported lock environments are reported as unsupported.
- npm uses validated package and lock files, including verified workspace packages. It audits the lock inventory through the public npm registry with scripts disabled. Yarn, pnpm, Bun, npm shrinkwrap and unsupported input sources are reported explicitly.
- The collection API binds a project and organization to a GitHub repository ID, workflow path and fingerprint, allowed branches, revision, run attempt and GitHub-reported archive digest. Pull request runs are visible in GitHub and supply no trusted scoring evidence. Workflow changes require review and reapproval.
- Verified partial findings can affect applicable scoring. A partial report with zero findings leaves dependency coverage unmeasured. Historical Code Quality runs retain their saved evidence.

## Scope applicability

A Code Quality analysis uses only the dependency components that govern its analysed files (rule `nearest-manifest-v1`, `backend/domain/services/dependency_scope.py`):

- `pip-audit` components govern Python sources and `npm-audit` components govern JavaScript and TypeScript sources.
- A component's roots are the directories of its declaring manifests: `requirements*.txt` or `pylock.toml`, or the outer `package.json` plus every verified npm workspace `package.json`. The repository root is a valid root.
- A file is governed by the deepest root of its ecosystem that contains it. Every component and every unsupported or ambiguous manifest at that depth applies. A supported and an unsupported declaration in the same directory therefore make the scope partial.
- Whole-repository analysis applies every component. Directory, file, mixed and PR analyses apply the union of the components governing their files, each once.
- A file without a governing manifest leaves dependencies unmeasured for that scope. A component outside the scope is not scored. The report lists it as not applicable, with its package record count for context.

Dependency evidence for a scope is `complete` when every applicable component has a complete audit from a successful run, every analysed file is governed, and no unsupported input applies. It is `partial` when some applicable components have verified reports. Otherwise it is `unmeasured`. Only `complete` removes the isolated worker's dependency skip. An unmeasured dependency dimension adds no risk points under the existing policy, and the report labels this as not measured rather than as a zero-vulnerability result. A component finding shows exposure of the component. It does not show that a particular file imports or reaches the package.

PR comparisons use receipts for each exact revision independently. Evidence for the current default branch is never reused for historical revisions. When evidence differs between the two revisions, the tool sets differ, so the delta and the finding changes are withheld.
- MongoDB stores project policies in `dependency_collection_configs` and verified run receipts in `dependency_collection_receipts`. A renewable workflow configuration does not change previously created quality reports. The active configuration determines what a new analysis can use.

The project-scoped API is under `/api/github/projects/{project_id}/dependency-evidence`. Use the base route for status and `POST` on `/preview`, `/approve` and `/sync` for the corresponding actions.

## Implementation map

- `backend/integrations/github/dependency_inventory.py` and `dependency_manifest.py` validate the Git tree and classify inputs. `dependency_workflow.py` and `dependency_audit_runner.py` render the GitHub Actions workflow and run the audits.
- `backend/domain/services/dependency_collection.py` owns approval, reconciliation and receipts. `backend/api/routes/dependency_collection.py` exposes project-scoped operations. The GitHub client, artifact importer and application startup provide transport, verification and scheduling.
- `backend/domain/services/code_quality_service.py` attaches eligible dependencies to the existing analysis evidence. The quality interpretation and advisory modules carry verified observations into recommendations.
- `frontend/src/pages/github/DependencyEvidenceSettings.jsx` presents configuration and receipt details. The Code Quality run detail presents applied advisories and partial coverage.
