// Draws the sync-button icon options shown in preview.html (node gen-options.js writes them as SVG files).
// Icon options on a 100 grid. Stairs = steps.lan's glyph at its own size. arc(): an arc with a filled arrowhead.
const R=x=>+x.toFixed(2);
function pt(cx,cy,r,a){const t=a*Math.PI/180;return [cx+r*Math.sin(t),cy-r*Math.cos(t)];}
function arc(cx,cy,r,a0,a1,w,col,hs=2.3){   // clockwise from a0 to a1 (deg from 12 o'clock); head at a1
  const h=w*hs, back=h/r*180/Math.PI*0.8, e=a1-back;         // stop the line under the head
  const [x0,y0]=pt(cx,cy,r,a0),[x1,y1]=pt(cx,cy,r,e);
  const big=(e-a0)>180?1:0;
  const tip=pt(cx,cy,r,a1+back*0.35), [bx,by]=pt(cx,cy,r,e);
  const t=(e)*Math.PI/180, nx=Math.sin(t), ny=-Math.cos(t);   // radial direction
  const p1=[bx+nx*h*0.62,by+ny*h*0.62], p2=[bx-nx*h*0.62,by-ny*h*0.62];
  return `<path d="M${R(x0)} ${R(y0)}A${r} ${r} 0 ${big} 1 ${R(x1)} ${R(y1)}" fill="none" stroke="${col}" stroke-width="${w}" stroke-linecap="round"/>`+
         `<path d="M${R(tip[0])} ${R(tip[1])}L${R(p1[0])} ${R(p1[1])}L${R(p2[0])} ${R(p2[1])}Z" fill="${col}" stroke="${col}" stroke-width="${R(w*0.35)}" stroke-linejoin="round"/>`;
}
const sync=(cx,cy,r,w,col,hs=1.9)=>arc(cx,cy,r,35,150,w,col,hs)+arc(cx,cy,r,215,330,w,col,hs);
const stairs=(col='#fff',t='translate(4 4) scale(3.83)',w=2)=>`<g transform="${t}" fill="none" stroke="${col}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"><path d="M3 20h5v-5h5v-5h5V5h3"/></g>`;
const small='translate(21.2 20) scale(2.4)';
const PINK='#ad1457';
const OPTS=[
 {id:'badge',bg:PINK,l:'Staircase with a white sync badge in the empty corner',
  art:stairs()+`<circle cx="27" cy="29" r="20" fill="#fff"/>`+sync(27,29,11.5,3.6,PINK,1.9)},
 {id:'corner',bg:PINK,l:'Staircase with white sync arrows in the empty corner',
  art:stairs()+sync(25,27,15,5.2,'#fff')},
 {id:'ring',bg:PINK,l:'Staircase inside a ring of sync arrows',
  art:sync(50,50,37,5.6,'#fff')+stairs('#fff',small,2.6)},
 {id:'dot',bg:PINK,l:'Staircase with a deep-pink sync badge bottom-right, like an app badge',
  art:stairs()+`<circle cx="74" cy="74" r="19" fill="#6d0c37" stroke="#fff" stroke-width="3"/>`+sync(74,74,10.5,3.6,'#fff',1.9)},
 {id:'blush',bg:PINK,l:'Two-tone: white staircase, light-pink arrows',
  art:stairs()+sync(25,27,15,5.2,'#f8bbd0')},
 {id:'glow',bg:'url(#gr)',l:'Gradient tile (pink to deep pink), staircase and ring',
  art:sync(50,50,37,5.6,'#fff')+stairs('#fff',small,2.6)},
 {id:'night',bg:'#1a2230',l:'Dark tile like the heat-gate icon: pink staircase, white arrows',
  art:stairs('#f06292')+sync(25,27,15,5.2,'#fff')}
];
const DEFS='<defs><linearGradient id="gr" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#d81b60"/><stop offset="1" stop-color="#6d0c37"/></linearGradient></defs>';
module.exports={OPTS,DEFS,stairs,PINK};
if(require.main===module){const fs=require('fs');
  for(const rx of [0,22]) OPTS.forEach(o=>fs.writeFileSync(`n_${rx}_${o.id}.svg`,`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="200" height="200">${DEFS}<rect width="100" height="100" rx="${rx}" fill="${o.bg}"/>${o.art}</svg>`));}
