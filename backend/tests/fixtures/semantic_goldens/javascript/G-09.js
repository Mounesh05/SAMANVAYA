/**
 * @param {number} n
 */
function subject(n) {
  if(n<=1) return 1; return 1+subject(Math.floor(n/2));
}
