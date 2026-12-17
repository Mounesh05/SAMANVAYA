import apiClient from './client';

export const rolesApi = {
  // Developer
  getDeveloperDashboard: async () => {
    return apiClient.get('/role/developer/dashboard');
  },
  getMyTasks: async () => {
    return apiClient.get('/role/developer/my-tasks');
  },
  getMyPRs: async () => {
    return apiClient.get('/role/developer/my-prs');
  },

  // Lead
  getLeadDashboard: async () => {
    return apiClient.get('/role/lead/dashboard');
  },
  getTeamOverview: async () => {
    return apiClient.get('/role/lead/team');
  },
  getReviewQueue: async () => {
    return apiClient.get('/role/lead/review-queue');
  },

  // PM
  getPMDashboard: async () => {
    return apiClient.get('/role/pm/dashboard');
  },

  getPMBlockedWork: (group, offset, limit) =>
    apiClient.get('/role/pm/blocked-work', { params: { group, offset, limit } }),
  getPMProjects: async (orgId) => {
    return apiClient.get('/role/pm/projects', { params: orgId ? { org_id: orgId } : {} });
  },
  getProjectHealth: async (projectId) => {
    return apiClient.get(`/role/pm/project/${projectId}/health`);
  },
  getPMRisks: async () => {
    return apiClient.get('/role/pm/risks');
  },

  // CEO
  getCEODashboard: async () => {
    return apiClient.get('/role/ceo/dashboard');
  },
  getExecutionHealth: async (orgId) => {
    return apiClient.get('/role/ceo/execution-health', { params: orgId ? { org_id: orgId } : {} });
  },
  getCriticalRisks: async (orgId) => {
    return apiClient.get('/role/ceo/critical-risks', { params: orgId ? { org_id: orgId } : {} });
  },

  // HR
  getHRDashboard: async () => {
    return apiClient.get('/role/hr/dashboard');
  },
  getHREmployees: async () => {
    return apiClient.get('/role/hr/employees');
  },

  // QA
  getQADashboard: async () => {
    return apiClient.get('/role/qa/dashboard');
  },
  getTestHealth: async () => {
    return apiClient.get('/role/qa/test-health');
  },
  getBugs: async () => {
    return apiClient.get('/role/qa/bugs');
  },

  // DevOps
  getDevOpsDashboard: async () => {
    return apiClient.get('/role/devops/reporting/dashboard');
  },
  getPipelines: async (params) => {
    return apiClient.get('/role/devops/reporting/pipelines', { params });
  },
  getWorkflowAttempt: (params) => apiClient.get('/role/devops/reporting/workflow-attempt', { params }),
  analyzeWorkflowAttempt: (params) => apiClient.post('/role/devops/reporting/workflow-attempt/analyze', null, { params }),
  getDeployments: async (params) => {
    return apiClient.get('/role/devops/reporting/deployments', { params });
  },
};
