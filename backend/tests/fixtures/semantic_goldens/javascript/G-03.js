/**
 * @param {number[]} xs
 * @param {number[]} ys
 */
function subject(xs, ys) {
  let s=0; for (const x of xs) for (const y of ys) s+=x*y; return s;
}
