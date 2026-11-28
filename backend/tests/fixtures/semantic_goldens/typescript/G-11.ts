function subject(graph:Map<number,number[]>, start:number) {
  const seen=new Set([start]); const queue=[start]; while(queue.length){const u=queue.pop(); for(const v of graph.get(u)){if(!seen.has(v)){seen.add(v);queue.push(v);}}} return seen;
}
