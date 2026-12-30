# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "openstep-parser==2.0.3",
#   "tree-sitter==0.27.0",
#   "tree-sitter-swift==0.7.4",
# ]
# ///
"""Structural verification on a non-Mac host. This does not type-check an iOS build."""

import plistlib
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import tree_sitter_swift
from openstep_parser import OpenStepDecoder
from tree_sitter import Language, Parser

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "ProjectSnow.xcodeproj"


def verify() -> None:
    with (PROJECT / "project.pbxproj").open(encoding="utf-8") as stream:
        project = OpenStepDecoder.ParseFromFile(stream)
    objects = project["objects"]
    (target_id,) = objects[project["rootObject"]]["targets"]
    target = objects[target_id]
    assert target["productType"] == "com.apple.product-type.application"
    assert objects[target["productReference"]]["path"] == "ProjectSnow.app"
    phases = {objects[k]["isa"]: objects[k] for k in target["buildPhases"]}

    def paths(phase):
        return {objects[objects[k]["fileRef"]]["path"] for k in phases[phase]["files"]}

    sources = sorted([*ROOT.glob("App/*.swift"), *ROOT.glob("Core/*.swift")])
    assert paths("PBXSourcesBuildPhase") == {f.relative_to(ROOT).as_posix() for f in sources}
    assert paths("PBXResourcesBuildPhase") == {
        "Resources/PrivacyInfo.xcprivacy",
        "Resources/WebBridge.js",
        "Generated/Resident",
        "Generated/Assets.xcassets",
    }
    assert "--check --release" in phases["PBXShellScriptBuildPhase"]["shellScript"]
    for entry in objects.values():
        if entry["isa"] == "PBXFileReference" and entry["sourceTree"] == "SOURCE_ROOT":
            if not entry["path"].startswith("Generated/"):
                assert (ROOT / entry["path"]).is_file(), entry["path"]
    configs = objects[target["buildConfigurationList"]]["buildConfigurations"]
    assert {objects[objects[c]["baseConfigurationReference"]]["path"] for c in configs} == {
        "Config/Debug.xcconfig",
        "Config/Release.xcconfig",
    }
    scheme = ET.parse(PROJECT / "xcshareddata/xcschemes/ProjectSnow.xcscheme")
    assert {node.attrib["BlueprintIdentifier"] for node in scheme.iter("BuildableReference")} == {target_id}
    assert scheme.find("ArchiveAction").attrib["buildConfiguration"] == "Release"

    def plist(path):
        return plistlib.loads((ROOT / path).read_bytes())

    info = plist("Config/Info.plist")
    assert info["CFBundleDisplayName"] == "小吉终端"
    assert info["WKAppBoundDomains"] == ["snow.xiaob.dev", "challenges.cloudflare.com"]
    assert "NSAppTransportSecurity" not in info
    assert info["UIBackgroundModes"] == ["fetch"]
    (backup,) = info["UTExportedTypeDeclarations"]
    assert backup["UTTypeIdentifier"] == "com.projectsnow.mobile.backup"
    assert set(backup["UTTypeConformsTo"]) == {"public.data", "public.content"}
    assert backup["UTTypeTagSpecification"] == {"public.filename-extension": ["snow"]}
    assert info["NSPhotoLibraryAddUsageDescription"]
    assert "CFBundleDocumentTypes" not in info  # Import only from the in-app file picker.
    task_id = "com.projectsnow.mobile.ios.record-refresh"
    device_id = "com.projectsnow.mobile.ios.device-letters"
    assert info["BGTaskSchedulerPermittedIdentifiers"] == [task_id, device_id]
    alerts = (ROOT / "App/CloudAlerts.swift").read_text(encoding="utf-8")
    assert f'private let identifier = "{task_id}"' in alerts
    letters = (ROOT / "App/DeviceLetters.swift").read_text(encoding="utf-8")
    assert f'private let identifier = "{device_id}"' in letters
    assert "deviceLetter(" not in alerts and "recordAlerts(" not in letters
    entitlements = plist("Config/ProjectSnow.entitlements")
    assert entitlements["aps-environment"] == "$(SNOW_APS_ENTITLEMENT)"
    assert entitlements["com.apple.developer.associated-domains"] == ["webcredentials:snow.xiaob.dev"]
    privacy = plist("Resources/PrivacyInfo.xcprivacy")
    assert not privacy["NSPrivacyTracking"] and not privacy["NSPrivacyTrackingDomains"]
    assert all(
        not entry["NSPrivacyCollectedDataTypeTracking"] for entry in privacy["NSPrivacyCollectedDataTypes"]
    )
    base = (ROOT / "Config/Base.xcconfig").read_text(encoding="utf-8")
    debug = (ROOT / "Config/Debug.xcconfig").read_text(encoding="utf-8")
    assert "MARKETING_VERSION = 2.1.0" in base and "SNOW_APNS_ENVIRONMENT = production" in base
    assert "SNOW_APNS_ENVIRONMENT = sandbox" in debug and "SNOW_APS_ENTITLEMENT = development" in debug
    assert "DEVELOPMENT_TEAM =" not in base

    parser = Parser(Language(tree_sitter_swift.language()))
    tests = [*ROOT.glob("CoreTests/*.swift"), ROOT / "Package.swift"]
    for path in sources + tests:
        raw = path.read_bytes()
        assert not parser.parse(raw).root_node.has_error, f"Swift syntax tree has errors in {path.name}"
        assert not re.search(rb"\b(print|debugPrint|NSLog|os_log)\s*\(", raw), path.name
    print(
        "Verified Xcode references, scheme, plists and "
        f"{len(sources + tests)} Swift syntax trees; no SDK build"
    )


if __name__ == "__main__":
    verify()
