export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '/api';

export const ROLES = {
  DEVELOPER: 'DEVELOPER',
  LEAD: 'LEAD',
  PM: 'PM',
  QA: 'QA',
  DEVOPS: 'DEVOPS',
  HR: 'HR',
  CEO: 'CEO',
  ADMIN: 'ADMIN',
};

export const ROLE_LABELS = {
  [ROLES.DEVELOPER]: 'Software Engineer',
  [ROLES.LEAD]: 'Tech Lead',
  [ROLES.PM]: 'Product Manager',
  [ROLES.QA]: 'QA Engineer',
  [ROLES.DEVOPS]: 'DevOps Engineer',
  [ROLES.HR]: 'People & Culture (HR)',
  [ROLES.CEO]: 'Executive (CEO)',
  [ROLES.ADMIN]: 'Platform Administrator',
};

// An empty designation represents an HR generalist.
export const HR_DESIGNATION_LABELS = {
  HR_MANAGER: 'HR Manager',
  RECRUITER: 'Recruiter',
  HR_OPERATIONS: 'HR Operations',
  HRBP: 'HR Business Partner',
  EMPLOYEE_RELATIONS: 'Employee Relations',
  COMPENSATION_BENEFITS: 'Compensation & Benefits',
};

export function designationLabel(designation) {
  return HR_DESIGNATION_LABELS[designation] || designation || '';
}

export const ROLE_COLORS = {
  [ROLES.DEVELOPER]: 'var(--indigo)',
  [ROLES.LEAD]: 'var(--primary)',
  [ROLES.PM]: 'var(--cyan)',
  [ROLES.QA]: 'var(--success)',
  [ROLES.DEVOPS]: 'var(--warning)',
  [ROLES.HR]: 'var(--danger)',
  [ROLES.CEO]: 'var(--purple)',
  [ROLES.ADMIN]: 'var(--text-muted)',
};

export const TASK_STATUS = {
  TODO: 'todo',
  IN_PROGRESS: 'in_progress',
  REVIEW: 'review',
  CHANGES_REQUESTED: 'changes_requested',
  DONE: 'done',
  BLOCKED: 'blocked',
};

export const STATUS_LABELS = {
  draft: 'Draft',
  [TASK_STATUS.TODO]: 'To Do',
  [TASK_STATUS.IN_PROGRESS]: 'In Progress',
  [TASK_STATUS.REVIEW]: 'Review',
  [TASK_STATUS.CHANGES_REQUESTED]: 'Changes Requested',
  [TASK_STATUS.DONE]: 'Done',
  [TASK_STATUS.BLOCKED]: 'Blocked',
};
