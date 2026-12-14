"""Freeze and reconstruct the unsigned, loopback-only 2.0.0 review candidate.

Only temporary indexes are written. Each binary patch is independently applicable
in a fresh clone containing the three signed input commits.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "App"))
from ops.verify_spine_release import verify as verify_spine
from scripts.prepare_group_main_candidate import digest, dump, freeze_tree, inventory, verify_source_tree
from scripts.prepare_group_candidate import extract_archive

GROUP = "5554f9ecd5053d3c1b9150abb68724e6cfd2c000"
MAIN = "a75b14340637808919795238b31ea90030521929"
SPINE = "ee12910b9a47e58aab63bd49238b1bbcb3c8ca2a"
PACKAGES = {7:"合并后共享舞台与群角色规则",8:"通讯器与群聊天界面",9:"批准动作与单人和聚会动态舞台",
            10:"主动消息、贴纸、记忆与邀请",11:"搜索、引用及其余群功能",12:"骨骼动作本机对照",13:"发布配置、隐私、验证与候选"}
RC03_ID = "b8ba3d8ca322617499dc51fc64e249c016451aa53bbcc0729cd57c526bab0ad8"
RC03_PLAN_PREFIX = "6fd73b3697f04de0c08afdc9ca70bf5482c9d63863ac614c0318ccd3de8df2f6"
RC03_SUMS = "63330a1fae164aab57d7a3cd08875156d20c4a86076f6a4d64aff806705c69d7"
SAFE_ROOTS = (".github/", "App/")


def git(root, *args, env=None, data=None):
    return subprocess.check_output(["git", "-c", "core.autocrlf=false", *args], cwd=root, env=env, input=data)


def oid(root, *args, env=None):
    return git(root, *args, env=env).decode("ascii").strip()


def tree_entries(root, tree):
    entries = {}
    for row in git(root, "ls-tree", "-r", "-z", tree).split(b"\0"):
        if row:
            info, name = row.split(b"\t", 1)
            mode, kind, blob = info.decode().split()
            if kind != "blob":
                raise ValueError("only ordinary source blobs may enter the candidate")
            entries[name.decode()] = (mode, blob)
    return entries


def update(root, env, changes):
    rows = []
    for name, entry in sorted(changes.items()):
        if not name.startswith(SAFE_ROOTS) and name != ".gitattributes":
            raise ValueError("unexpected change outside the product: " + name)
        if entry and (Path(name).suffix.lower() in {".atlas",".skel",".webp",".pem",".pyc",".zip"}
                      or name.startswith(("App/runtime/","App/.venv/"))):
            raise ValueError("unexpected generated material: " + name)
        mode, blob = entry or ("0","0"*40)
        rows.append(f"{mode} {blob}\t{name}\0".encode())
    if rows:
        git(root, "update-index", "-z", "--index-info", env=env, data=b"".join(rows))


def stage_for(name):
    explicit = re.search(r"/2\.0\.0/C-N(7|8|9|10|11|12|13)/",name)
    if explicit:
        return int(explicit.group(1))
    if name in {"App/backend/snow_app/config.py","App/backend/snow_app/public_main.py","App/public_frontend/app.css",
                "App/public_frontend/modules/group-tools.mjs","App/public_frontend/modules/group-pages.mjs",
                "App/public_frontend/modules/communicator-tools.mjs"}:
        # Static ESM imports must exist when C-N8 first opens a conversation.
        # Their optional features are activated by later protocol/flag batches.
        return 8
    if "motion-review" in name or "motion_review" in name:
        return 12
    if "spine" in name or "/character-stage/" in name or "group-stage" in name:
        return 9
    if any(s in name for s in ("group_memory","communicator_memory","group_protocol_v2","group-chat-v2","group_extended_protocol","communicator-tools", "communicator_controls")):
        return 10
    if any(s in name for s in ("group-tools","group-communicator","group-pages","check_communicator_browser","communicator_ui")):
        return 11
    if "public_frontend/modules/group-" in name or name.endswith(("/app.js","/style.css","/styles.css")):
        return 8
    if "group_speaker" in name or "mutate_group_backend" in name or "group_postgres" in name:
        return 7
    return 13


def milestones(root, index, source, main):
    env = dict(os.environ,GIT_INDEX_FILE=str(index))
    git(root,"read-tree",main,env=env)
    final = tree_entries(root,source)
    former = tree_entries(root,main)
    spine = tree_entries(root,SPINE)
    incoming = {}
    for row in (root/"App/docs/2.0.0/C-N7/spine-blobs.txt").read_text(encoding="utf-8").splitlines():
        blob, name = row.split("  ",1)
        if spine[name][1] != blob:
            raise ValueError("incorrect Spine source " + name)
        incoming[name] = final[name] if name == ".gitattributes" else spine[name]
    update(root,env,incoming)
    yield "merge-spine","合并 Spine 签名分支与文本属性",oid(root,"write-tree",env=env),SPINE
    former.update(incoming)
    changed = {p for p in former.keys()|final.keys() if former.get(p)!=final.get(p)}
    for number,title in PACKAGES.items():
        snapshots = [root/f"App/runtime/communicator-snapshots/2.0.0-01/C-N{number}"]
        if number == 7:
            snapshots.append(root/"App/runtime/spine-stage-n7/2026.12.02.01")
        if number in {9,12}:
            snapshots.append(root/f"App/runtime/spine-stage-handoff/C-N{number}/2026.12.03.01")
        changes={p:final.get(p) for p in changed if stage_for(p)==number}
        for directory in snapshots:
            for sums in sorted(directory.glob("*SHA256SUMS")):
                for row in sums.read_text(encoding="utf-8-sig").splitlines():
                    sha,name = row.split("  ",1)
                    raw = (directory/name).read_bytes()
                    if hashlib.sha256(raw).hexdigest()!=sha:
                        raise ValueError("source snapshot changed: " + name)
                    blob = git(root,"hash-object","-w","--stdin",data=raw.replace(b"\r\n",b"\n")).decode().strip()
                    changes[name] = (final.get(name,former.get(name,("100644",None)))[0],blob)
        if number in {8,11}:
            package=f"C-N{number}"
            receipt=json.loads((root/f"App/docs/2.0.0/{package}/snapshot.json").read_bytes())
            archive=root/f"App/runtime/communicator-ui-snapshots/20261203T091201438780Z/{package}/source.zip"
            if hashlib.sha256(archive.read_bytes()).hexdigest()!=receipt["archive_sha256"]:
                raise ValueError("UI snapshot archive differs at "+package)
            with zipfile.ZipFile(archive) as zipped:
                if set(zipped.namelist())!={row["path"] for row in receipt["files"]}:
                    raise ValueError("UI snapshot members differ at "+package)
                for row in receipt["files"]:
                    name=row["path"]
                    raw=zipped.read(name)
                    if hashlib.sha256(raw).hexdigest()!=row["sha256"]:
                        raise ValueError("UI snapshot file differs: "+name)
                    blob=git(root,"hash-object","-w","--stdin",data=raw.replace(b"\r\n",b"\n")).decode().strip()
                    changes[name]=(final.get(name,("100644",None))[0],blob)
        update(root,env,changes)
        if number in {7,8,9}:
            # Fingerprint only assets available at this milestone. The final
            # manifest also names renderer modules that arrive with C-N9.
            manifest_name="App/public_frontend/assets-manifest.json"
            files=tree_entries(root,oid(root,"write-tree",env=env))
            manifest=json.loads(git(root,"cat-file","blob",final[manifest_name][1]))
            rows=[row for row in manifest["assets"] if "App/"+row["source"] in files]
            urls={row["public_url"] for row in rows}
            for row in rows:
                if "dependencies" in row:
                    # Existing module revisions can predate references introduced by a later batch.
                    contents=git(root,"cat-file","blob",files["App/"+row["source"]][1]).decode("utf-8")
                    def referenced(url):
                        relative=posixpath.relpath(url,posixpath.dirname(row["public_url"]))
                        relative=relative if relative.startswith(".") else "./"+relative
                        return any(q+ref+q in contents for ref in (url,relative) for q in ("'",'"'))
                    row["dependencies"]=[url for url in row["dependencies"] if url in urls and referenced(url)]
            manifest["assets"]=rows
            raw=(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode()
            blob=git(root,"hash-object","-w","--stdin",data=raw).decode().strip()
            update(root,env,{manifest_name:(final[manifest_name][0],blob)})
        if number == 13:
            # A file can span packages. Bind every final revision even when an
            # earlier source snapshot remains essential to a reviewable commit.
            current = tree_entries(root,oid(root,"write-tree",env=env))
            update(root,env,{p:final.get(p) for p in current.keys()|final.keys() if current.get(p)!=final.get(p)})
        yield f"C-N{number}",title,oid(root,"write-tree",env=env),None


def fingerprint(source, target):
    for folder in ("frontend","public_frontend"):
        shutil.copytree(source/"App"/folder,target/folder)
    subprocess.run([sys.executable,"-B",str(source/"App/scripts/fingerprint_public_frontend.py"),
                    "--app-root",str(target)],cwd=source,check=True,stdout=subprocess.DEVNULL)
    return digest(inventory(target))


def checksums(directory, files):
    content = "".join(hashlib.sha256(p.read_bytes()).hexdigest()+"  "+p.relative_to(directory).as_posix()+"\n" for p in files)
    (directory/"SHA256SUMS").write_bytes(content.encode())


def verify_review_bundle(directory, expected_id=None):
    plan=json.loads((directory/"signing-plan.json").read_bytes())
    receipt=json.loads((directory/"candidate-receipt.json").read_bytes())
    calculated=digest({k:v for k,v in receipt.items() if k!="receipt_id"})
    if (receipt.get("schema")!="communicator-local-review-2.0.0" or receipt.get("base")!=MAIN
            or receipt.get("human_approval") is not False or receipt.get("publishable") is not False
            or receipt.get("source_commit") is not None or receipt["receipt_id"]!=calculated
            or (expected_id is not None and expected_id!=calculated)):
        raise ValueError("invalid local review receipt")
    if plan.get("requires_user_phrase") != "我在电脑前":
        raise ValueError("local signature requires the reviewer to be present")
    if [plan["group"],plan["main"],plan["spine"]] != [GROUP,MAIN,SPINE]:
        raise ValueError("candidate parent mismatch")
    if hashlib.sha256((directory/"signing-plan.json").read_bytes()).hexdigest()!=receipt["signing_plan_sha256"]:
        raise ValueError("signing plan is not bound by the receipt")
    labels=["merge-main","merge-spine",*[f"C-N{n}" for n in PACKAGES]]
    if "previous_receipt_id" in receipt:
        if receipt["previous_receipt_id"] != RC03_ID or digest(plan["batches"][:9]) != RC03_PLAN_PREFIX:
            raise ValueError("reviewed rc.03 batches changed")
        labels.extend(("C-N14", "C-N15"))
    if [item["label"] for item in plan["batches"]]!=labels:
        raise ValueError("invalid signing batch sequence")
    previous="6e6401b5cf126d2aa908d96d2f2ba4e1900fff74"  # GROUP^{tree}
    fixed={"merge-main":"d3b85b64187b32f9a60c1c9c6378bf9131333b13","merge-spine":"0a3bbc7536b236a13fa113b6a8f9c30bfb9c3116"}
    for batch in plan["batches"]:
        label=batch["label"]
        if (batch["base_tree"]!=previous or not re.fullmatch("[a-f0-9]{40}",batch["expected_tree"])
                or batch["additional_merge_parent"]!={"merge-main":MAIN,"merge-spine":SPINE}.get(label)
                or (label in fixed and batch["expected_tree"]!=fixed[label])):
            raise ValueError("invalid signing tree or parent at "+label)
        if hashlib.sha256((directory/"patches"/(label+".patch")).read_bytes()).hexdigest()!=batch["patch_sha256"]:
            raise ValueError("invalid patch "+label)
        previous=batch["expected_tree"]
    if previous!=receipt["source_tree"]:
        raise ValueError("last signing tree differs from review source")
    verify_spine((directory/"spine").resolve(),receipt["spine"]["sha256"])
    if digest(inventory(directory/"motion-review/public"))!=receipt["motion_sha256"]:
        raise ValueError("motion comparison differs from receipt")
    return plan,receipt


def replay(repo, directory, target):
    plan,receipt=verify_review_bundle(directory)
    target.mkdir(parents=True,exist_ok=False)
    with tempfile.TemporaryDirectory(dir=target) as work:
        env = dict(os.environ,GIT_INDEX_FILE=str(Path(work)/"index"))
        git(repo,"read-tree",GROUP,env=env)
        for batch in plan["batches"]:
            patch = (directory/"patches"/(batch["label"]+".patch")).read_bytes()
            if hashlib.sha256(patch).hexdigest()!=batch["patch_sha256"]:
                raise ValueError("invalid patch " + batch["label"])
            if patch:
                git(repo,"apply","--cached","--binary","--whitespace=nowarn","-",env=env,data=patch)
            if oid(repo,"write-tree",env=env)!=batch["expected_tree"]:
                raise ValueError("replay differs at "+batch["label"])
            if batch["label"] in {"C-N7","C-N8","C-N9"}:
                milestone=Path(work)/batch["label"]
                extract_archive(repo,batch["expected_tree"],milestone,"App/public_frontend","App/frontend",
                                "App/scripts/fingerprint_public_frontend.py")
                fingerprint(milestone,milestone/"dist")
    source = target/"source"
    extract_archive(repo,receipt["source_tree"],source)
    verify_source_tree(repo,receipt["source_tree"],source)
    if digest(inventory(source))!=receipt["source_sha256"] or fingerprint(source,target/"frontend")!=receipt["frontend_sha256"]:
        raise ValueError("rebuilt source or frontend differs")
    if digest({k:v for k,v in receipt.items() if k!="receipt_id"})!=receipt["receipt_id"]:
        raise ValueError("invalid receipt")
    print(f"Reconstructed {len(plan['batches'])} trees and the frontend:",receipt["receipt_id"],flush=True)


def reviewed_prefix(directory, target):
    plan, receipt = verify_review_bundle(directory, RC03_ID)
    sums = directory / "SHA256SUMS"
    if hashlib.sha256(sums.read_bytes()).hexdigest() != RC03_SUMS or digest(plan["batches"]) != RC03_PLAN_PREFIX:
        raise ValueError("unexpected reviewed source")
    for line in sums.read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != expected:
            raise ValueError("rc.03 file changed: " + name)
    shutil.copytree(directory / "patches", target / "patches", dirs_exist_ok=True)
    shutil.copytree(directory / "packages", target / "packages")
    return plan["batches"], receipt["source_tree"]


def fixes_tree(repo, previous, final, snapshot, scratch):
    """Overlay just the C-N14 file revisions on the reviewed C-N13 tree."""
    latest = tree_entries(repo, final)
    env = dict(os.environ, GIT_INDEX_FILE=str(scratch / "fixes.index"))
    git(repo, "read-tree", previous, env=env)
    additions = {}
    for file in sorted(snapshot.rglob("*")):
        if file.is_file():
            name = file.relative_to(snapshot).as_posix()
            if file.is_symlink() or name not in latest:
                raise ValueError("unexpected C-N14 source: " + name)
            blob = git(repo, "hash-object", "-w", "--stdin", data=file.read_bytes().replace(b"\r\n", b"\n"))
            additions[name] = (latest[name][0], blob.decode().strip())
    if "App/docs/2.0.0/C-N14/HANDOFF.md" not in additions:
        raise ValueError("missing C-N14 handoff snapshot")
    update(repo, env, additions)
    return oid(repo, "write-tree", env=env)


def build(root,target,spine,motions,previous_bundle=None,n14_snapshot=None):
    if git(root,"symbolic-ref","--short","HEAD").strip()!=b"codex/group-chat-main" or oid(root,"rev-parse","HEAD")!=GROUP or oid(root,"rev-parse","MERGE_HEAD")!=MAIN:
        raise ValueError("initial unsigned merge has changed")
    target.mkdir(parents=True,exist_ok=False)
    (target/"patches").mkdir()
    final = freeze_tree(root)
    source = target/"source"
    extract_archive(root,final,source)
    verify_source_tree(root,final,source)
    spine_check = verify_spine(spine.resolve(),(source/"App/ops/candidate-flags/2.0.0-spine.sha256").read_text(encoding="utf-8").strip().split()[0])
    with tempfile.TemporaryDirectory(dir=target) as work:
        if previous_bundle is None:
            main = oid(root,"merge-tree","--write-tree",GROUP,MAIN)
            batches = [("merge-main","合并 1.4.1 签名主线",main,MAIN), *milestones(root,Path(work)/"index",final,main)]
            plan = []
            previous = GROUP
        else:
            plan, previous = reviewed_prefix(previous_bundle, target)
            n14 = fixes_tree(root, previous, final, n14_snapshot, Path(work))
            batches = [("C-N14", "修正群聊显示、聚会状态与角色规则准备", n14, None),
                       ("C-N15", "按角色生成群聊、共享经历与逐条恢复", final, None)]
    for label,title,tree,additional_parent in batches:
        patch = git(root,"diff","--no-ext-diff","--no-renames","--full-index","--binary",previous,tree)
        (target/"patches"/(label+".patch")).write_bytes(patch)
        names = [n.decode() for n in git(root,"diff","--name-only","-z",previous,tree).split(b"\0") if n]
        if label.startswith("C-N"):
            package=target/"packages"/label
            entries=tree_entries(root,tree)
            present=[name for name in names if name in entries]
            package.mkdir(parents=True)
            if present:
                extract_archive(root,tree,package/"source",*present)
            dump(package/"changes.json", {p:list(entries[p]) if p in entries else None for p in names})
            checksums(package,sorted(p for p in package.rglob("*") if p.is_file()))
        plan.append(dict(label=label,description=title,base_tree=oid(root,"rev-parse",previous+"^{tree}"),
                         expected_tree=tree,additional_merge_parent=additional_parent,files=names,
                         patch_sha256=hashlib.sha256(patch).hexdigest()))
        previous = tree
    if previous!=final:
        raise ValueError("package snapshots differ from source")
    dump(target/"signing-plan.json",dict(group=GROUP,main=MAIN,spine=SPINE,batches=plan,requires_user_phrase="我在电脑前"))
    shutil.copytree(spine/"public",target/"spine/public")
    for name in ("SHA256SUMS","KNOWN-ISSUES.md","character-map.json","texture-quality.json"):
        shutil.copy2(spine/name,target/"spine"/name)
    verify_spine((target/"spine").resolve(),spine_check["sha256"])
    shutil.copytree(motions/"public",target/"motion-review/public")
    motion_hash=digest(inventory(target/"motion-review/public"))
    inputs={"data_manifest":"fc29b289e717ce767745d2496d3d7a8dbef726c01a132b74b23fd34e11ba460d",
            "media_manifest":"9739c993d5fea7ac2cb6395ba4b23f4c26d1da1a93a6c8255e0c373fa580cd60",
            "stickers_manifest":"6ed54ffbb6feffb7ecf145074a574ae45ecc37a6b04a63220a4c08a2616bb2d1"}
    front = fingerprint(source,target/"frontend")
    receipt = dict(schema="communicator-local-review-2.0.0",human_approval=False,publishable=False,source_commit=None,
                   base=MAIN,source_tree=final,source_sha256=digest(inventory(source)),frontend_sha256=front,
                   motion_sha256=motion_hash,external_inputs=inputs,signing_plan_sha256=hashlib.sha256((target/"signing-plan.json").read_bytes()).hexdigest(),spine=spine_check)
    if previous_bundle is not None:
        receipt["previous_receipt_id"] = RC03_ID
    receipt["receipt_id"]=digest(receipt)
    dump(target/"candidate-receipt.json",receipt)
    checksums(target,sorted(p for p in target.rglob("*") if p.is_file()))
    print("Local candidate",receipt["receipt_id"],flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo",type=Path,default=ROOT)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--replay",type=Path,help="Frozen candidate with signed input references and binary patches")
    parser.add_argument("--spine",type=Path,default=ROOT/"App/runtime/spine-approved/2026.12.03.05")
    parser.add_argument("--motions",type=Path,default=ROOT/"App/runtime/spine-motion/2026.12.03.01")
    parser.add_argument("--extend", type=Path, help="Keep all nine reviewed rc.03 batches and append the two corrections")
    parser.add_argument("--n14-snapshot", type=Path, default=ROOT/"App/runtime/rc04-n14-files")
    args=parser.parse_args()
    if args.replay:
        replay(args.repo.resolve(),args.replay.resolve(),args.output.resolve())
    else:
        build(args.repo.resolve(),args.output.resolve(),args.spine.resolve(),args.motions.resolve(),
              args.extend.resolve(strict=True) if args.extend else None,args.n14_snapshot.resolve())
