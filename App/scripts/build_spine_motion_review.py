"""Generate the four proposed one-shot bone motions for local side-by-side review."""
import argparse
import hashlib
import json
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
MOTIONS = {
    "lean_in": [(0,0),(6,.58),(10,1),(15,0)],
    "recoil": [(0,0),(3,-.75),(6,-1),(11,.12),(15,0)],
    "startle": [(0,0),(4,1),(8,.38),(12,-.08),(16,0)],
    "tremble": [(0,0),(3,.65),(6,-1),(9,.74),(12,-.51),(15,.31),(19,0)],
}


def read(path):return json.loads(path.read_bytes())


def generate(rig, center, name, energy, face):
    keys=MOTIONS[name]
    def frames(**coordinates):
        result=[]
        for index,(frame,value) in enumerate(keys):
            point={"time":frame/30,**{k:round(v*value,5) for k,v in coordinates.items()}}
            if index+1<len(keys):point.update(curve=.25, c2=0, c3=.75, c4=1)
            result.append(point)
        return result
    # Amplitude is expressed as a fraction of the character's measured torso span.
    scale=rig['scale']*energy
    x,y,turn={"lean_in":(.002,-.018,2.4),"recoil":(.004,-.019,2.6),
              "startle":(-.002,.026,-2.0),"tremble":(.015,.001,.9)}[name]
    bones={center:{"translate":frames(x=x*scale,y=y*scale)}}
    arm_names={name for a in rig["arms"] for name in (a["upper"],a["forearm"])}
    face_only=set(face["face_bones"])
    for role,factor in [('torso',.34),('chest',.27),('neck',.23),('head',.16)]:
        bone=rig[role]
        if bone in arm_names or bone in face_only:continue
        bones.setdefault(bone,{})['rotate']=frames(angle=turn*factor*energy)
    return {"bones":bones}


def build(reserve, output):
    reserve=reserve.resolve()
    inventory=read(reserve/'prototype/evidence/spine_asset_manifest_draft.json')['entries']
    energy={row['id']:row for row in read(reserve/'prototype/reviews/A-I1/originals/character-energy.json')['characters']}
    expression=reserve/'derived/spine-expr'
    registry={r['display_name']:r['character_id'] for r in read(APP/'backend/snow_app/mvp_character_registry.json')['characters']}
    output.mkdir(parents=True,exist_ok=False)
    (output/'public').mkdir()
    product={}; manifest=[]
    for source in inventory:
        char=source['id']; row=energy[char]
        face=read(expression/'face_rig'/f'{char}.json')
        rig=read(expression/'actions/20261109-independent-01/rigs'/f'{char}.json')
        f=source['files']['json']; original=(reserve/f['path']).read_bytes()
        if hashlib.sha256(original).hexdigest()!=f['sha256']:raise ValueError(char)
        skeleton=json.loads(original)
        amplitude=min(1.3,max(.7,row['energyVsCast'] or rig['amplitude']))
        motions={n:generate(rig,row['centerBone'],n,amplitude,face) for n in MOTIONS}
        names={b['name'] for b in skeleton['bones']}
        if any(not set(m['bones'])<=names for m in motions.values()):raise ValueError('Missing body bone '+char)
        skeleton['animations'].update({'xj_stage_'+n:v for n,v in motions.items()})
        dest=output/source['asset']; dest.parent.mkdir(parents=True)
        dest.with_suffix('.json').write_bytes(json.dumps(skeleton,ensure_ascii=False,separators=(',',':')).encode())
        product[registry[row['name']]]={'name':row['name'],'center':row['centerBone'],'motions':motions}
        manifest.append({'id':char,'clips':[dict(state=n,clip='xj_stage_'+n,kind='stage',blend='add') for n in motions]})
    (output/'clips.json').write_bytes(json.dumps({'characters':manifest},indent=2).encode())
    (output/'public/motions.json').write_bytes(json.dumps(product,ensure_ascii=False,separators=(',',':')).encode())
    for name in ['index.html','review.mjs','review.css']:
        (output/'public'/name).write_bytes((APP/'public_frontend_src/spine-stage/motion-review'/name).read_bytes())
    (output/'SHA256SUMS').write_text(''.join(hashlib.sha256(f.read_bytes()).hexdigest()+'  '+f.relative_to(output).as_posix()+'\n' for f in sorted(output.rglob('*')) if f.is_file()),encoding='utf8',newline='\n')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--reserve',required=True,type=Path)
    p.add_argument('--output',required=True,type=Path);args=p.parse_args();build(args.reserve,args.output)
