"""Read-only built-in profile semantics for offline learning; manufacturer priors are not measured results."""
from __future__ import annotations
from dataclasses import dataclass, replace

@dataclass(frozen=True, slots=True)
class ResearchRange:
    start: int
    end: int
    label: str
    command: bool = False


@dataclass(frozen=True, slots=True)
class ResearchChannelHint:
    number: int
    name: str
    kind: str
    ranges: tuple[ResearchRange, ...] = ()
    dwell_s: float = 0.24
    dependencies: tuple[tuple[int, int], ...] = ()
    physical_output: bool = False


def _r(start: int, end: int, label: str, command: bool = False) -> ResearchRange:
    return ResearchRange(start, end, label, command)


# Manufacturer tables are priors, not conclusions. The camera observations in a
# research session decide whether the real fixture/firmware behaves accordingly.
BUILTIN_RESEARCH_HINTS: dict[str, tuple[ResearchChannelHint, ...]] = {
    "spotone_11": (
        ResearchChannelHint(1, "Pan", "pan", dwell_s=.28, dependencies=((3, 64), (8, 128))),
        ResearchChannelHint(2, "Pan Fine", "pan_fine", dependencies=((1, 127), (3, 127), (8, 128))),
        ResearchChannelHint(3, "Tilt", "tilt", dwell_s=.28, dependencies=((1, 127), (8, 128))),
        ResearchChannelHint(4, "Tilt Fine", "tilt_fine", dependencies=((1, 127), (3, 127), (8, 128))),
        ResearchChannelHint(5, "Farbrad", "color_wheel", dependencies=((8, 128),)),
        ResearchChannelHint(6, "Goborad", "gobo", dependencies=((8, 128),)),
        ResearchChannelHint(7, "Strobe", "strobe", dependencies=((8, 38),)),
        ResearchChannelHint(8, "Dimmer", "dimmer"),
        ResearchChannelHint(9, "Pan/Tilt-Geschwindigkeit", "movement_speed", dependencies=((8, 26),)),
        ResearchChannelHint(10, "Auto / Sound", "program", (
            _r(0, 59, "Manuell"), _r(60, 134, "Auto"), _r(135, 255, "Sound")), dwell_s=.32),
        ResearchChannelHint(11, "Reset", "reset", (
            _r(0, 249, "Keine Funktion"), _r(250, 255, "Reset", True)), dwell_s=.30),
    ),
    "washq_14": (
        ResearchChannelHint(1, "Pan", "pan", dwell_s=.28, dependencies=((3, 127), (6, 35), (7, 255), (8, 255), (9, 255), (10, 255))),
        ResearchChannelHint(2, "Pan Fine", "pan_fine", dependencies=((1, 127), (3, 127), (6, 35), (7, 255), (8, 255), (9, 255), (10, 255))),
        ResearchChannelHint(3, "Tilt", "tilt", dwell_s=.28, dependencies=((1, 127), (6, 35), (7, 255), (8, 255), (9, 255), (10, 255))),
        ResearchChannelHint(4, "Tilt Fine", "tilt_fine", dependencies=((1, 127), (3, 127), (6, 35), (7, 255), (8, 255), (9, 255), (10, 255))),
        ResearchChannelHint(5, "Pan/Tilt-Geschwindigkeit", "movement_speed", dependencies=((6, 35), (7, 255), (8, 255), (9, 255), (10, 255))),
        ResearchChannelHint(6, "Dimmer / Strobe", "dimmer_strobe", (
            _r(0, 7, "Aus"), _r(8, 134, "Dimmer"), _r(135, 239, "Strobe"), _r(240, 255, "Offen"))),
        ResearchChannelHint(7, "Rot", "red", dependencies=((6, 50), (8, 0), (9, 0), (10, 0))),
        ResearchChannelHint(8, "Grün", "green", dependencies=((6, 50), (7, 0), (9, 0), (10, 0))),
        ResearchChannelHint(9, "Blau", "blue", dependencies=((6, 50), (7, 0), (8, 0), (10, 0))),
        ResearchChannelHint(10, "Weiß", "white", dependencies=((6, 50), (7, 0), (8, 0), (9, 0))),
        ResearchChannelHint(11, "Farbmakro", "color_macro", (
            _r(0, 7, "Manuell"), _r(8, 231, "Farbmakros"), _r(232, 255, "Farbwechsel")), dependencies=((6, 50),)),
        ResearchChannelHint(12, "Farbgeschwindigkeit", "color_speed", dependencies=((6, 50), (11, 240))),
        ResearchChannelHint(13, "Auto / Musik", "program", (
            _r(0, 7, "Manuell"), _r(8, 127, "Auto"), _r(128, 255, "Musik")), dependencies=((6, 50),)),
        ResearchChannelHint(14, "Reset", "reset", (
            _r(0, 149, "Keine Funktion"), _r(150, 200, "Reset", True), _r(201, 255, "Keine Funktion")), dwell_s=.30),
    ),
    "crownfx_22": tuple(
        [ResearchChannelHint(i, ("Rot", "Grün", "Blau", "UV", "Zonen-Strobe")[(i-1) % 5] + f" Zone {(i-1)//5+1}",
                             ("red", "green", "blue", "uv", "strobe")[(i-1) % 5]) for i in range(1, 16)]
        + [ResearchChannelHint(16, "COB Rot", "red"), ResearchChannelHint(17, "COB Grün", "green"),
           ResearchChannelHint(18, "COB Blau", "blue"), ResearchChannelHint(19, "COB Strobe", "strobe"),
           ResearchChannelHint(20, "Strobe-Ring", "strobe_program", (
               _r(0, 5, "Aus"), _r(6, 20, "An"), _r(21, 250, "Strobe"), _r(251, 255, "Sound"))),
           ResearchChannelHint(21, "Automatikprogramm", "program", (
               _r(0,5,"Alle aus"),_r(6,19,"Programm 1"),_r(20,34,"Programm 2"),
               _r(35,48,"Programm 3"),_r(49,63,"Programm 4"),_r(64,77,"Programm 5"),
               _r(78,92,"Programm 6"),_r(93,106,"Programm 7"),_r(107,121,"Programm 8"),
               _r(122,135,"Programm 9"),_r(136,150,"Programm 10"),_r(151,164,"Programm 11"),
               _r(165,179,"Programm 12"),_r(180,193,"Programm 13"),_r(194,208,"Programm 14"),
               _r(209,222,"Programm 15"),_r(223,237,"Programm 16"),_r(238,255,"Programm 17"))),
           ResearchChannelHint(22, "Programmgeschwindigkeit / Sound", "program_speed", (
               _r(0, 250, "Geschwindigkeit"), _r(251, 255, "Sound"))) ]
    ),
    "superfly_5": (
        ResearchChannelHint(1, "Master-Dimmer", "dimmer"),
        ResearchChannelHint(2, "LED-Farbe", "color_wheel", (
            _r(0, 5, "Blackout"), _r(6, 215, "Farben"), _r(216, 230, "Auto Einzelfarbe"), _r(231, 255, "Auto Farbmix")), dependencies=((1, 64),)),
        ResearchChannelHint(3, "LED-Strobe", "strobe", (_r(0, 5, "Aus"), _r(6, 255, "1-20 Hz")), dependencies=((1, 64), (2, 13))),
        ResearchChannelHint(4, "LED-Rotation", "rotation", (_r(0, 5, "Aus"), _r(6, 127, "Index"), _r(128, 255, "Rotation")), dependencies=((1, 64), (2, 13))),
        ResearchChannelHint(5, "Strobe-Programme", "strobe_program", tuple(
            [_r(0, 9, "Blackout")] + [_r(n*10, n*10+9, f"Programm {n}") for n in range(1, 18)] + [_r(180, 255, "An")]), dependencies=((1, 64),)),
    ),
    "hz200_2": (
        ResearchChannelHint(1, "Nebelmenge", "haze", physical_output=True, dwell_s=.30),
        ResearchChannelHint(2, "Lüftergeschwindigkeit", "fan", physical_output=True, dwell_s=.30),
    ),
}


