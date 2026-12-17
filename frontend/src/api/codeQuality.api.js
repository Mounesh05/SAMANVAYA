import apiClient from './client';

export const codeQualityApi = {
  startAnalysis: async (data) => {
    return apiClient.post('/code-quality/analyze', data);
  },

  getRun: async (runId) => {
    return apiClient.get(`/code-quality/runs/${runId}`);
  },

  cancelRun: (runId) => apiClient.post(`/code-quality/runs/${runId}/cancel`),

  // CQ-30: retry only the AI interpretation of a finished report.
  retryAiInterpretation: async (runId) => {
    return apiClient.post(`/code-quality/runs/${runId}/ai-retry`);
  },

  getDiscoveredFunctions: async (runId, params = {}) => {
    return apiClient.get(`/code-quality/runs/${runId}/functions`, { params });
  },

  getRunFindings: async (runId, params = {}) => {
    return apiClient.get(`/code-quality/runs/${runId}/findings`, { params });
  },

  getLatestRun: async (repositoryId) => {
    return apiClient.get(`/code-quality/repositories/${repositoryId}/latest`);
  },

  getHistory: async (repositoryId, limit = 20) => {
    return apiClient.get(`/code-quality/repositories/${repositoryId}/history`, {
      params: { limit },
    });
  },

  getBranches: async (repositoryId) => {
    return apiClient.get(`/code-quality/repositories/${repositoryId}/branches`);
  },

  getRepositoryFiles: async (repositoryId, ref = null) => {
    return apiClient.get(`/code-quality/repositories/${repositoryId}/files`, {
      params: ref ? { ref } : {},
    });
  },

  getPullRequests: async (repositoryId, state = 'all') => {
    return apiClient.get(`/code-quality/repositories/${repositoryId}/pull-requests`, {
      params: { state },
    });
  },
};
