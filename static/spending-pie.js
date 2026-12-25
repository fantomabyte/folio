'use strict';
// Geometry and links are independent of the DOM, for regression testing.
const FolioPie=(()=>{
  function slices(categories,colorFor,displayNumber=n=>n){
    const rows=categories.filter(([,v])=>Number.isFinite(v)&&v>0).map(([name,value])=>[name,value,displayNumber(value)]),total=rows.reduce((s,[,,v])=>s+v,0),used=new Set();let angle=-Math.PI/2;
    return rows.map(([name,value,display],i)=>{
      let color=colorFor(name,i).toLowerCase();
      if(used.has(color)){let j=i;do{color=`hsl(${(j*137.508)%360} 66% ${48+(j%3)*8}%)`;j++;}while(used.has(color));}
      used.add(color);
      const fraction=display/total,next=angle+fraction*2*Math.PI,mid=(angle+next)/2;
      const point=a=>`${(100+94*Math.cos(a)).toFixed(6)} ${(100+94*Math.sin(a)).toFixed(6)}`;
      const path=rows.length===1?null:`M 100 100 L ${point(angle)} A 94 94 0 ${fraction>0.5?1:0} 1 ${point(next)} Z`;
      const dx=rows.length===1?0:2*Math.cos(mid),dy=rows.length===1?0:2*Math.sin(mid);
      angle=next;return {name,value,color,fraction,path,dx,dy};
    });
  }
  function link(name,start,end){return '/Transactions/?'+new URLSearchParams({category:name,start,end,spending:'true'}).toString();}
  function attach(root){
    for(const svg of root.querySelectorAll('.spending-pie svg')){
      if(svg.dataset.attached)return;svg.dataset.attached='true';
      const layer=svg.querySelector('.pie-highlight');let hovered=null,focused=null,active=null;
      const draw=()=>{const target=hovered||focused;if(target===active)return;active=target;layer.replaceChildren();if(!target)return;
        const shape=target.querySelector('path,circle').cloneNode(false);shape.setAttribute('transform',`translate(${target.dataset.dx} ${target.dataset.dy})`);layer.append(shape);
      };
      for(const anchor of svg.querySelectorAll('[data-pie-slice]')){
        anchor.addEventListener('pointerenter',()=>{hovered=anchor;draw();});
        anchor.addEventListener('pointerleave',()=>{if(hovered===anchor)hovered=null;draw();});
        anchor.addEventListener('focus',()=>{focused=anchor;draw();});
        anchor.addEventListener('blur',()=>{if(focused===anchor)focused=null;draw();});
      }
    }
  }
  function palette(theme){
    const hue=({dark:166,light:158,ocean:198,forest:91,sunset:26,contrast:60})[theme]??166;
    const offsets=[0,40,-15,24,55,8,36,-25,18,48,-7,30];
    const tones=[65,48,77,36,70,50,80,43,69,55,33,58];
    return (_,i)=>{
      const k=i%tones.length;
      const h=(hue+offsets[k]+360+Math.floor(i/tones.length)*0.73)%360;
      const light=theme==='light'?tones[k]-13:tones[k];
      return `hsl(${h} ${theme==='contrast'?88:[53,36,32,44][i%4]}% ${light}%)`;
    };
  }
  return {slices,link,attach,palette};
})();
if(typeof module!=='undefined')module.exports=FolioPie;
