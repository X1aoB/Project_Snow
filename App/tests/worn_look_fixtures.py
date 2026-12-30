"""In-memory selections for route tests. test_wardrobe_release exercises the disk verifier."""
from types import MappingProxyType

from backend.snow_app.wardrobe_release import Wardrobe, WornLook


def selections(*owners):
    wardrobe = object.__new__(Wardrobe)
    wardrobe.looks = MappingProxyType({
        f"look-test-{i}": WornLook(owner, f"合成时装{i}", f"合成装甲{i}")
        for i, owner in enumerate(owners)
    })
    return wardrobe
