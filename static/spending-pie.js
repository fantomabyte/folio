'use strict';
// Geometry and links are independent of the DOM, for regression testing.
const FolioPie=(()=>{
  function slices(categories,colorFor){
    const rows=categories.filter(([,v])=>Number.isFinite(v)&&v>0),total=rows.reduce((s,[,v])=>s+v,0),used=new Set();let angle=-Math.PI/2;
    return rows.map(([name,value],i)=>{
      let color=colorFor(name).toLowerCase();
      if(used.has(color)){let j=i;do{color=`hsl(${(j*137.508)%360} 66% ${48+(j%3)*8}%)`;j++;}while(used.has(color));}
      used.add(color);
      const fraction=value/total,next=angle+fraction*2*Math.PI;
      const point=a=>`${(100+94*Math.cos(a)).toFixed(6)} ${(100+94*Math.sin(a)).toFixed(6)}`;
      const path=rows.length===1?null:`M 100 100 L ${point(angle)} A 94 94 0 ${fraction>0.5?1:0} 1 ${point(next)} Z`;
      angle=next;return {name,value,color,fraction,path};
    });
  }
  function link(name,start,end){return '/Transactions/?'+new URLSearchParams({category:name,start,end,spending:'true'}).toString();}
  return {slices,link};
})();
if(typeof module!=='undefined')module.exports=FolioPie;
