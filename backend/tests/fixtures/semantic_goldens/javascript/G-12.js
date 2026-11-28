/**
 * @param {number[]} xs
 * @param {Function} callback
 */
function subject(xs, callback) {
  const out=[]; for(const x of xs) out.push(callback(x)); return out;
}
