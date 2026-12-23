"""Synthetic desktop venue example. No device I/O or live fixture configuration."""
from types import SimpleNamespace as NS
from .collision import first_beam_hit
from .venue_objects import new_object


def build_scene():
    zone = NS(name="dancefloor", label="Tanzfläche", x=1, y=3.5,
              width=6, depth=2, center=(4, 4.5))
    wall = new_object("wall", set(), set(), 8, 6)
    wall.update(x=4, y=3, width=.6, depth=.2, height=2.5)
    speaker = new_object("speaker", {wall["id"]}, {wall["name"]}, 8, 6)
    speaker.update(x=1, y=1)
    room = NS(width=8, depth=6, height=3.2, zones={zone.name: zone},
              objects={obj["id"]: NS(**obj) for obj in (wall, speaker)})
    snapshots = []
    for name, origin, target, rgb in (
        ("Blau", (2, 1, 2.5), (2, 5, 0), (40, 100, 255)),
        ("Amber", (4, 1, 2.5), (4, 5, 0), (255, 160, 45)),
    ):
        hit = first_beam_hit(room, origin, target)
        snapshots.append(dict(name=name, fixture=origin, target=target, rgb=rgb,
                              kind="moving_spot", intensity=.8, beam_radius_m=.35,
                              beam_blocked=hit is not None,
                              beam_hit_point=hit.point if hit else None,
                              beam_hit_object=hit.object_name if hit else None))
    return room, snapshots


def main():
    import tkinter as tk
    from .venue3d import Venue3DRenderer

    root = tk.Tk()
    root.title("JoLight – künstliche 3D-Raumansicht")
    root.geometry("1000x700")
    canvas = tk.Canvas(root, bg="#101014", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    room, snapshots = build_scene()
    view = Venue3DRenderer(canvas, room)

    def redraw(event=None):
        view.draw(snapshots, "Offline-Beispiel | Blau frei, Amber trifft die Wand | Kein DMX")

    for event in ("<Configure>", "<B1-Motion>", "<B3-Motion>", "<MouseWheel>",
                  "<Button-4>", "<Button-5>", "<Double-Button-1>"):
        canvas.bind(event, redraw, add="+")
    root.after_idle(redraw)
    root.mainloop()


if __name__ == "__main__":
    main()
