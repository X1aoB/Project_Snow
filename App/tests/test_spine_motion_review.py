from scripts.build_spine_motion_review import MOTIONS, generate


def test_proposed_stage_clips_return_to_setup_and_exclude_face_and_arms():
    rig = {"scale":400,"torso":"body","chest":"chest","neck":"neck","head":"face",
           "arms":[{"upper":"arm","forearm":"forearm"}]}
    for motion in MOTIONS:
        clip = generate(rig,"center",motion,.85,{"face_bones":["face"]})
        assert set(clip["bones"])=={"center","body","chest","neck"}
        center = clip["bones"]["center"]["translate"]
        assert any(frame["x"] or frame["y"] for frame in center)
        for timelines in clip["bones"].values():
            for events in timelines.values():
                for event in events:
                    assert abs(event["time"]*30-round(event["time"]*30)) < 1e-7
                assert events[0]["time"] == 0
                for name in ("x","y","angle"):
                    assert not events[0].get(name,0)
                    assert not events[-1].get(name,0)


def test_overlapping_arm_names_do_not_become_body_rotation_tracks():
    rig = {"scale":400,"torso":"upper","chest":"lower","neck":"neck","head":"head",
           "arms":[{"upper":"upper","forearm":"lower"}]}
    clip = generate(rig,"center","recoil",1,{"face_bones":[]})
    assert set(clip["bones"]) == {"center","neck","head"}
