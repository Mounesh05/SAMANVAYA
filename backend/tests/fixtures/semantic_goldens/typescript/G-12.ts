function subject(xs:number[], callback:Function) {
  const out=[]; for(const x of xs) out.push(callback(x)); return out;
}
