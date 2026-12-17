function subject(xs:number[]) {
  let s=0; for(const x of xs) if(xs.includes(x)) s++; return s;
}
