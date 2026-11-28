/**
 * @param {number} n
 */
function subject(n) {
  if(n<=1) return n; return subject(n-1)+subject(n-2);
}
