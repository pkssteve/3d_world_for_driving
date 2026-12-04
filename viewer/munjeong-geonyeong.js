import * as THREE from "three";

function finish(color, roughness=.88) {
  return new THREE.MeshStandardMaterial({color,roughness});
}

export const munjeongWalls=finish("#e2e1da");
const trim=finish("#f2f1e9");
const roof=finish("#d1cfc4");
const frame=finish("#bbbfba");
const glasses=[finish("#3c5b59",.28),finish("#4d6a64",.31),finish("#5b726b",.34)];
const joint=finish("#c2c3b9");

function wallLetters(group,text,x,y,z,length,height,yaw,color) {
  const canvas=document.createElement("canvas");
  canvas.width=1024;
  canvas.height=Math.round(1024*height/length);
  const ctx=canvas.getContext("2d");
  ctx.font=`bold ${Math.floor(canvas.height*.93)}px "Noto Sans CJK KR","Malgun Gothic","Apple SD Gothic Neo",sans-serif`;
  ctx.textAlign="center";
  ctx.textBaseline="middle";
  ctx.fillStyle=color;
  ctx.fillText(text,canvas.width/2,canvas.height*.52,canvas.width);
  const map=new THREE.CanvasTexture(canvas);
  map.colorSpace=THREE.SRGBColorSpace;
  const mesh=new THREE.Mesh(new THREE.PlaneGeometry(length,height),
    new THREE.MeshBasicMaterial({map,alphaTest:.4,polygonOffset:true,polygonOffsetFactor:-1}));
  mesh.name=text;
  mesh.rotation.y=yaw;
  mesh.position.set(x,y,z);
  group.add(mesh);
}

function faces(tower) {
  return tower.ring.map(([x0,z0],i) => {
    const [x1,z1]=tower.ring[(i+1)%tower.ring.length];
    const dx=x1-x0, dz=z1-z0, length=Math.hypot(dx,dz);
    return {x:(x0+x1)/2,z:(z0+z1)/2,dx:dx/length,dz:dz/length,
      nx:dz/length,nz:-dx/length,length,heading:Math.atan2(-dz,dx)};
  });
}

export function munjeongFacade(group,towers,heightAt,repeat) {
  const details=new THREE.Group();
  details.name="Detail";
  const bands=[], mullions=[], stripes=[], rooftop=[], windows=glasses.map(() => []);
  for (const tower of towers) {
    const [x,z]=tower.offset, ground=heightAt(x,z);
    const edges=faces(tower), storey=tower.height/tower.levels;
    const signDirection=tower.number===105?1:-1;
    const end=edges.filter(e=>e.length>=9 && e.length<=14)
      .reduce((best,e)=>!best || e.nx*signDirection>best.nx*signDirection?e:best,null);
    const h=ground+tower.height;
    for (const [i,e] of edges.entries()) {
      const at=(offset,y,width,height,depth=.13,out=.045)=>[
        x+e.x+e.dx*offset+e.nx*out,y,z+e.z+e.dz*offset+e.nz*out,width,height,depth,e.heading];
      bands.push(at(0,h+.34,e.length+.07,.68,.20,-.04));
      if (e===end) {
        const sx=x+e.x+e.nx*.025, sz=z+e.z+e.nz*.025;
        const yaw=Math.atan2(e.nx,e.nz);
        wallLetters(group,"문정 건영",sx,ground+tower.height*.79,sz,e.length*.73,2.05,yaw,"#234b72");
        wallLetters(group,String(tower.number),sx,ground+tower.height*.665,sz,3.1,1.65,yaw,"#273139");
      }
      if (e===end || e.length<13) {
        for (let f=3;f<tower.levels;f+=3) stripes.push(at(0,ground+f*storey,e.length,.038,.055));
        continue;
      }
      const count=Math.max(2,Math.round(e.length/4.1));
      const bay=e.length/count;
      for (let f=0;f<tower.levels;f++) {
        const y=ground+(f+.56)*storey;
        bands.push(at(0,ground+(f+.08)*storey,e.length-.10,.21,.20));
        for (let col=0;col<count;col++) {
          const center=(col+.5-count/2)*bay;
          const width=bay*(col%3===2?.46:.85);
          mullions.push(at(center,y,width+.10,storey*.73+.11,.17,.07));
          windows[(f+col+i)%3].push(at(center,y,width,storey*.73,.09,.17));
          if (col%3!==2) {
            bands.push(at(center,y,.066,storey*.73,.10,.215));
            bands.push(at(center,y-storey*.12,width,.045,.10,.215));
          }
        }
      }
    }
    const side=edges.reduce((longest,e)=>e.length>longest.length?e:longest);
    const count=side.length>30?2:1;
    for(let unit=0;unit<count;unit++){
      const shift=(unit-(count-1)/2)*side.length*.48;
      const cx=x+side.x+side.dx*shift-side.nx*4.1;
      const cz=z+side.z+side.dz*shift-side.nz*4.1;
      rooftop.push([cx,h+1.31,cz,4.15,2.62,3.5,side.heading]);
      bands.push([cx,h+2.66,cz,4.30,.18,3.67,side.heading]);
      mullions.push([cx,h+3.47,cz,.11,1.54,.11]);
    }
  }
  repeat(group,roof,rooftop);
  repeat(details,trim,bands);
  repeat(details,frame,mullions);
  repeat(details,joint,stripes);
  glasses.forEach((material,i)=>repeat(details,material,windows[i]));
  group.add(details);
}

export function munjeongView(item) {
  const [x,,z]=item.position;
  const dx=-153, dz=82;
  return {position:[x+dx,40,z+dz],yaw:Math.atan2(-dx,dz),pitch:Math.atan2(19-40,Math.hypot(dx,dz))};
}
