"""Equal sizes for the buttons of one page, when the instructions ask for it.

Buttons below each other get the same left and right edge; each stays as high as its content, because equal heights would make
them cover one another. Buttons side by side get the same width and height as far as there is room.
"""
from engine.scene import Box, area, overlap_1d

NESTED = 0.8                 # share of a button inside a larger one from which it is a detail of that one and keeps its size
SIDE_BY_SIDE = 0.5           # share of the lower button's height at which two buttons stand in one row
SAME_COLUMN = 0.5            # share of the narrower button's width
TOUCHING = 1.0               # points two buttons may share without covering one another


def even_boxes(boxes: list[Box], width: float) -> list[Box]:
    """The boxes of all buttons of one page, in the same order. `width` is that of the page."""
    result = list(boxes)
    free = [i for i in range(len(boxes)) if not any(_is_detail(boxes[i], other) for other in boxes)]
    beside = {i: [k for k in free if k != i and _in_one_row(boxes[i], boxes[k])] for i in free}
    alone = [i for i in free if not beside[i]]
    columns = _columns(boxes, [i for i in free if beside[i]])
    for column in (alone, *columns):
        _set_edges(result, column, min((boxes[i][0] for i in column), default=0.0), max((boxes[i][2] for i in column), default=0.0))
    _widen(result, columns, width)
    result = wide = _without_new_overlaps(boxes, result, boxes)
    result = list(result)
    for i in free:
        if len(beside[i]) == 1 and beside[beside[i][0]] == [i]:
            other = boxes[beside[i][0]]
            result[i] = result[i][0], min(boxes[i][1], other[1]), result[i][2], max(boxes[i][3], other[3])
    return _without_new_overlaps(boxes, result, wide)        # without room for equal heights, equal widths are left


def _overlap(a: Box, b: Box) -> tuple[float, float]:
    return max(0.0, overlap_1d(a[0], a[2], b[0], b[2])), max(0.0, overlap_1d(a[1], a[3], b[1], b[3]))


def _is_detail(box: Box, other: Box) -> bool:
    wide, high = _overlap(box, other)
    return area(other) > area(box) and wide * high >= NESTED * area(box)


def _in_one_row(a: Box, b: Box) -> bool:
    wide, high = _overlap(a, b)
    return high > SIDE_BY_SIDE * min(a[3] - a[1], b[3] - b[1]) and wide <= SAME_COLUMN * min(a[2] - a[0], b[2] - b[0])


def _columns(boxes: list[Box], members: list[int]) -> list[list[int]]:
    """From left to right."""
    columns: list[list[int]] = []
    for i in sorted(members, key=lambda i: boxes[i][0]):
        fitting = next((c for c in columns if any(_overlap(boxes[i], boxes[k])[0] > SAME_COLUMN * min(boxes[i][2] - boxes[i][0], boxes[k][2] - boxes[k][0]) for k in c)), None)
        if fitting is None:
            columns.append([i])
        else:
            fitting.append(i)
    return columns


def _set_edges(boxes: list[Box], column: list[int], left: float, right: float) -> None:
    for i in column:
        boxes[i] = left, boxes[i][1], right, boxes[i][3]


def _widen(boxes: list[Box], columns: list[list[int]], width: float) -> None:
    """Every column as wide as the widest, growing to the right first and then to the left, up to its neighbours."""
    edges = [(boxes[c[0]][0], boxes[c[0]][2]) for c in columns]
    wanted = max((right - left for left, right in edges), default=0.0)
    for n, column in enumerate(columns):
        left, right = edges[n]
        right = max(right, min(left + wanted, edges[n + 1][0] if n + 1 < len(edges) else width))
        left = min(left, max(right - wanted, edges[n - 1][1] if n else 0.0))
        edges[n] = left, right
        _set_edges(boxes, column, left, right)


def _covers(a: Box, b: Box) -> bool:
    return min(_overlap(a, b)) > TOUCHING


def _without_new_overlaps(before: list[Box], after: list[Box], otherwise: list[Box]) -> list[Box]:
    """A button that would now lie on one it did not touch `before` gets the box it has in `otherwise`."""
    result = list(after)
    for i in range(len(result)):
        if any(k != i and _covers(result[i], result[k]) and not _covers(before[i], before[k]) for k in range(len(result))):
            result[i] = otherwise[i]
    return result
