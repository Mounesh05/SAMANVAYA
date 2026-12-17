/**
 * @param {number} n
 */
function subject(n) {
  let s=0; while(n>1){n=Math.floor(n/2); s++;} return s;
}
