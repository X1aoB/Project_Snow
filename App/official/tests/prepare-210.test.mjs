import test from 'node:test';
import assert from 'node:assert/strict';
import { checkPins } from '../prepare-210.mjs';

function example() {
  const pins={ commit:'a'.repeat(40),site:'b'.repeat(64),apk:'c'.repeat(64),audit:'d'.repeat(64),selector:'e'.repeat(64) };
  const feed={version:'2.1.0',code:13,package:'com.projectsnow.mobile',apk_bytes:250,
    signer_sha256:'503d1b127919245b48662d0a325fb4db5f5905fb2e5fb15f905112795d4ad5ce',sha256:pins.apk,debuggable:false};
  const identity={version:feed.version,bundle_sha256:'f'.repeat(64),track:'current'};
  const web={edition:'current',identity:{...identity},source_commit:pins.commit,
    inputs:{static_commit:pins.commit,selector_sha256:pins.selector}};
  const frontend={source_commit:pins.commit,app_version:feed.version,bundle_sha256:identity.bundle_sha256,selector_sha256:pins.selector};
  const release={...feed,head:pins.commit,signed_schemes:[2,3],frontend:{...frontend},audit_sha256:pins.audit,
    pack_sha256:'1'.repeat(64),unsigned_sha256:'2'.repeat(64)};
  const audit={schema_version:'project-snow-android-pre-sign-1',expected_signer_sha256:feed.signer_sha256,
    resident:{source:pins.commit,release:{...frontend},index:release.pack_sha256},unsigned_sha256:release.unsigned_sha256};
  return {pins,feed,release,audit,web,identity};
}

test('accept matching independent pins for one formal build',()=>checkPins(...Object.values(example())));
for (const [name,edit] of Object.entries({
  'empty pins': x=>x.pins.apk='',
  'old Android version': x=>x.feed.code=12,
  'foreign signer': x=>x.feed.signer_sha256=x.release.signer_sha256='a'.repeat(64),
  'unsigned': x=>x.release.signed_schemes=[],
  'debug': x=>x.feed.debuggable=x.release.debuggable=true,
  'tampered audit': x=>x.audit.resident.index='bad',
  'other package': x=>x.release.package='other',
  'another build': x=>x.web.source_commit='aabb',
  'preview selector even with identical assets': x=>x.web.inputs.selector_sha256='0'.repeat(64),
  'different asset release': x=>x.web.identity.bundle_sha256=x.identity.bundle_sha256='9'.repeat(64),
  'wrong identity': x=>x.identity.track='compat',
  'unsigned content changed': x=>x.audit.unsigned_sha256='3'.repeat(64),
  'mistakenly mixed feeds': x=>x.feed.apk_bytes+=1,
  'changed audit pin': x=>x.pins.audit='0'.repeat(64),
})) test('reject '+name,()=>{
  const x=example();
  edit(x);
  assert.throws(()=>checkPins(...Object.values(x)));
});
