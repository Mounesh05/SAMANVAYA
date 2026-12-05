import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Input } from './Input';
import { Select } from './Select';

// The UI sweep found empty forms reaching the API: `required` only drew the asterisk.
describe('required fields', () => {
  it('reach the native input and select, so the browser blocks empty submits', () => {
    render(<form><Input label="Project ID" required /><Select label="Project" options={['A']} required /><Input label="Note" /></form>);
    expect(screen.getByLabelText(/Project ID/)).toBeRequired();
    expect(screen.getByLabelText(/^Project/, { selector: 'select' })).toBeRequired();
    expect(screen.getByLabelText('Note')).not.toBeRequired();
  });
});
