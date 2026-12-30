import test from "node:test";
import assert from "node:assert/strict";
import { photoPacket, photoSupport, pictureSize } from "../../public_frontend/modules/chat-image.mjs";

function blob(type,hex) {
  return new Blob([Buffer.from(hex.replace(/ /g,""),"hex")], {type:"image/"+type});
}
const png=(width,height,chunk="49444154")=>blob("png",
  "89504e470d0a1a0a 0000000d 49484452 "+width+height+"0802000000 00000000 00000000 "+chunk+" 00000000");

test("a trusted, exact model and a v2 group are needed before attaching",()=>{
  const entry={provider_id:"official",image_input_models:["known"],image_input_unsupported_models:["text"],image_input_probe:true};
  const state={config:{image_input:{enabled:true,version:1,check:true},providers:[entry]}};
  assert.equal(photoSupport(state),"connect");
  Object.assign(state,{credential:"fixture",provider:"official",model:"known"});
  assert.equal(photoSupport(state),"ready");
  assert.equal(photoSupport(state,true),"hidden");
  state.config.group_chat={versions:[1,2]};
  assert.equal(photoSupport(state,true),"ready");
  assert.equal(photoSupport({...state,model:"known-next"}),"check");
  assert.equal(photoSupport({...state,model:"text"}),"unsupported");
  assert.equal(photoSupport({...state,provider:"another"}),"unsupported");
  state.config.offline_preview=true;
  assert.equal(photoSupport(state),"hidden");
  delete state.config.image_input;
  assert.equal(photoSupport(state),"hidden");
});

test("decode only bounded dimensions before allocating a browser preview",async()=>{
  assert.deepEqual(await pictureSize(png("00000080","00000100")),[128,256]);
  assert.deepEqual(await pictureSize(blob("jpeg","ffd8 ffe0 0006 12345678 ffc2 000b 08 0100 0080 03 011100 ffd9")),[128,256]);
  const webp="52494646 18000000 57454250 ";
  assert.deepEqual(await pictureSize(blob("webp",webp+"56503858 0a000000 00000000 7f0000 ff0000")),[128,256]);
  assert.deepEqual(await pictureSize(blob("webp",webp+"56503820 0a000000 000000 9d012a 8000 0001")),[128,256]);
  assert.deepEqual(await pictureSize(blob("webp",webp+"5650384c 0a000000 2f 7fc03f00 0000000000")),[128,256]);
  await assert.rejects(pictureSize(png("00000010","00000001","6163544c")),/animated/);
  await assert.rejects(pictureSize(blob("webp",webp+"56503858 0a000000 02000000 7f0000 ff0000")),/animated/);
  await assert.rejects(pictureSize(png("00002001","00000001")),/too_large/);
  await assert.rejects(pictureSize(png("00002000","00002000")),/too_large/);
  await assert.rejects(pictureSize({type:"image/png",size:12582913}),/too_large/);
  for (const item of [png("00000000","00000001"),blob("jpeg","ffd8ffda0000"),blob("gif","00".repeat(40))])
    await assert.rejects(pictureSize(item),/image_invalid/);
});

test("consent packet counts UTF-8 bytes and cannot target non-chat routes",async()=>{
  const file=new File(["pixels"],"do-not-send.png",{type:"image/png"});
  const json=JSON.stringify({message:"图里有🌱吗"});
  for (const route of ["v1","v2","group"]) {
    const packet=photoPacket(route,json,file);
    assert.equal(packet.headers["X-Snow-Envelope-Bytes"],String(Buffer.byteLength(json)));
    assert.equal(packet.headers["X-Snow-Image-Consent"],"1");
    assert.equal(packet.headers["X-Snow-Chat-Route"],route);
    assert.equal(packet.endpoint,"/public/v2/chat/image/stream");
    assert.equal(await packet.body.text(),json+"pixels");
  }
  assert.throws(()=>photoPacket("v2","图".repeat(22000),file),/request_too_large/);
  assert.throws(()=>photoPacket("group","a".repeat(2*1024*1024+1),file),/request_too_large/);
  assert.throws(()=>photoPacket("summary",json,file),/image_invalid/);
});
