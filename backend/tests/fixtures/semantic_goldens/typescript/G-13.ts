function identity(xs) { return xs; }

function subject(xs:number[]) {
  const Array=identity; return Array(xs);
}
