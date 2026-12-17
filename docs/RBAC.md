# Samanvaya RBAC

Source of truth: `backend/core/permissions.py` (`ROLE_PERMISSIONS`), mirrored in `frontend/src/auth/permissions.js`.
Checks are by **permission, never by role name**. Data scope is enforced separately in `backend/core/authorization.py`
(organization → project membership → own/team records). The `is_admin` flag and HR designations add permissions on top of the role set.

**Team or member?** Developers, QA and DevOps on a project's team can view its pipelines, deployments, incidents and code quality. Verifying or approving a release needs direct project membership (`project_ids`); a DevOps engineer on the team can still place a hold.

## Roles and scope

| Role | Sees | Does | Never |
|---|---|---|---|
| DEVELOPER | Own tasks, PRs, own score | Moves own tasks (not to Done), opens bugs/incidents, syncs PRs | Marks own work Done, sees others' scores |
| QA | Assigned projects | Test cases, defect verification, **sign-off** of others' work in Review | Signs off own task |
| DEVOPS | Assigned projects, pipelines, deployments | Release decisions, risk config, CI analysis | People management |
| LEAD | Team (Dev/QA/DevOps on their projects) | Sprints, assign/move tasks, AI analysis, lead feedback, PR sync | HR records, PM/HR/Lead scores, completing own work, managing own reviews |
| PM | Projects they run | Projects, sprints, stories, acceptance, delivery risk | Repositories, CI, code quality, completing own work |
| HR | Organization people data | Employees, HR assessments, transfers | Engineering work items |
| CEO | Organization-wide, read mostly | Evaluation policy, bulk evaluation, management approvals | Day-to-day task moves |
| ADMIN | Accounts, teams, audit | Users, teams, assignments | Performance data, engineering work |

## Separate CEO and administrator access

[First-run setup](../backend/create_first_user.py) creates separate accounts. For older installations where the CEO also manages the platform, transfer admin access before removing it from the CEO.

1. Sign in as an administrator and open **Employees**. Choose **Make … an admin** for the employee who will manage the platform.
2. If the change is pending, wait for a second eligible administrator to approve it. When no second approver is available, the system applies the change directly and records the exception in the audit log.
3. Have the new administrator sign in, confirm access to the admin controls in **Employees**, and choose **Remove admin rights from …** for the CEO. Complete any required approval.
4. Check the audit log and confirm that the CEO retains access to the executive dashboard and reports.

Only administrators can grant or remove admin rights. The [employee change service](../backend/domain/services/employee_change_service.py) prevents removal or deactivation of the last active administrator. To restore access, grant admin rights through **Employees** and complete any required approval.

## Tenant boundary

Every read and write is limited to the caller's organisation (`org_id`), whatever the role. CEO, HR and admin "see everything" means everything **in their organisation**. Teams carry `org_id` (`scripts/backfill_team_org.py` sets it on older teams). Records of another organisation answer 404, so their existence isn't revealed. `tests/test_cross_org_leak_sweep.py` calls every GET route as every role of a second organisation with the first one's ids, and fails on any leak. It includes a positive control so a broken sweep can't pass. Write routes are covered by targeted tests, not by the sweep.

## Separation-of-duty rules

- **Four-eyes on completion:** nobody moves their own task or story to Done, Leads and PMs included. QA sign-off or another Lead/PM completes it. Stories follow the same workflow engine as tasks: no skipped steps, every move recorded. A merged PR also completes it, but only if a teammate with project access (usually the Lead) merged or approved it. A PR merged by its own author with no approval leaves the task in Review.
- **Automation acts as "github", only on evidence:** a push by the assignee naming a TSK-ID starts or resumes the task. Reviews move a task only if the reviewer is a Samanvaya user with access to the project and isn't the PR author. A CI or deployment failure sends work in Review to *Changes Requested* with the feedback, notifies the assignee and opens a defect. The AI review does the same, without a defect, only when it completed, rated the change high or critical risk, and every critical issue cites a real analyzer finding. A green run completes QA/DevOps tasks only when every Actions run on that commit passed; developer tasks complete on a teammate-approved merge. A Lead/PM can override by moving the task, except completing their own. Reaching Done recomputes the quarter score of the assignee and of whoever signed it off (no AI call; bursts coalesce).
- **Scoring 90+10:** evidence gives up to 90 points and reviewer feedback up to 10. With no recorded work, the score is withheld (`status: insufficient_evidence`, grade `N/A`). Reviewers alone can't produce a score.
- **The 90 is role-based** (`ROLE_AREAS` in `backend/intelligence/contribution_credit.py`), weights before scaling to 90:

  | Role | Areas |
  |---|---|
  | DEVELOPER | Accepted tasks 45, merged work approved by a teammate 30, teammates' PRs reviewed 25 |
  | QA | Work passed or sent back in Review 40, test cases run and confirmed defects 40, accepted tasks 20 |
  | DEVOPS | Accepted tasks 40, incidents resolved 30, releases approved or held 30 |
  | LEAD | Accepted tasks per team member 40, work signed off, reviewed or merged 30, blocked work unblocked 30 |

  Each area is measured against the work that was available, split equally between people in the same role, up to a quarterly cap. Nothing to do (no incidents, nothing blocked) isn't counted against anyone. Evidence that can't be read is left out and lowers confidence. Passing and failing work count the same, an item counts once, and nobody earns credit for handling their own work.
