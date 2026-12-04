import * as THREE from "three";

const cube = new THREE.BoxGeometry(1,1,1);
const mat = (color, roughness = .75) => new THREE.MeshStandardMaterial({color,roughness});
const granite = mat("#c5bcaa"), cream = mat("#e2d7be"), stone = mat("#a19b8b");
const red = mat("#935a49"), green = mat("#286b61"), tile = mat("#3a4848"), blue = mat("#37668b");
const glass = mat("#4d7f8b", .35), paleGlass = mat("#91aaa9", .40), silver = mat("#b9c3c7", .48);
const gold = mat("#a98244", .31), bronze = mat("#667459", .45), shadow = mat("#475052");
const grayStone = mat("#777b7a"), blackStone = mat("#3d4342"), vegetation = mat("#4e7357");
const water = mat("#477b8d",.48);

function mesh(group, geometry, material, x,y,z, w,h,d) {
  const node = new THREE.Mesh(geometry,material);
  node.position.set(x,y,z);
  node.scale.set(w,h,d);
  group.add(node);
  return node;
}
function box(g,m,x,y,z,w,h,d) {
  return mesh(g,cube,m,x,y,z,w,h,d);
}
function drum(g,m,x,y,z,w,h,d, top=1, sides=36) {
  return mesh(g,new THREE.CylinderGeometry(top,1,1,sides),m,x,y,z,w,h,d);
}
function dome(g,m,x,y,z,w,h,d) {
  return mesh(g,new THREE.SphereGeometry(1,40,16,0,Math.PI*2,0,Math.PI/2),m,x,y,z,w,h,d);
}
function batch(g,m,rows) {
  if (!rows.length) return;
  const o=new THREE.Object3D(), result=new THREE.InstancedMesh(cube,m,rows.length);
  for (const [i,row] of rows.entries()) {
    const [x,y,z,w,h,d,heading=0]=row;
    o.position.set(x,y,z);
    o.scale.set(w,h,d);
    o.rotation.y=heading;
    o.updateMatrix();
    result.setMatrixAt(i,o.matrix);
  }
  result.computeBoundingSphere();
  g.add(result);
}
function plaque(g,value,x,y,z,width,height,dark = false) {
  const canvas = document.createElement("canvas");
  canvas.width=768;
  canvas.height=96;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = dark ? "#263c3d" : "#e5ded0";
  ctx.fillRect(0,0,768,96);
  ctx.fillStyle = dark ? "#fff8d1" : "#192c2b";
  ctx.font = "bold 58px sans-serif";
  ctx.textAlign="center";
  ctx.textBaseline="middle";
  ctx.fillText(value,384,51,731);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace=THREE.SRGBColorSpace;
  return mesh(g,new THREE.PlaneGeometry(1,1),new THREE.MeshBasicMaterial({map:texture,side:THREE.DoubleSide}),
    x,y,z,width,height,1);
}
function roof(g,x,y,z,w,d,h,material=tile) {
  const p=[], idx=[];
  const rings=[[1,1,0],[.91,.86,.27],[.62,.54,.68],[.48,.08,1]];
  for (const [a,b,t] of rings) {
    for (const [dx,dz] of [[-1,-1],[1,-1],[1,1],[-1,1]]) {
      const edge=t===0 ? .10 : 0;
      p.push(dx*w*a/2,y+h*(t+edge),dz*d*b/2);
    }
  }
  for(let i=0;i<3;i++) for(let c=0;c<4;c++) {
    const a=i*4+c,b=i*4+(c+1)%4;
    idx.push(a,b,a+4,b,b+4,a+4);
  }
  idx.push(12,13,14,12,14,15);
  const geo=new THREE.BufferGeometry();
  geo.setAttribute("position",new THREE.Float32BufferAttribute(p,3));
  geo.setIndex(idx);
  geo.computeVertexNormals();
  const material2=material.clone();
  material2.side=THREE.DoubleSide;
  mesh(g,geo,material2,x,0,z,1,1,1);
}
function windows(g,w,d,h,spacing=4,material=glass,base=0) {
  const rows=[];
  const floors=Math.max(1,Math.round(h/3.4));
  for(const sign of [-1,1]) for(let floor=0;floor<floors;floor++){
    const y=base+(floor+.59)*h/floors;
    for(let x=-w/2+spacing*.70; x<w/2-spacing*.4; x+=spacing){
      rows.push([x,y,sign*(d/2+.045),spacing*.70,h/floors*.55,.12]);
    }
    for(let z=-d/2+spacing*.70; z<d/2-spacing*.4; z+=spacing){
      rows.push([sign*(w/2+.045),y,z,.12,h/floors*.55,spacing*.70]);
    }
  }
  batch(g,material,rows);
}
function hall(g, item, tileColor=tile) {
  const [w,d,h]=item.size;
  const big = item.model==="palace";
  box(g,granite,0,.75,0,w*1.07,1.5,d*1.15);
  box(g,red,0,h*.31,0,w*.90,h*.60,d*.82);
  const rails=[];
  for (const side of [-1,1]){
    for(let j=1;j<9;j++) {
      rails.push([w*(j/10-.5),h*.31,side*d*.416,.62,h*.56,.62]);
      box(g,green,w*(j/10-.47),h*.31,side*d*.423,w*.058,h*.34,.08);
    }
  }
  batch(g,cream,rails);
  box(g,green,0,h*.60,0,w*.97,.6,d*.92);
  roof(g,0,h*.62,0,w,d,h*.22,tileColor);
  if (big) {
    box(g,red,0,h*.84,0,w*.54,h*.14,d*.48);
    roof(g,0,h*.9,0,w*.66,d*.68,h*.19,tileColor);
  }
  for(let i=0;i<6;i++) box(g,stone,0,.12+i*.11,d*.60-i*.38,w*.30,.24,.5);
}
function gates(g,item) {
  const [w,d,h]=item.size;
  const isHistoric=item.id==="donuimun";
  if (isHistoric) {
    plaque(g,"돈의문 터 · 옛 서대문",0,1.45,1,7.5,.89,true);
    box(g,granite,0,.20,0,w*.53,.4,d*.53);
    return;
  }
  const base=h*.37;
  for (const side of [-1,1]){
    box(g,granite,side*w*.325,base/2,0,w*.35,base,d);
    box(g,stone,side*w*.325,base-.30,0,w*.35,.64,d+.25);
  }
  box(g,granite,0,base*.85,0,w*.325,base*.31,d);
  const divider=w*.1;
  if (item.id==="heunginjimun") {
    // The semicircular outer defense wall wraps the east gate plaza.
    const blocks=[];
    for(let j=0;j<=24;j++){
      const a=-Math.PI/2+j/24*Math.PI;
      blocks.push([Math.sin(a)*w*.68,base*.34,d*.45+Math.cos(a)*w*.68,w*.125,base*.68,2.8,a]);
    }
    batch(g,granite,blocks);
  }
  const upper=new THREE.Group();
  upper.position.y=base;
  g.add(upper);
  hall(upper,{size:[w*.77,d*.93,h*.65],model:"palace"});
  plaque(g,item.name.split(" ")[0],0,base+h*.32,d*.40+1,divider*1.7,1.35,true);
}
function nTower(g) {
  drum(g,grayStone,0,3.3,0,23,6.6,20,.87);
  drum(g,cream,0,71.5,0,8.7,136,8.7,.62);
  drum(g,cream,0,135,0,9,9,9,1.5);
  drum(g,glass,0,144,0,14,13.6,14,.95);
  drum(g,cream,0,152,0,14.6,4,14.6,.93);
  drum(g,cream,0,159,0,9.5,9,9.5,.72);
  drum(g,cream,0,199,0,1.65,75,1.65,.40);
  for(let i=0;i<8;i++) drum(g,i%2?cream:red,0,165+i*8,0,2.02-i*.14,4.2,2.02-i*.14,.95,12);
}
function ddp(g,item) {
  const [w,d,h]=item.size;
  const finished=silver.clone();
  finished.side=THREE.DoubleSide;
  const positions=[], indices=[], colors=[];
  const rows=26, segments=56;
  for(let j=0;j<=rows;j++){
    const t=j/rows, z=-d/2+d*t;
    const lobe=Math.min(1,(Math.sin(t*Math.PI)**.61)*.92+.15);
    const shift=Math.sin(t*Math.PI*1.75)*w*.16;
    for(let k=0;k<=segments;k++){
      const angle=k/segments*Math.PI;
      positions.push(shift+Math.cos(angle)*w*.44*lobe,
        .4+Math.sin(angle)**.72*h*lobe*(.89+.10*Math.sin(t*13)), z);
      const gray=.68+((Math.floor(j/3)+Math.floor(k/4))%3)*.047;
      colors.push(gray,gray+.045,gray+.052);
      if(j&&k){
        const a=j*(segments+1)+k,b=a-segments-1;
        indices.push(a-1,b-1,b,a-1,b,a);
      }
    }
  }
  const geometry=new THREE.BufferGeometry();
  geometry.setAttribute("position",new THREE.Float32BufferAttribute(positions,3));
  geometry.setAttribute("color",new THREE.Float32BufferAttribute(colors,3));
  geometry.setIndex(indices);
  geometry.computeVertexNormals();
  finished.vertexColors=true;
  g.add(new THREE.Mesh(geometry,finished));
  box(g,glass,w*.06,h*.11,d*.30,w*.46,h*.2,2);
}
function assembly(g,item) {
  const [w,d,h]=item.size;
  box(g,granite,0,h*.28,0,w,h*.55,d);
  box(g,cream,0,h*.57,0,w*1.03,h*.044,d*1.02);
  box(g,shadow,0,h*.29,d*.49,w*.83,h*.39,d*.06);
  const columns=[];
  for(let i=0;i<24;i++) columns.push([w*(i/23-.5)*.95,h*.31,d*.528,w*.017,h*.46,d*.028]);
  batch(g,cream,columns);
  drum(g,green,0,h*.60,0,w*.148,h*.075,w*.148,.94);
  dome(g,green,0,h*.63,0,w*.143,h*.35,w*.143);
  dome(g,mat("#50948a"),0,h*.915,0,w*.065,h*.051,w*.065);
  box(g,stone,0,1.1,d*.55,w*.76,2.2,8.4);
}
function tower63(g,item) {
  const [w,d,h]=item.size;
  const coords=[],faces=[];
  const setbacks=[[0,.73],[.13,.83],[.27,1],[.92,1],[.97,.98],[1,.91]];
  for(const [t,scale] of setbacks) {
    for(const [x,z] of [[-1,-1],[1,-1],[1,1],[-1,1]]) coords.push(x*w*.5*scale,t*h,z*d*.5*scale);
  }
  for(let row=0;row<5;row++) for(let i=0;i<4;i++){
    const a=row*4+i,b=row*4+(i+1)%4;
    faces.push(a,a+4,b,a+4,b+4,b);
  }
  faces.push(20,23,22,20,22,21);
  const geometry=new THREE.BufferGeometry();
  geometry.setAttribute("position",new THREE.Float32BufferAttribute(coords,3));
  geometry.setIndex(faces);
  geometry.computeVertexNormals();
  g.add(new THREE.Mesh(geometry,gold));
  const rows=[];
  for(let i=0;i<52;i++){
    const y=(i+11.5)/63*h;
    if(y>h*.975||y<h*.27)continue;
    for(const side of [-1,1]) for(let j=0;j<14;j++){
      rows.push([w*(j/14-.46),y,side*(d*.5+.037),w*.054,1.95,.10]);
    }
  }
  batch(g,mat("#c1994c",.34),rows);
  box(g,stone,0,5.6,0,w*1.47,11.3,d*1.53);
  box(g,shadow,0,h*.984,0,w*.86,1.5,d*.84);
}
function modern(g,item) {
  const [w,d,h]=item.size;
  const isCity=item.id==="seoul-city-hall";
  box(g,granite,0,1.7,0,w*1.04,3.4,d*1.04);
  if(isCity) {
    for(let i=0;i<15;i++){
      const t=i/14;
      box(g,glass,w*(t-.5)*.93,h*.462,d*(Math.sin(t*Math.PI)-.5)*.14,
        w*.075,h*(.61+.34*Math.sin(t*Math.PI)),d*(.78+.18*Math.sin(t*Math.PI)));
    }
    box(g,paleGlass,0,h*.73,d*.27,w*.83,h*.24,d*.21);
  } else {
    box(g,granite,0,h*.51,0,w,h*.98,d);
    windows(g,w,d,h*.91,item.model==="district-office"?3.45:4.5);
    box(g,grayStone,0,h*.91,0,w*1.012,.70,d*1.013);
  }
  const dimensions=Math.min(w*.50,item.name.length*1.10);
  plaque(g,item.name,0,4.1,d*.54,dimensions,dimensions*.126,true);
}
function blueHouse(g,item) {
  hall(g,{...item,model:"palace"},blue);
  const [w,d,h]=item.size;
  for (const sign of [-1,1]){
    const moving=new THREE.Group();
    moving.position.set(sign*w*.53,0,-d*.12);
    g.add(moving);
    hall(moving,{size:[w*.41,d*.77,h*.67],model:"hall"},blue);
  }
}
function museum(g,item) {
  const [w,d,h]=item.size;
  for(const s of [-1,1]){
    const wing=new THREE.Group();
    wing.position.set(s*w*.30,0,0);
    g.add(wing);
    box(wing,cream,0,h*.49,0,w*.41,h*.98,d);
    windows(wing,w*.41,d,h*.69,6.2,paleGlass,2.5);
  }
  box(g,cream,0,h*.83,-d*.17,w*.22,h*.24,d*.43);
  box(g,shadow,0,1.45,d*.17,w*.19,.38,d*.65);
  for(let i=0;i<7;i++) box(g,stone,0,.08+i*.19,d*.66-i*.75,w*.29,.3,.95);
}
function opera(g,item) {
  const [w,d,h]=item.size;
  drum(g,stone,0,h*.246,0,w*.49,h*.49,d*.44,.96);
  drum(g,glass,0,h*.40,0,w*.48,h*.21,d*.435,.98);
  drum(g,stone,0,h*.53,0,w*.54,h*.06,d*.52,.97);
  drum(g,shadow,0,h*.72,0,w*.44,h*.33,d*.40,.55);
  drum(g,grayStone,0,h*.91,0,w*.25,h*.09,d*.22,.95);
}
function statue(g,item) {
  const [w,d,h]=item.size;
  const admiral=item.id==="admiral-yi";
  box(g,granite,0,h*.15,0,w,h*.30,d);
  box(g,stone,0,h*.32,0,w*.77,h*.16,d*.82);
  if(!admiral) box(g,bronze,0,h*.47,-.35,w*.59,h*.24,d*.54);
  drum(g,bronze,0,h*.63,0,w*.22,h*.34,d*.24,.68,12);
  dome(g,bronze,0,h*.81,0,w*.124,h*.14,d*.13);
  drum(g,bronze,0,h*.95,0,w*.17,.34,d*.15,1,14);
  if(admiral){
    box(g,bronze,w*.19,h*.66,.34,w*.10,h*.36,d*.12);
    box(g,bronze,w*.24,h*.51,.60,.16,h*.57,.16).rotation.z=.13;
  } else {
    box(g,bronze,w*.18,h*.59,d*.12,w*.24,.52,d*.30);
  }
}
function sports(g,item) {
  const [w,d,h]=item.size;
  drum(g,red,0,.22,0,w*.51,.42,d*.50);
  box(g,vegetation,0,.43,0,w*.62,.13,d*.79);
  for(let i=0;i<5;i++){
    const s=1-i*.022;
    for(const side of [-1,1]){
      box(g,cream,0,1+i*.52,side*d*.443,w*.87*s,1.0,.76);
      box(g,cream,side*w*.46,1+i*.52,0,.76,1.0,d*.78*s);
    }
  }
  for(const x of [-1,1]) for(const z of [-1,1]){
    drum(g,shadow,x*w*.43,h*.45,z*d*.40,.23,h*.90,.23,.86,10);
    box(g,cream,x*w*.43,h*.92,z*d*.4,3.6,.86,.45);
  }
}
function terminal(g,item) {
  const [w,d,h]=item.size;
  box(g,granite,0,h*.45,0,w,h*.90,d);
  windows(g,w,d,h*.85,5.1);
  box(g,cream,0,h*.94,0,w*1.04,h*.09,d*1.02);
  box(g,glass,0,h*.27,d*.50,w*.86,h*.33,.48);
  box(g,paleGlass,0,h*.26,d*.58,w*.88,.62,d*.17);
  const columns=[];
  for(let x=-w*.42;x<w*.44;x+=6.1) columns.push([x,h*.127,d*.65,.38,h*.255,.38]);
  batch(g,cream,columns);
  plaque(g,"서울고속버스터미널",0,h*.48,d*.62,w*.44,3.1,true);
}
function department(g,item) {
  const [w,d,h]=item.size;
  box(g,granite,0,h*.47,0,w,h*.94,d);
  box(g,shadow,0,h*.50,d*.47,w*.84,h*.66,d*.09);
  box(g,cream,0,h*.94,0,w*1.02,h*.105,d*1.02);
  for(const side of [-1,1]) box(g,paleGlass,side*w*.37,h*.40,d*.52,w*.17,h*.65,.58);
  box(g,glass,0,3.0,d*.526,w*.51,6.0,.54);
  plaque(g,"롯데백화점 잠실점",0,h*.72,d*.524,w*.52,4.4,true);
}
function adventure(g,item) {
  const [w,d,h]=item.size;
  box(g,granite,0,h*.30,0,w,h*.59,d);
  box(g,paleGlass,0,h*.29,d*.514,w*.83,h*.35,.55);
  drum(g,cream,0,h*.61,-d*.04,w*.43,h*.12,d*.47);
  dome(g,paleGlass,0,h*.65,-d*.04,w*.42,h*.31,d*.46);
  box(g,red,0,h*.45,d*.526,w*.36,3.8,.54);
  plaque(g,"롯데월드 어드벤처",0,h*.45,d*.532,w*.32,3.0,true);
}
function magicIsland(g,item) {
  const [w,d,h]=item.size;
  box(g,cream,0,h*.29,0,w*.35,h*.58,d*.39);
  for (const [x,z,r,scale] of [[0,0,4.0,1],[-w*.19,-d*.13,3.5,.72],[w*.19,-d*.13,3.5,.78],
    [-w*.18,d*.13,2.55,.57],[w*.18,d*.13,2.55,.61]]) {
    drum(g,cream,x,h*scale*.36,z,r,h*scale*.72,r,.90,12);
    drum(g,blue,x,h*scale*.83,z,r*1.24,h*scale*.34,r*1.24,.015,14);
    box(g,shadow,x,h*scale*.54,z+r*.88,.85,2.6,.26);
  }
  box(g,granite,0,.24,0,w*.78,.48,d*.68);
}

