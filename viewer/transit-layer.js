import * as THREE from "three";

const box = new THREE.BoxGeometry(1,1,1);
const steel = new THREE.MeshStandardMaterial({color:"#6b7d7c",roughness:.72});
const roof = new THREE.MeshStandardMaterial({color:"#3b6964",roughness:.73});
const transparent = new THREE.MeshStandardMaterial({color:"#85b1b4",roughness:.47,transparent:true,opacity:.36});
const step = new THREE.MeshStandardMaterial({color:"#a7a59a",roughness:.87});
const icon = new THREE.MeshBasicMaterial({color:"#2e7e70"});
const ink = new THREE.MeshBasicMaterial({color:"#215969"});
const CELL_SIZE = 160;

function tile(map,x,z) {
  return map[`${x},${z}`] ?? [];
}

function labelTexture(name,code,kind) {
  const canvas = document.createElement("canvas");
  canvas.width=512;
  canvas.height=94;
  const ctx=canvas.getContext("2d");
  ctx.fillStyle=kind==="bus"?"#215969":"#205344";
  ctx.fillRect(0,0,512,94);
  ctx.fillStyle="#fffde8";
  ctx.font="bold 35px sans-serif";
  ctx.fillText(name,19,42,474);
  ctx.font="22px sans-serif";
  ctx.fillText(code ? (kind === "bus" ? code : `${code}번 출구`) : "지하철",20,74,465);
  const texture=new THREE.CanvasTexture(canvas);
  texture.colorSpace=THREE.SRGBColorSpace;
  return texture;
}

function shelter(target, trans, booth, rows) {
  const [x,y,z,a] = trans;
  const add = (style,px,py,pz,w,h,d) => {
    const s=Math.sin(a), c=Math.cos(a);
    rows.get(style).push([x+px*c+pz*s,y+py,z-px*s+pz*c,a,w,h,d]);
  };
  if (target==="bus"){
    add(steel,0,1.48,0,.11,2.96,.11);
    add(ink,.03,2.53,0,.40,.51,.12);
    if(booth){
      for(const side of [-1,1]) add(steel,side*1.48,1.22,-.91,.11,2.44,.11);
      add(roof,0,2.53,-.52,3.35,.145,1.45);
      add(transparent,0,1.29,-.91,2.96,1.90,.12);
      add(step,0,.46,-.62,1.70,.115,.34);
    }
  }else if(target==="exit"){
    add(step,0,.095,0,2.72,.17,3.88);
    for(const side of [-1,1]){
      add(steel,side*1.26,.68,-.04,.19,1.34,3.81);
      add(transparent,side*1.26,1.48,-.39,.10,.95,1.83);
    }
    for(let i=0;i<6;i++) add(step,0,.09+i*.049,.99-i*.31,2.46,.14,.31);
    add(roof,0,2.05,-.70,2.91,.120,2.36);
    add(icon,0,2.32,.47,.81,.32,.16);
  }else{
    add(steel,0,1.38,0,.17,2.75,.16);
    add(icon,0,2.29,.04,.69,.43,.16);
  }
}

export function transitLayer(scene, data, heightAt) {
  const root = new THREE.Group();
  scene.add(root);
  const meshByMaterial = new Map();
  for(const material of [steel,roof,transparent,step,icon,ink]){
    const mesh = new THREE.InstancedMesh(box,material,2400);
    mesh.frustumCulled = false;
    mesh.count=0;
    meshByMaterial.set(material,mesh);
    root.add(mesh);
  }
  const textMeshes = [];
  const transf = new THREE.Object3D();
  let lastX=Infinity,lastZ=Infinity,lastHigh=true;
  return position => {
    const high = position.y>=178;
    if(high===lastHigh && Math.abs(lastX-position.x)<35 && Math.abs(lastZ-position.z)<35) return;
    lastHigh=high; lastX=position.x; lastZ=position.z;
    root.visible=!high;
    if (high) return;
    const baseX=Math.floor(position.x/CELL_SIZE),baseZ=Math.floor(position.z/CELL_SIZE);
    const rows = new Map([...meshByMaterial.keys()].map(material=>[material,[]]));
    const candidates=[];
    for (let di=-3;di<=3;di++) for (let dj=-3;dj<=3;dj++)
      for(const entry of tile(data,baseX+di,baseZ+dj)){
        const [x,z,a,kind,name,ref,hasShelter]=entry;
        const range=Math.hypot(x-position.x,z-position.z,position.y);
        if(range>440)continue;
        const y=heightAt(x,z);
        if (hasShelter >= 0) shelter(kind,[x,y,z,a],hasShelter,rows);
        if(range<145)candidates.push({x,y,z,a,kind,name,ref,range});
      }
    for(const [style, mesh] of meshByMaterial){
      const objects=rows.get(style);
      mesh.count=Math.min(2400,objects.length);
      for(let i=0;i<mesh.count;i++){
        const [x,y,z,a,w,h,d]=objects[i];
        transf.position.set(x,y,z);
        transf.rotation.y=a;
        transf.scale.set(w,h,d);
        transf.updateMatrix();
        mesh.setMatrixAt(i,transf.matrix);
      }
      mesh.instanceMatrix.needsUpdate=true;
    }
    while(textMeshes.length){
      const mesh=textMeshes.pop();
      mesh.removeFromParent();
      mesh.geometry.dispose();
      mesh.material.map.dispose();
      mesh.material.dispose();
    }
    candidates.sort((a,b)=>a.range-b.range);
    for(const p of candidates.slice(0,16)){
      const material=new THREE.MeshBasicMaterial({map:labelTexture(p.name,p.ref,p.kind),side:THREE.DoubleSide});
      const size=p.kind==="bus"?2.27:3.05;
      const mesh=new THREE.Mesh(new THREE.PlaneGeometry(size,size*.1836),material);
      mesh.position.set(p.x,p.y+(p.kind==="bus"?2.42:2.93),p.z);
      mesh.rotation.y=p.a;
      root.add(mesh);
      textMeshes.push(mesh);
    }
  };
}