def research_hints(profile: str, channels: int) -> tuple[ResearchChannelHint, ...]:
    known = BUILTIN_RESEARCH_HINTS.get(profile, ())
    by_number = {hint.number: hint for hint in known}
    result=[]
    crown_strobe_dependencies={
        5:((1,96),(2,96),(3,96),(4,96)),10:((6,96),(7,96),(8,96),(9,96)),
        15:((11,96),(12,96),(13,96),(14,96)),19:((16,96),(17,96),(18,96)),
    }
    for i in range(1,channels+1):
        hint=by_number.get(i,ResearchChannelHint(i,f"Kanal {i}","unknown"))
        if profile=="crownfx_22" and i in crown_strobe_dependencies:
            hint=replace(hint,dependencies=crown_strobe_dependencies[i])
        result.append(hint)
    return tuple(result)


def research_baseline(profile: str, channels: int) -> list[int]:
    baselines = {
        "spotone_11": [127, 0, 127, 0, 4, 0, 0, 128, 96, 0, 0],
        "washq_14": [127, 0, 127, 0, 96, 35, 255, 255, 255, 255, 0, 0, 0, 0],
        "crownfx_22": [0] * 22,
        "superfly_5": [64, 13, 0, 0, 0],
        "hz200_2": [0, 0],
    }
    result = list(baselines.get(profile, [0] * channels))
    return (result + [0] * channels)[:channels]


