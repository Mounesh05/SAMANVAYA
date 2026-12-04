import { expect, it } from 'vitest';
import { fixtureFormFromContract, fixturePayload } from '../pages/algorithm-intelligence/FunctionFixtures';

it('turns an approved contract into a form that submits the same cases', () => {
  const doc = { contract: { name: 'qa_add_pair_v1', version: '1', mutation: 'forbidden' },
    datasets: [{ id: 'two_numbers', args: [1, 2], expected: 3 }, { id: 'mixed', args: ['a', [1], { k: null }, true, null], expected: null }] };
  const payload = fixturePayload(fixtureFormFromContract(doc));
  expect(payload.contract).toMatchObject(doc.contract);
  expect(payload.datasets).toEqual(doc.datasets);
});
