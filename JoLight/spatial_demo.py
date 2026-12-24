"""Offline semantic target planning for an invented venue; no device output."""
import json
from .models import ShowIntent
from .spatial import RoomModel, Zone, FixturePose, VenueObject, FixtureRef, spatial_metrics
from .spatial_planner import SpatialPlanner


def example_room():
    return RoomModel("Example", 6, 6, 3.2,
        {"room": Zone("room", "Room", 0, 0, 6, 6),
         "dancefloor": Zone("dancefloor", "Floor", 1, 2, 4, 3)},
        {"Mover": FixturePose("Mover", "moving_spot", 3, .4, 2.5,
                              "dancefloor", .5, .5, 7, 7, .25)},
        {"box": VenueObject("box", "Box", "speaker", 3, 2.7, 0, 1, .7, 2)})


def main():
    room = example_room()
    patch = FixtureRef("Mover")
    planner = SpatialPlanner(room)
    intent = ShowIntent(position="dancefloor_center", movement=.5)
    result = planner.apply(intent, patch, 0)
    print(json.dumps({
        "requested": result.target_original_xy,
        "planned": result.target_xy,
        "pan": result.target_pan,
        "tilt": result.target_tilt,
        "obstacle": result.obstacle_name,
        "avoided": result.obstacle_avoided,
        "metrics": spatial_metrics(room, patch,
            [{"pan": result.target_pan, "tilt": result.target_tilt}], 20),
    }, indent=2))


if __name__ == "__main__":
    main()
