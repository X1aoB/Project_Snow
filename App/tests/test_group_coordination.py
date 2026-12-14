"""Coordination-owned capability defaults and production asset registration."""
from pathlib import Path
from unittest.mock import patch
import json
import re
import shutil

from backend.snow_app.config import PublicSettings
from scripts.fingerprint_public_frontend import fingerprint

APP=Path(__file__).resolve().parents[1]

def test_group_flags_default_off_and_independent():
    with patch('backend.snow_app.config.load_dotenv',None),patch.dict('os.environ',{},clear=True):
        config=PublicSettings.from_environment()
        assert not config.group_chat_v1 and not config.gathering_v1
        with patch.dict('os.environ',{'PUBLIC_GROUP_CHAT_V1':'true'}):
            config=PublicSettings.from_environment();assert config.group_chat_v1 and not config.gathering_v1
        with patch.dict('os.environ',{'PUBLIC_GATHERING_V1':'true'}):
            config=PublicSettings.from_environment();assert not config.group_chat_v1 and config.gathering_v1

def test_group_relative_imports_and_css_are_fingerprinted_deterministically(tmp_path):
    reports=[]
    for run in ('one','two'):
        root=tmp_path/run
        for folder in ('public_frontend','frontend'):shutil.copytree(APP/folder,root/folder)
        report=fingerprint(root);reports.append(report)
        ui=(root/report['files']['public_frontend/ui/groups.js']).read_text(encoding='utf-8')
        assert report['assets']['/modules/group-client.mjs'] in ui
        assert '"/modules/group-client.mjs"' not in ui
        # Every relative group import must be registered, rewritten and versioned.
        # This catches helpers newly added by C, not just the original fixed list.
        for original in (APP/'public_frontend/modules').glob('group-*.mjs'):
            built=(root/report['files']['public_frontend/modules/'+original.name]).read_text(encoding='utf-8')
            for relative in re.findall(r"from\s+['\"](\./[^'\"]+)['\"]",original.read_text(encoding='utf-8')):
                public='/modules/'+relative.removeprefix('./')
                assert public in report['assets'],public
                assert report['assets'][public] != public
                assert report['assets'][public] in built
                assert relative not in built
        stage=(root/report['files']['public_frontend/modules/character-stage/character-stage.mjs']).read_text(encoding='utf-8')
        assert report['assets']['/modules/character-stage/model.mjs'] in stage
        assert not any('spine-webgl' in value or '/vendor/' in value for value in report['files'])
        assert fingerprint(root)==report
    assert reports[0]==reports[1]
