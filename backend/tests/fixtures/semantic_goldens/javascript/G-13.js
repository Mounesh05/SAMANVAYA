function identity(xs) { return xs; }

/**
 * @param {number[]} xs
 */
function subject(xs) {
  const Array=identity; return Array(xs);
}
