/**
 * @param {number} n
 * @param {Map<number,number>} memo
 */
function subject(n, memo) {
  if(memo.has(n)) return memo.get(n); if(n<=1) return 1; const result=subject(n-1,memo)+subject(n-2,memo); memo.set(n,result); return result;
}
