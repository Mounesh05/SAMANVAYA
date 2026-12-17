function subject(xs:number[], ys:number[]) {
  let s=0; for (const x of xs) for (const y of ys) s+=x*y; return s;
}
