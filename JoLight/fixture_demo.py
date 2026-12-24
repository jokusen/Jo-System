"""Offline preview: existing semantic show intentions to example channel values."""
from dataclasses import replace
import json

from .brain_demo import run_demo as run_brain_demo
from .fixtures import FixturePatch, PROFILES
from .generic_profiles import GenericChannel, GenericFixtureProfile
from .models import ShowIntent


def run_demo():
    """Only fictitious fixtures and synthetic feature rows, never device output."""
    spot = FixturePatch("Virtual spot", "spotone_11", 101)
    table = FixturePatch("Virtual table", "example_rgbw", 401)
    table_profile = GenericFixtureProfile(
        "example_rgbw", "Virtual RGBW", 5, ("dimmer", "color.rgbw"),
        [GenericChannel(i, kind) for i, kind in enumerate(
            ("dimmer", "red", "green", "blue", "white"), 1)])
    output = []
    for row in run_brain_demo():
        second = row["second"]
        party = replace(ShowIntent(**row["party"]), strobe=0, haze=0, accent=0)
        calm = replace(ShowIntent(**row["table"]), strobe=0, haze=0, accent=0)
        output.append({
            "second": second,
            "scene": party.scene,
            "virtual_spot_values": PROFILES[spot.profile].render(party, second, second / 2, spot),
            "virtual_table_values": table_profile.render(calm, second, second / 2, table),
        })
    return output


if __name__ == "__main__":
    print(json.dumps(run_demo(), ensure_ascii=False, indent=2))
