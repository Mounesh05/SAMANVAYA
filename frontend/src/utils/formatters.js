export function formatScore(score, decimals = 1) {
  if (score === null || score === undefined) return '—';
  const num = Number(score);
  return isNaN(num) ? String(score) : `${num.toFixed(decimals)}%`;
}

export function formatNumber(num) {
  if (num === null || num === undefined) return '0';
  return Number(num).toLocaleString('en-US');
}

export function getGradeColor(grade) {
  switch (String(grade).toUpperCase()) {
    case 'A':
    case 'A+':
      return 'var(--success)';
    case 'B':
    case 'B+':
      return 'var(--primary)';
    case 'C':
    case 'C+':
      return 'var(--warning)';
    case 'D':
    case 'F':
      return 'var(--danger)';
    default:
      return 'var(--text-muted)';
  }
}

export function getRiskColor(riskLevel) {
  switch (String(riskLevel).toUpperCase()) {
    case 'CRITICAL':
      return 'var(--danger)';
    case 'HIGH':
      return 'var(--viz-serious)';
    case 'MEDIUM':
      return 'var(--warning)';
    case 'LOW':
      return 'var(--success)';
    default:
      return 'var(--text-muted)';
  }
}

export function getStatusColor(status) {
  switch (String(status).toLowerCase()) {
    case 'done':
    case 'completed':
    case 'success':
      return 'var(--success)';
    case 'in_progress':
    case 'running':
      return 'var(--primary)';
    case 'review':
    case 'pending':
      return 'var(--purple)';
    case 'changes_requested':
    case 'blocked':
    case 'failed':
      return 'var(--danger)';
    case 'todo':
    default:
      return 'var(--text-muted)';
  }
}

export function truncate(str, maxLen = 40) {
  if (!str) return '';
  return str.length > maxLen ? `${str.slice(0, maxLen)}...` : str;
}