- Submitted reviewer feedback can be corrected for 24 hours, then it is final. A Lead can't request, read or cancel the reviews about themselves; a PM or another Lead on a shared project does.

## Unassigned permissions (reserved)

`MANAGE_SETTINGS`, `MANAGE_INTEGRATIONS`, `MANAGE_CANDIDATES`, `VIEW_COMPENSATION`, `VIEW_GRIEVANCES`, `VIEW_OWN_SUBMITTED_FEEDBACK` are defined but used by no route. `MANAGE_GLOBAL_RISK_CONFIG`, `MANAGE_HR_DESIGNATIONS` and `UPDATE_EMPLOYMENT_RECORDS` come only from the admin flag or an HR designation.

## Matrix

Generated from `ROLE_PERMISSIONS`. After changing permissions, regenerate it (run in `backend/`):
`python -c "from core.permissions import ROLE_PERMISSIONS as R, Permission as P; [print('|',p.value,'|',' | '.join('✓' if p in R[r] else '' for r in R),'|') for p in dict.fromkeys(P)]"`

| Permission | DEVELOPER | LEAD | PM | QA | DEVOPS | HR | CEO | ADMIN |
|---|---|---|---|---|---|---|---|---|
| VIEW_OWN_DATA | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| VIEW_TEAM_DATA |  | ✓ |  |  |  |  |  |  |
| VIEW_PROJECT_DATA |  |  | ✓ | ✓ | ✓ |  |  |  |
| VIEW_ORGANIZATION_DATA |  |  |  |  |  |  | ✓ |  |
| VIEW_ALL_DATA |  |  |  |  |  |  | ✓ |  |
| VIEW_EMPLOYEE_DIRECTORY |  |  |  |  |  | ✓ |  | ✓ |
| VIEW_EMPLOYEE_PROFILE |  |  |  |  |  | ✓ |  |  |
| VIEW_ORG_CHART |  |  |  |  |  | ✓ |  |  |
| VIEW_PERFORMANCE_OUTCOMES |  |  |  |  |  | ✓ |  |  |
| VIEW_HR_PERFORMANCE_ASSESSMENT |  |  |  |  |  | ✓ | ✓ |  |
| CREATE_HR_PERFORMANCE_ASSESSMENT |  |  |  |  |  | ✓ |  |  |
| SUBMIT_HR_PERFORMANCE_ASSESSMENT |  |  |  |  |  | ✓ |  |  |
| REVIEW_HUMAN_EVALUATION_COMPLETENESS |  |  |  |  |  | ✓ | ✓ |  |
| MANAGE_EVALUATION_POLICY |  |  |  |  |  |  | ✓ |  |
| CREATE_EMPLOYEE |  |  |  |  |  | ✓ |  |  |
| UPDATE_EMPLOYEE_PROFILE |  |  |  |  |  | ✓ |  |  |
| DEACTIVATE_EMPLOYEE |  |  |  |  |  | ✓ |  |  |
| VIEW_TRANSFER_REQUESTS |  |  |  |  |  | ✓ |  |  |
| REVIEW_TRANSFER_REQUEST |  |  |  |  |  | ✓ |  |  |
| UPDATE_EMPLOYMENT_RECORDS |  |  |  |  |  |  |  |  |
| MANAGE_CANDIDATES |  |  |  |  |  |  |  |  |
| VIEW_COMPENSATION |  |  |  |  |  |  |  |  |
| VIEW_GRIEVANCES |  |  |  |  |  |  |  |  |
| REQUEST_TRANSFER | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| APPROVE_TRANSFER_AS_MANAGER |  | ✓ | ✓ |  |  |  | ✓ |  |
| APPROVE_TRANSFER_AS_MANAGEMENT |  |  |  |  |  |  | ✓ |  |
| REVIEW_TRANSFER_HR |  |  |  |  |  | ✓ |  |  |
| EXECUTE_TRANSFER |  |  |  |  |  | ✓ |  |  |
| REQUEST_APPROVAL |  | ✓ | ✓ |  |  |  | ✓ |  |
| VIEW_OWN_PERFORMANCE | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| VIEW_TEAM_PERFORMANCE |  | ✓ |  |  |  |  |  |  |
| VIEW_PROJECT_PERFORMANCE |  |  | ✓ |  |  |  |  |  |
| VIEW_ORGANIZATION_PERFORMANCE |  |  |  |  |  |  | ✓ |  |
| VIEW_AI_EVALUATION | ✓ | ✓ | ✓ | ✓ | ✓ |  | ✓ |  |
| TRIGGER_AI_EVALUATION |  | ✓ |  |  |  |  |  |  |
| TRIGGER_BULK_EVALUATION |  |  |  |  |  |  | ✓ |  |
| SUBMIT_LEAD_FEEDBACK |  | ✓ |  |  |  |  |  |  |
| SUBMIT_PM_FEEDBACK |  |  | ✓ |  |  |  |  |  |
| SUBMIT_QA_FEEDBACK |  |  |  | ✓ |  |  |  |  |
| SUBMIT_DEVOPS_FEEDBACK |  |  |  |  | ✓ |  |  |  |
| SUBMIT_HR_FEEDBACK |  |  |  |  |  | ✓ |  |  |
| SUBMIT_CEO_FEEDBACK |  |  |  |  |  |  | ✓ |  |
| VIEW_OWN_SUBMITTED_FEEDBACK |  |  |  |  |  |  |  |  |
| VIEW_ROLE_FEEDBACK | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| CREATE_PROJECT |  |  | ✓ |  |  |  |  |  |
| CREATE_TASK | ✓ | ✓ | ✓ |  |  |  |  |  |
| CREATE_SPRINT |  | ✓ | ✓ |  |  |  |  |  |
| CREATE_STORY | ✓ | ✓ | ✓ |  |  |  |  |  |
| CREATE_TEAM |  |  |  |  |  |  |  | ✓ |
| CREATE_BUG | ✓ | ✓ |  | ✓ | ✓ |  |  |  |
| CREATE_INCIDENT | ✓ |  |  | ✓ | ✓ |  | ✓ |  |
| VIEW_INCIDENTS |  | ✓ | ✓ |  | ✓ |  | ✓ |  |
| TRIAGE_INCIDENT |  | ✓ | ✓ |  | ✓ |  |  |  |
| USE_ENGINEERING_INTELLIGENCE | ✓ | ✓ | ✓ | ✓ | ✓ |  |  |  |
| APPROVE_ENGINEERING_CONTRACTS |  | ✓ | ✓ |  |  |  |  |  |
| MOVE_TASK |  | ✓ | ✓ |  |  |  |  |  |
| TRANSITION_TASK | ✓ | ✓ | ✓ | ✓ | ✓ |  |  |  |
| ACCEPT_STORY |  | ✓ | ✓ |  |  |  |  |  |
| SIGN_OFF_WORK |  |  |  | ✓ |  |  |  |  |
| RECORD_RELEASE_DECISION |  |  |  |  | ✓ |  |  |  |
| MANAGE_TEST_CASES |  |  |  | ✓ |  |  |  |  |
| VERIFY_DEFECTS |  |  |  | ✓ |  |  |  |  |
| VIEW_DEFECTS | ✓ | ✓ | ✓ | ✓ | ✓ |  | ✓ |  |
| VIEW_CODE_QUALITY | ✓ | ✓ |  | ✓ | ✓ |  |  |  |
| MANAGE_TEST_AUTOMATION |  | ✓ |  | ✓ | ✓ |  |  |  |
| MANAGE_REPOSITORY_LINK |  | ✓ |  |  | ✓ |  |  |  |
| VIEW_PIPELINES |  | ✓ |  | ✓ | ✓ |  |  |  |
| VIEW_DEPLOYMENTS |  | ✓ |  |  | ✓ |  |  |  |
| ANALYZE_DEPLOYMENT_RISK |  | ✓ |  |  | ✓ |  |  |  |
| MANAGE_RISK_CONFIG |  | ✓ | ✓ |  | ✓ |  |  |  |
| MANAGE_GLOBAL_RISK_CONFIG |  |  |  |  |  |  |  |  |
| CLEAR_RISK_CACHE |  |  |  |  | ✓ |  |  |  |
| SYNC_REPOSITORY_PRS |  | ✓ |  |  |  |  |  |  |
| ANALYZE_SPRINT_RISK |  | ✓ | ✓ |  |  |  |  |  |
| TRIGGER_CODE_ANALYSIS |  | ✓ |  | ✓ | ✓ |  |  |  |
| ANALYZE_CICD_LOGS | ✓ | ✓ |  | ✓ | ✓ |  |  |  |
| ANALYZE_PR_RISK | ✓ | ✓ |  | ✓ | ✓ |  |  |  |
| SYNC_PR | ✓ |  |  |  |  |  |  |  |
| MANAGE_USERS |  |  |  |  |  |  |  | ✓ |
| MANAGE_TEAMS |  |  |  |  |  |  |  | ✓ |
| MANAGE_EMPLOYEES |  |  |  |  |  | ✓ |  | ✓ |
| ASSIGN_TEAM_LEAD |  |  |  |  |  |  |  | ✓ |
| ASSIGN_PROJECT |  |  |  |  |  |  |  | ✓ |
| VIEW_AUDIT_LOGS |  |  |  |  |  | ✓ | ✓ | ✓ |
| EXPORT_DATA |  |  | ✓ |  |  | ✓ | ✓ |  |
| MANAGE_SETTINGS |  |  |  |  |  |  |  |  |
| MANAGE_HR_DESIGNATIONS |  |  |  |  |  |  |  |  |
| MANAGE_INTEGRATIONS |  |  |  |  |  |  |  |  |
