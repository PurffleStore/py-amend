"""What has to be cleared on a page for a drawn shape or a picture to disappear."""
from engine.scene import Box, Element, touches

MITER_LIMIT = 10.0           # of line width; what PDF uses when a file does not say it
SPOTS = 9                    # places tried per direction to take off one picture without touching another
SPOT = 0.2                   # points around such a place


def apart(boxes: list[Box]) -> list[list[Box]]:
    """Groups without overlap: MuPDF leaves a shape that lies in one box when another one touches it only partly."""
    groups: list[list[Box]] = []
    for box in dict.fromkeys(boxes):
        group = next((g for g in groups if not any(touches(box, other) for other in g)), None)
        if group is None:
            groups.append([box])
        else:
            group.append(box)
    return groups


def cleared_for(shape: Element) -> Box:
    """The place that has to be cleared for a shape to go. MuPDF counts the longest sharp corner a line could have as part of it."""
    width = shape.props.get("stroke_width") or 0.0
    has_sharp_corners = any(d.get("color") and not d.get("lineJoin") for d in shape.raw["drawings"])
    grow = 1.0 + width * (MITER_LIMIT if has_sharp_corners else 1.0)
    return shape.bbox[0] - grow, shape.bbox[1] - grow, shape.bbox[2] + grow, shape.bbox[3] + grow


def spot_on(picture: Element, others: list[Box]) -> Box | None:
    """A place near the middle of a picture where none of `others` lies. MuPDF takes off every picture that a cleared place touches."""
    middle = (SPOTS + 1) / 2
    steps = sorted(((a, b) for a in range(1, SPOTS + 1) for b in range(1, SPOTS + 1)), key=lambda s: abs(s[0] - middle) + abs(s[1] - middle))
    for a, b in steps:
        x, y = picture.bbox[0] + a * picture.width / (SPOTS + 1), picture.bbox[1] + b * picture.height / (SPOTS + 1)
        spot = (x - SPOT, y - SPOT, x + SPOT, y + SPOT)
        if not any(touches(spot, other, 0.5) for other in others):
            return spot
    return None
