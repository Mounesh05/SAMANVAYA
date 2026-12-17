import { describe, expect, it } from 'vitest';
import { fallbackMessage } from './client';

describe('fallbackMessage', () => {
  it('turns unexplained failures into plain words, never raw library text', () => {
    expect(fallbackMessage(undefined, new Error('Network Error'))).toMatch(/could not be reached/);
    expect(fallbackMessage(undefined, Object.assign(new Error('timeout of 180000ms exceeded'), { code: 'ECONNABORTED' }))).toMatch(/too long/);
    expect(fallbackMessage(503, new Error('Request failed with status code 503'))).toMatch(/error 503/);
    expect(fallbackMessage(404, new Error('x'))).toMatch(/not found/);
    expect(fallbackMessage(429, new Error('x'))).toMatch(/Too many requests/);
    expect(fallbackMessage(403, new Error('x'))).toBe('You do not have permission for this action');
  });
});
