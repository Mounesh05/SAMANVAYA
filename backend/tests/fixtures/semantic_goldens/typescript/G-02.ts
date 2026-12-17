function subject(xs:number[], ys:number[]) {
  let s=0; for (const x of xs) s+=x; for (const y of ys) s+=y; return s;
}