function historicStation(g,item) {
  const [w,d,h]=item.size;
  box(g,red,0,h*.44,0,w,h*.87,d);
  windows(g,w,d,h*.84,4.75,shadow,.6);
  for(const y of [1.3,h*.38,h*.76]) box(g,cream,0,y,0,w*1.02,.42,d*1.03);
  roof(g,0,h*.86,0,w*1.03,d*1.04,h*.19,green);
  box(g,red,0,h*.60,d*.37,w*.23,h*.82,d*.34);
  dome(g,green,0,h*1.03,d*.32,w*.112,h*.42,w*.112);
  drum(g,green,0,h*1.49,d*.32,.34,h*.18,.34,.16,10);
  box(g,cream,0,h*.28,d*.551,w*.22,.67,.87);
  plaque(g,"문화역서울 284",0,h*.31,d*.573,w*.19,1.14,true);
}

function railHall(g,item) {
  const [w,d,h]=item.size;
  const low=item.id==="suseo-station";
  box(g,granite,0,h*.34,0,w,h*.66,d);
  box(g,glass,0,h*.56,d*.43,w*.91,h*.59,d*.13);
  const beams=[];
  for(let j=0;j<=24;j++) beams.push([w*(j/24-.5)*.9,h*.57,d*.509,.28,h*.57,.19]);
  batch(g,silver,beams);
  box(g,paleGlass,0,h*.61,d*.26,w*.95,h*.055,d*.62).rotation.x=low?.025:.11;
  box(g,silver,0,h*.87,d*.27,w*1.02,h*.076,d*.58).rotation.x=low?.018:.14;
  box(g,silver,0,h*.31,d*.536,w*.92,.24,d*.13);
  for(const side of [-1,1])box(g,cream,side*w*.34,h*.141,d*.575,.34,h*.28,.34);
  plaque(g,item.name,0,h*.73,d*.54,Math.min(w*.34,16),2.4,true);
}
function cemetery(g,item) {
  const [w,d,h]=item.size;
  box(g,cream,0,.18,0,w,.36,d*.91);
  for(const side of [-1,1]){
    box(g,granite,side*w*.18,h*.44,0,w*.12,h*.87,d*.10);
    box(g,stone,side*w*.18,h*.08,0,w*.24,h*.16,d*.29);
  }
  box(g,granite,0,h*.79,0,w*.49,h*.12,d*.115);
  plaque(g,"현충문",0,h*.758,d*.067,w*.17,1.05,true);
}
function scenery(g,item){
  const [w,d,h]=item.size;
  if(item.model==="garden"){
    drum(g,water,0,.29,0,w*.48,.20,d*.34,.99);
    box(g,grayStone,0,.22,0,w*.99,.42,d*.76);
    drum(g,water,0,.50,0,w*.46,.16,d*.34,.98);
    const pavilion=new THREE.Group();
    pavilion.position.set(w*.28,0,-d*.37);
    g.add(pavilion);
    hall(pavilion,{size:[12,9,8],model:"hall"});
  } else if(item.model==="canal"){
    box(g,water,0,.035,0,w,.07,d*.46);
    for(const side of [-1,1]) {
      box(g,granite,0,.32,d*.25*side,w,.64,d*.10);
      box(g,stone,0,1.25,d*.30*side,w,1.9,.45);
    }
    box(g,granite,w*.16,1.84,0,12,.36,d*.70);
  } else if(item.model==="stone-wall"){
    const blocks=[];
    for (let j=0;j<18;j++) for(let k=0;k<4;k++) blocks.push(
      [(j-8.5)*w/18 + (k%2)*.17,k*.42+.21,0,w/18-.03,.37,d]);
    batch(g,stone,blocks);
    roof(g,0,1.67,0,w+1,d+1,.40,tile);
  } else if(item.model==="bridge-fountain"){
    const segments=new Float32Array(2*34*12*6);
    let p=0;
    for(const side of [-1,1])for(let i=0;i<34;i++)for(let j=0;j<12;j++)for (const u of [j/12,(j+1)/12]){
      segments[p++]=w*(i/33-.5);
      segments[p++]=h*(1-u*u);
      segments[p++]=side*(d*.5+u*13);
    }
    const geometry=new THREE.BufferGeometry();
    geometry.setAttribute("position",new THREE.BufferAttribute(segments,3));
    g.add(new THREE.LineSegments(geometry,new THREE.LineBasicMaterial({color:"#7fc2d5",transparent:true,opacity:.68})));
  } else if(item.model==="plaza"){
    box(g,granite,0,.045,0,w,.09,d);
    for(let i=0;i<8;i++) box(g,cream,(i/7-.5)*w*.86,.27,d*.36,2.3,.49,.86);
  } else if(item.model==="cathedral"){
    box(g,red,0,h*.29,0,w,h*.56,d);
    roof(g,0,h*.56,0,w*.95,d*.98,h*.16,tile);
    box(g,red,0,h*.44,d*.40,w*.31,h*.88,d*.21);
    drum(g,tile,0,h*.92,d*.405,w*.22,h*.31,w*.22,.03,4);
    for(const side of [-1,1])box(g,glass,side*w*.305,h*.36,d*.51,2.5,5,.14);
  }
}

const builders={
  "n-tower":nTower, ddp, palace:hall, hall, gate:gates, assembly, "tower-63":tower63, office:modern,
  "district-office":modern, "blue-house":blueHouse, museum, opera, statue, sports, terminal, cemetery,
  garden:scenery, canal:scenery, "stone-wall":scenery, "bridge-fountain":scenery, plaza:scenery, cathedral:scenery,
  department, adventure, "magic-island":magicIsland,
  "historic-rail":historicStation, "rail-hall":railHall,
};
export function civicLandmark(item) {
  const build=builders[item.model];
  if(!build) return null;
  const group=new THREE.Group();
  build(group,item);
  return group;
}

export function apartmentPlaque(group,item,tower,x,ground,z) {
  if (!item.sign) return;
  const [w,d]=tower.size;
  const sign=plaque(group,item.sign,x,ground+tower.height*.72,z,Math.min(9.2,w*.72),1.1);
  sign.rotation.y=tower.yaw;
  sign.position.x+=Math.sin(tower.yaw)*(d*.5+.14);
  sign.position.z+=Math.cos(tower.yaw)*(d*.5+.14);
}
