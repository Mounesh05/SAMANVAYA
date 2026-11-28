/**
 * @param {number[]} xs
 * @param {number[]} ys
 */
function subject(xs, ys) {
  let s=0; for (const x of xs) s+=x; for (const y of ys) s+=y; return s;
}
