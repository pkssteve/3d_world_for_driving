"""Apply the same conservative RGB hue measurements to native and resampled lamps."""

import numpy as np


COLORS = ("Red", "Yellow", "Green")


def hue_pixel_counts(rgb, mask):
    red, green, blue = (rgb[:, :, j].astype(np.int16) for j in range(3))
    colors = {"Red": (red - np.maximum(green, blue) >= 30), "Green": (green - np.maximum(red, blue) >= 24),
              "Yellow": (red >= 125) & (green >= 100) & (blue + 35 < np.minimum(red, green)) & (np.abs(red - green) <= 75)}
    return {name: int(np.sum(mask & predicate)) for name, predicate in colors.items()}


def detectable_colors(counts):
    colors = {}
    for color in COLORS:
        same = counts[color][color]
        competing = [counts[other][color] for other in COLORS if other != color]
        colors[color] = same >= max(competing) + 3
    return colors
