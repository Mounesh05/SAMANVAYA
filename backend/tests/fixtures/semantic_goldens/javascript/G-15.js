/**
 * @param {number} n
 */
function subject(n) {
  let s=0; while(n>1){if(n%2===0) n=Math.floor(n/2); else n=3*n+1; s++;} return s;
}
