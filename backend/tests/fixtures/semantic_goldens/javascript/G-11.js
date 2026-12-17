/**
 * @param {Map<number,number[]>} graph
 * @param {number} start
 */
function subject(graph, start) {
  const seen=new Set([start]); const queue=[start]; while(queue.length){const u=queue.pop(); for(const v of graph.get(u)){if(!seen.has(v)){seen.add(v);queue.push(v);}}} return seen;
}
