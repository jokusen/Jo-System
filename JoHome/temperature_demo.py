# SPDX-License-Identifier: MIT
"""Display a synthetic temperature history without network or hardware."""

# Synthetic example values, dedicated to the public domain under CC0-1.0.
EXAMPLE = (
    ("08:00", 18.5),
    ("09:00", 19.0),
    ("10:00", None),
    ("11:00", 20.2),
    ("12:00", 20.0),
)


def render(points=EXAMPLE):
    lines = ["JoHome: Temperaturverlauf (erfundene Beispieldaten)", "", "Uhr    Temperatur"]
    for time, temperature in points:
        value = "[Messlücke]" if temperature is None else f"{temperature:.1f} °C"
        lines.append(f"{time}  {value}")
    return "\n".join(lines)


if __name__ == "__main__":
    print(render())
