"""One look for every analysis figure (static PNGs on a white background).

Series colours are the first slots of a categorical palette that was checked for
colour-blind separation and contrast on white; text never uses a series colour.
Shade is always blue and sun always orange, as on the website.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib as mpl
from matplotlib.colors import LinearSegmentedColormap

from .citydata import REPO

FIGURES = REPO / "analysis" / "figures"

INK = "#191919"        # titles, values
INK_2 = "#666666"      # axis labels, ticks, legends, notes
GRID = "#e7e7e7"
AXIS = "#c2c2c2"

SHADE = "#257de0"      # slot 1, blue
SUN = "#f47230"        # slot 2, orange
SLOT_3 = "#00b894"     # aqua
SLOT_4 = "#f2a600"     # yellow
SERIES = [SHADE, SUN, SLOT_3, SLOT_4]
MID_GRAY = "#a3a3a3"   # neutral midpoint of the shade-sun ramp (visible as a thin line on white)

BUILDING = "#cfcfcf"   # context fills on maps
TREE = "#9cc79a"
SHADOW = "#dce9f8"

# Sun share of a sidewalk, 0 = all shade, 1 = all sun: two poles and a neutral midpoint.
SUN_SHARE_CMAP = LinearSegmentedColormap.from_list("sun_share", [SHADE, MID_GRAY, SUN])


def use() -> None:
    """Apply the figure style to matplotlib."""
    mpl.rcParams.update({
        "figure.dpi": 110, "savefig.dpi": 200, "savefig.bbox": "tight", "savefig.facecolor": "white",
        "font.family": "DejaVu Sans", "font.size": 10,
        "text.color": INK, "axes.labelcolor": INK_2, "axes.edgecolor": AXIS, "axes.linewidth": .8,
        "xtick.color": INK_2, "ytick.color": INK_2, "xtick.labelcolor": INK_2, "ytick.labelcolor": INK_2,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": .8, "axes.axisbelow": True,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.titlesize": 11, "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.titlecolor": INK,
        "legend.frameon": False, "legend.fontsize": 9, "legend.labelcolor": INK_2,
        "lines.linewidth": 2, "lines.solid_capstyle": "round",
    })


def save(fig, name: str) -> Path:
    """Save a figure as analysis/figures/<name>.png and return the path."""
    FIGURES.mkdir(parents=True, exist_ok=True)
    path = FIGURES / f"{name}.png"
    fig.savefig(path)
    return path


def note(ax, text: str, y: float = -0.16) -> None:
    """A source or method note under the plot area, in the secondary ink."""
    ax.text(0, y, text, transform=ax.transAxes, fontsize=8, color=INK_2, va="top", ha="left", wrap=True)
