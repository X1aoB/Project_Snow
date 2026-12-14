"""Operator-local registry; private IDs and authorization documents never reach Git/API."""
import json
from pathlib import Path
from .security import Voice,require,digest

def load_registry(path):
    path=Path(path).resolve();raw=path.read_bytes();require(len(raw)<=1024*1024)
    document=json.loads(raw);require(document.get('schema')=='project-snow-voice-registry-1')
    result=[];seen=set()
    for item in document.get('voices',[]):
        require(item['key'] not in seen);seen.add(item['key']);kind=item['kind']
        require(kind in {'private_clone','designed','authorized'})
        hashes=[]
        if kind=='authorized':
            for party in ['performer','game_owner']:
                proof=item['authorizations'][party];file=(path.parent/proof['path']).resolve()
                require(file.is_relative_to(path.parent) and file.is_file() and not file.is_symlink(),'voice_rights_document_missing')
                expected=proof['sha256'];require(digest(file.read_bytes())==expected,'voice_rights_document_changed');hashes.append(expected)
        result.append(Voice(key=item['key'],character_id=item['character_id'],provider=item['provider'],model=item['model'],kind=kind,
            source_sha256=item['source_sha256'],provider_voice=item.get('provider_voice',''),authorization_sha256=tuple(hashes),design_prompt=item.get('design_prompt','')))
    require(len(result)<=128)
    return result
