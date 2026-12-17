function sortRange(xs, lo, hi) {
  if (hi-lo<=1) return;
  const mid=Math.floor((lo+hi)/2);
  sortRange(xs,lo,mid);
  sortRange(xs,mid,hi);
  const buffer=[];
  let i=lo,j=mid;
  while(i<mid && j<hi) {
    if(xs[i]<=xs[j]) {buffer.push(xs[i]);i++;} else {buffer.push(xs[j]);j++;}
  }
  while(i<mid) {buffer.push(xs[i]);i++;}
  while(j<hi) {buffer.push(xs[j]);j++;}
  for(let k=0;k<buffer.length;k++) xs[lo+k]=buffer[k];
}

/**
 * @param {number[]} xs
 */
function subject(xs) {
  sortRange(xs,0,xs.length);
}
