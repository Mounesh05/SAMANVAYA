function subject(xs:number[]) {
  const rest=xs.slice(); const out=[]; while(rest.length){rest.sort(); out.push(rest.pop());} return out;
}
