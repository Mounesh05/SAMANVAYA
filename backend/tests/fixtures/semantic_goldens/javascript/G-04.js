/**
 * @param {number} n
 */
function subject(n) {
  let s=0; for(let i=0;i<n;i++) for(let j=0;j<i;j++) s++; return s;
}
