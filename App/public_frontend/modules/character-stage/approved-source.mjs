import {assetURL, ByteCache, verifiedBytes} from './resources.mjs';
import {parseAssetJson} from './parse-json.mjs';
import {PreparationWork} from './preparation.mjs';

const seal='44ff60d3297408c9480545a1db0b3bd3ecdc1020ecd218676677445e5631adfe';
export function createApprovedSource(root = new URL('/spine-stage/', location.origin).href) {
  if(new URL(root).origin!==location.origin)throw Error('stage_origin');
  const cache=new ByteCache({maxBytes:16*1024*1024});
  const lifetime=new AbortController();
  let index, reactions;
  async function bytes(file,signal) {
    if(signal.aborted||lifetime.signal.aborted) throw new DOMException('Aborted','AbortError');
    const cached=cache.get(file.sha256);
    if(cached)return cached;
    const result=await verifiedBytes(root,file,signal);
    if(!signal.aborted&&!lifetime.signal.aborted)cache.put(file.sha256,result);
    return result;
  }
  async function json(file,signal,work) {
    const source=await bytes(file,signal);
    if(source.length>250000) return parseAssetJson(source,work);
    return work.run('json_parse',()=>JSON.parse(new TextDecoder().decode(source)));
  }
  async function loadIndex() {
    const response=await fetch(assetURL(root,'index.json'),{signal:lifetime.signal,credentials:'same-origin',redirect:'error'});
    if(!response.ok)throw Error('stage_index_missing');
    const value=await response.json();
    if(value.schema!=='snow.spine.product/1'||value.approvals!==seal||Object.keys(value.characters).length!==22)throw Error('stage_approval_set');
    return value;
  }
  // Optional: a package without bone reactions keeps the whole-body cues.
  async function loadReaction(characterId,signal) {
    const work=new PreparationWork({signal}),ref=(await index).reactions;
    if(!ref)return null;
    reactions ||= json(ref,lifetime.signal,new PreparationWork({signal:lifetime.signal})).catch(error=>{reactions=null;throw error;});
    const {schema,rules,characters}=await reactions;
    if(schema!=='snow.spine.reactions/1')throw Error('stage_reaction_schema');
    const entry=characters[characterId]&&await json(characters[characterId],signal,work);
    return entry?.characterId===characterId?{entry,rules}:null;
  }
  async function loadAssets(characterId,tier,signal) {
    index ||= loadIndex().catch(error=>{index=null;throw error;});
    const file=(await index).characters[characterId];
    if(!file||![1024,2048].includes(tier))throw Error('stage_character_unavailable');
    const work=new PreparationWork({signal});
    const manifest=await json(file,signal,work);
    const neutral=manifest.states.gentle_smile;
    if(!neutral||Object.keys(manifest.states).length!==17)throw Error('stage_character_incomplete');
    // The 2048px first frame always uses exactly these verified files. Start
    // all visible actors' I/O here. Parsing, GPU uploads and context ownership
    // stay inside the renderer with the original memory and cancellation gates.
    if (tier===2048 && neutral.clips?.[neutral.base]) {
      const files=[...Object.values(neutral.pages[tier]).map(p=>p.file), neutral.rig,
        neutral.descriptor, neutral.clips[neutral.base], neutral.atlas, neutral.geometry,
        neutral.neutralSpeech?.file].filter(Boolean);
      const unique=new Map(files.map(file=>[file.sha256,file]));
      // Validate the sealed controller before initiating its same-origin module
      // request. Imports share the browser's module map with the actual actor.
      await Promise.all([
        loadApprovedController(neutral,path=>import(assetURL(root,path))),
        ...[...unique.values()].map(file=>bytes(file,signal))
      ]);
    }
    return {approved:true,characterId,tier,manifest,root,cache,json,bytes,
      loadReaction:()=>loadReaction(characterId,lifetime.signal),
      jsonBytes:neutral.rig.bytes,estimatedEncoded:Object.values(neutral.pages[tier]).reduce((n,p)=>n+p.file.bytes,0)};
  }
  return {loadAssets,dispose(){lifetime.abort();cache.dispose();}};
}

// Each controller is a CSP-compatible same-origin ES module bound to its sealed path.
export async function loadApprovedController(recipe,loadModule) {
  function load(file) {
    if(!file||file.path!=='controllers/'+file.sha256+'.mjs'||!/^[a-f0-9]{64}$/.test(file.sha256))throw Error('stage_controller_identity');
    return loadModule(file.path);
  }
  const [module,adapter]=await Promise.all([load(recipe.controller),recipe.cancelAdapter?load(recipe.cancelAdapter):null]);
  return (spine,data,descriptor)=>adapter
    ? adapter.createTaskAController(module.default,spine,data,descriptor)
    : new module.default(spine,data,descriptor);
}
