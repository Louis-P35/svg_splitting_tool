#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
svg_splitter.py
===============

Graphical tool to split an SVG file (a laser-cutter CNC part) into several
smaller pieces, so that parts too large for the machine bed can still be
machined and then reassembled.

Usage:
    python svg_splitter.py my_file.svg

How it works:
    - The SVG is displayed with a graduated ruler (in mm) on the X and Y axes.
    - You place cut lines (horizontal, vertical or slanted) by click-dragging
      on the drawing. Their endpoints can then be moved.
    - A combo box selects the cut type:
        * "Straight line" : clean cut along each line.
        * "Crenellated"   : notched cut (like a castle wall); the pieces
                            interlock with one another.
    - A slider sets the number of notches (each notch size is computed
      automatically from their number and the cut length).
    - A preview of the split is shown in real time.
    - The large "SPLIT" button generates one SVG file per piece, then a
      pop-up confirms that the object has been split.

Dependencies: shapely, numpy (Tkinter ships with Python).
"""

import os
import re
import sys
import math
import xml.etree.ElementTree as ET

import tkinter as tk
from tkinter import ttk, messagebox

from shapely.geometry import Polygon, LineString
from shapely.ops import unary_union


# ---------------------------------------------------------------------------
#  SVG file parsing
# ---------------------------------------------------------------------------

# A pattern to extract the commands of a <path> "d" attribute.
_PATH_TOKEN_RE = re.compile(r"([MmLlHhVvCcSsQqTtZz])|(-?\d*\.?\d+(?:[eE][-+]?\d+)?)")


def _tokenize_path(d):
    """Split a 'd' string into a list of (command, [numbers...])."""
    tokens = []
    cmd = None
    nums = []
    for m in _PATH_TOKEN_RE.finditer(d):
        letter, number = m.group(1), m.group(2)
        if letter is not None:
            if cmd is not None:
                tokens.append((cmd, nums))
            cmd = letter
            nums = []
        else:
            nums.append(float(number))
    if cmd is not None:
        tokens.append((cmd, nums))
    return tokens


def _flatten_cubic(p0, p1, p2, p3, steps=16):
    """Sample a cubic Bezier curve into straight segments."""
    pts = []
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1 - t
        x = (mt**3 * p0[0] + 3 * mt**2 * t * p1[0]
             + 3 * mt * t**2 * p2[0] + t**3 * p3[0])
        y = (mt**3 * p0[1] + 3 * mt**2 * t * p1[1]
             + 3 * mt * t**2 * p2[1] + t**3 * p3[1])
        pts.append((x, y))
    return pts


def _flatten_quadratic(p0, p1, p2, steps=16):
    """Sample a quadratic Bezier curve into straight segments."""
    pts = []
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1 - t
        x = mt**2 * p0[0] + 2 * mt * t * p1[0] + t**2 * p2[0]
        y = mt**2 * p0[1] + 2 * mt * t * p1[1] + t**2 * p2[1]
        pts.append((x, y))
    return pts


def parse_path_d(d):
    """
    Convert a <path> 'd' attribute into a list of rings (subpaths).
    Each ring is a list of (x, y) points. The M/L/H/V/Z commands are handled
    exactly; the C/S/Q/T curves are sampled. Arcs (A) are not supported.
    """
    rings = []
    current = []
    cx = cy = 0.0          # current position
    sx = sy = 0.0          # start of the current subpath
    prev_ctrl = None       # last control point (for S/T)
    prev_cmd = None

    def close_ring():
        nonlocal current
        if len(current) >= 2:
            rings.append(current)
        current = []

    for cmd, nums in _tokenize_path(d):
        rel = cmd.islower()
        c = cmd.upper()

        if c == "M":
            # A moveto implicitly closes the previous subpath.
            close_ring()
            # First pair = moveto, the following ones = implicit linetos.
            for i in range(0, len(nums) - 1, 2):
                x, y = nums[i], nums[i + 1]
                if rel:
                    x, y = cx + x, cy + y
                if i == 0:
                    sx, sy = x, y
                    current = [(x, y)]
                else:
                    current.append((x, y))
                cx, cy = x, y
        elif c == "L":
            for i in range(0, len(nums) - 1, 2):
                x, y = nums[i], nums[i + 1]
                if rel:
                    x, y = cx + x, cy + y
                current.append((x, y))
                cx, cy = x, y
        elif c == "H":
            for x in nums:
                if rel:
                    x = cx + x
                current.append((x, cy))
                cx = x
        elif c == "V":
            for y in nums:
                if rel:
                    y = cy + y
                current.append((cx, y))
                cy = y
        elif c == "C":
            for i in range(0, len(nums) - 5, 6):
                p1 = (nums[i], nums[i + 1])
                p2 = (nums[i + 2], nums[i + 3])
                p3 = (nums[i + 4], nums[i + 5])
                if rel:
                    p1 = (cx + p1[0], cy + p1[1])
                    p2 = (cx + p2[0], cy + p2[1])
                    p3 = (cx + p3[0], cy + p3[1])
                current.extend(_flatten_cubic((cx, cy), p1, p2, p3))
                prev_ctrl = p2
                cx, cy = p3
        elif c == "S":
            for i in range(0, len(nums) - 3, 4):
                if prev_cmd in ("C", "S") and prev_ctrl is not None:
                    p1 = (2 * cx - prev_ctrl[0], 2 * cy - prev_ctrl[1])
                else:
                    p1 = (cx, cy)
                p2 = (nums[i], nums[i + 1])
                p3 = (nums[i + 2], nums[i + 3])
                if rel:
                    p2 = (cx + p2[0], cy + p2[1])
                    p3 = (cx + p3[0], cy + p3[1])
                current.extend(_flatten_cubic((cx, cy), p1, p2, p3))
                prev_ctrl = p2
                cx, cy = p3
        elif c == "Q":
            for i in range(0, len(nums) - 3, 4):
                p1 = (nums[i], nums[i + 1])
                p2 = (nums[i + 2], nums[i + 3])
                if rel:
                    p1 = (cx + p1[0], cy + p1[1])
                    p2 = (cx + p2[0], cy + p2[1])
                current.extend(_flatten_quadratic((cx, cy), p1, p2))
                prev_ctrl = p1
                cx, cy = p2
        elif c == "T":
            for i in range(0, len(nums) - 1, 2):
                if prev_cmd in ("Q", "T") and prev_ctrl is not None:
                    p1 = (2 * cx - prev_ctrl[0], 2 * cy - prev_ctrl[1])
                else:
                    p1 = (cx, cy)
                p2 = (nums[i], nums[i + 1])
                if rel:
                    p2 = (cx + p2[0], cy + p2[1])
                current.extend(_flatten_quadratic((cx, cy), p1, p2))
                prev_ctrl = p1
                cx, cy = p2
        elif c == "Z":
            close_ring()
            cx, cy = sx, sy

        prev_cmd = c

    close_ring()
    return rings


def load_svg(path):
    """
    Load an SVG and return (geometry, width_mm, height_mm).
    'geometry' is a shapely geometry (Polygon or MultiPolygon), holes included,
    expressed in the viewBox coordinate system.
    """
    tree = ET.parse(path)
    root = tree.getroot()

    def strip_units(value):
        m = re.match(r"\s*(-?\d*\.?\d+)", value or "")
        return float(m.group(1)) if m else None

    view_box = root.get("viewBox")
    if view_box:
        vb = [float(v) for v in re.split(r"[\s,]+", view_box.strip())]
        vb_w, vb_h = vb[2], vb[3]
    else:
        vb_w = vb_h = None

    width = strip_units(root.get("width"))
    height = strip_units(root.get("height"))
    if vb_w is None:
        vb_w, vb_h = width, height
    if width is None:
        width, height = vb_w, vb_h

    # Collect every <path> regardless of the namespace.
    rings = []
    for elem in root.iter():
        if elem.tag.endswith("path"):
            d = elem.get("d")
            if d:
                rings.extend(parse_path_d(d))

    if not rings:
        raise ValueError("No usable <path> found in the SVG.")

    geometry = rings_to_geometry(rings)
    return geometry, vb_w, vb_h


def explode(geom):
    """Return the list of Polygons contained in a shapely geometry."""
    if geom is None or geom.is_empty:
        return []
    gt = geom.geom_type
    if gt == "Polygon":
        return [geom]
    if gt in ("MultiPolygon", "GeometryCollection"):
        out = []
        for g in geom.geoms:
            out.extend(explode(g))
        return out
    return []


def rings_to_geometry(rings):
    """
    Turn a list of rings into a valid shapely geometry, detecting holes by
    nesting (even/odd rule): a ring contained in an even number of other rings
    is a solid outline, an odd number makes it a hole.
    """
    raw = []
    for r in rings:
        if len(r) >= 3:
            p = Polygon(r)
            if not p.is_valid:
                p = p.buffer(0)
            if not p.is_empty:
                raw.append(Polygon(r))  # keep the raw ring for nesting

    if not raw:
        return None
    if len(raw) == 1:
        g = raw[0]
        return g if g.is_valid else g.buffer(0)

    clean = [p if p.is_valid else p.buffer(0) for p in raw]
    reps = [p.representative_point() for p in clean]

    depth = [0] * len(raw)
    for i in range(len(raw)):
        for j in range(len(raw)):
            if i != j and clean[j].contains(reps[i]):
                depth[i] += 1

    shells = [i for i in range(len(raw)) if depth[i] % 2 == 0]
    holes = [i for i in range(len(raw)) if depth[i] % 2 == 1]

    result = []
    for s in shells:
        s_holes = []
        for h in holes:
            if clean[s].contains(reps[h]):
                # attach the hole to the smallest enclosing shell
                parent = min(
                    (k for k in shells if clean[k].contains(reps[h])),
                    key=lambda k: clean[k].area,
                    default=s,
                )
                if parent == s:
                    s_holes.append(list(raw[h].exterior.coords))
        poly = Polygon(list(raw[s].exterior.coords), s_holes)
        if not poly.is_valid:
            poly = poly.buffer(0)
        result.extend(explode(poly))

    if not result:
        return unary_union([c for c in clean])
    return unary_union(result)


# ---------------------------------------------------------------------------
#  Cut geometry (straight and crenellated)
# ---------------------------------------------------------------------------

def build_cut_region(geometry, p_a, p_b, mode, n_notches):
    """
    Build the region (shapely Polygon) covering one side of the cut line.
    Intersecting this region with a given piece yields the part on one side of
    the cut; the difference yields the other side.

    - p_a, p_b   : two points defining the cut direction (SVG coords).
    - mode       : "Straight line" or "Crenellated".
    - n_notches  : number of notches (used only in crenellated mode).
    """
    ax, ay = p_a
    bx, by = p_b
    dx, dy = bx - ax, by - ay
    length = math.hypot(dx, dy)
    if length < 1e-9:
        return None

    ux, uy = dx / length, dy / length      # unit direction vector
    nx, ny = -uy, ux                        # unit normal (rotated +90)

    minx, miny, maxx, maxy = geometry.bounds
    diag = math.hypot(maxx - minx, maxy - miny)
    big = diag * 10.0 + 1000.0
    base = (ax, ay)

    def point_at(t, off):
        """Point on the line at abscissa t (along u) offset by off (along n)."""
        return (base[0] + ux * t + nx * off,
                base[1] + uy * t + ny * off)

    # Extent of the infinite line clipped to the bounding box (as abscissa t).
    corners = [(minx, miny), (maxx, miny), (maxx, maxy), (minx, maxy)]
    ts = [((cxp - base[0]) * ux + (cyp - base[1]) * uy) for cxp, cyp in corners]
    t_min, t_max = min(ts) - diag * 0.05, max(ts) + diag * 0.05

    if mode == "Crenellated" and n_notches >= 1:
        # Spread the notches over the portion of line crossing the piece.
        line = LineString([point_at(t_min, 0), point_at(t_max, 0)])
        inter = geometry.intersection(line)
        cut_ts = []
        for seg in explode_lines(inter):
            for (px, py) in seg.coords:
                cut_ts.append((px - base[0]) * ux + (py - base[1]) * uy)
        if len(cut_ts) >= 2:
            tc_min, tc_max = min(cut_ts), max(cut_ts)
        else:
            tc_min, tc_max = t_min, t_max

        cell = (tc_max - tc_min) / n_notches
        # Notch depth: equal to their width, capped to stay sensible.
        depth = min(cell, 0.15 * min(maxx - minx, maxy - miny))

        poly_pts = [point_at(t_min, 0)]
        # Straight portion up to the start of the notched zone.
        poly_pts.append(point_at(tc_min, 0))
        for k in range(n_notches):
            off = depth if (k % 2 == 0) else 0.0
            t0 = tc_min + k * cell
            t1 = tc_min + (k + 1) * cell
            poly_pts.append(point_at(t0, off))
            poly_pts.append(point_at(t1, off))
        # Straight portion up to the edge.
        poly_pts.append(point_at(tc_max, 0))
        poly_pts.append(point_at(t_max, 0))
    else:
        poly_pts = [point_at(t_min, 0), point_at(t_max, 0)]

    # Close the region: go far out on the negative-normal side.
    poly_pts.append(point_at(t_max, -big))
    poly_pts.append(point_at(t_min, -big))

    region = Polygon(poly_pts)
    if not region.is_valid:
        region = region.buffer(0)
    return region


def explode_lines(geom):
    """Return the list of LineStrings contained in a geometry."""
    if geom is None or geom.is_empty:
        return []
    gt = geom.geom_type
    if gt == "LineString":
        return [geom]
    if gt in ("MultiLineString", "GeometryCollection"):
        out = []
        for g in geom.geoms:
            out.extend(explode_lines(g))
        return out
    return []


def split_geometry(geometry, lines, mode, n_notches, clearance=0.0):
    """
    Apply every cut line in turn and return the list of resulting pieces
    (shapely Polygons).

    'clearance' is the total assembly clearance (in mm): each piece is pulled
    back by clearance/2 along the shared cut edge, so that the two mating faces
    leave a total gap of 'clearance' (a fit neither too loose nor too tight
    when assembling).
    """
    pieces = explode(geometry)
    half = max(clearance, 0.0) / 2.0
    for (p_a, p_b) in lines:
        region = build_cut_region(geometry, p_a, p_b, mode, n_notches)
        if region is None or region.is_empty:
            continue
        if half > 0:
            # join_style=2 (mitre) to keep the square corners of the notches.
            region_a = region.buffer(-half, join_style=2)
            region_b = region.buffer(half, join_style=2)
        else:
            region_a = region_b = region
        new_pieces = []
        for pc in pieces:
            side_a = pc.intersection(region_a)
            side_b = pc.difference(region_b)
            for g in explode(side_a) + explode(side_b):
                if g.area > 1e-6:
                    new_pieces.append(g)
        if new_pieces:
            pieces = new_pieces
    return pieces


# ---------------------------------------------------------------------------
#  SVG export
# ---------------------------------------------------------------------------

def polygon_to_svg_path(poly, ox, oy):
    """Convert a shapely Polygon into a 'd' attribute (translated by -ox,-oy)."""
    parts = []
    rings = [poly.exterior] + list(poly.interiors)
    for ring in rings:
        coords = list(ring.coords)
        if not coords:
            continue
        d = "M " + " L ".join(
            f"{x - ox:.4f} {y - oy:.4f}" for (x, y) in coords
        ) + " Z"
        parts.append(d)
    return " ".join(parts)


def export_pieces(pieces, source_path, margin=2.0):
    """
    Write one SVG file per piece into a '<base>_pieces' folder and return
    (folder, file_list).
    """
    base = os.path.splitext(os.path.basename(source_path))[0]
    out_dir = os.path.join(os.path.dirname(os.path.abspath(source_path)),
                           base + "_pieces")
    os.makedirs(out_dir, exist_ok=True)

    files = []
    for i, poly in enumerate(pieces, start=1):
        minx, miny, maxx, maxy = poly.bounds
        w = (maxx - minx) + 2 * margin
        h = (maxy - miny) + 2 * margin
        ox, oy = minx - margin, miny - margin
        d = polygon_to_svg_path(poly, ox, oy)
        svg = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'width="{w:.4f}mm" height="{h:.4f}mm" '
            f'viewBox="0 0 {w:.4f} {h:.4f}">\n'
            '<g fill="none" stroke="#000000" stroke-width="0.1">\n'
            f'<path d="{d}" fill-rule="evenodd"/>\n'
            '</g>\n</svg>\n'
        )
        fname = os.path.join(out_dir, f"{base}_piece_{i:02d}.svg")
        with open(fname, "w", encoding="utf-8") as f:
            f.write(svg)
        files.append(fname)
    return out_dir, files


# ---------------------------------------------------------------------------
#  Graphical user interface
# ---------------------------------------------------------------------------

PIECE_COLORS = [
    "#f7a6a6", "#a6e3b0", "#a6c8f7", "#f7dca6", "#d3a6f7",
    "#a6f0f0", "#f7a6e3", "#c8f0a6", "#f7bfa6", "#a6b0f0",
    "#c9a67a", "#e0a6a6", "#c9c98a", "#a6a6d3", "#e3c8f7",
]


class SvgSplitterApp:
    ENDPOINT_GRAB = 10   # endpoint grab radius (pixels)

    def __init__(self, root, svg_path):
        self.root = root
        self.svg_path = svg_path
        self.geometry, self.svg_w, self.svg_h = load_svg(svg_path)

        self.lines = []          # list of [ (ax,ay), (bx,by) ] in SVG coords
        self.pieces = []         # last computed pieces (shapely Polygon)

        # mouse interaction state
        self.drag = None         # dict describing the ongoing action

        # SVG <-> canvas coordinate transform
        self.scale = 1.0
        self.margin_left = 55
        self.margin_top = 30
        self.margin_right = 15
        self.margin_bottom = 15

        self._build_ui()
        self.root.title(f"SVG Splitter - {os.path.basename(svg_path)}")
        self.root.after(50, self._on_resize)

    # ---- UI construction ------------------------------------------------

    def _build_ui(self):
        self.root.geometry("1200x680")

        # Control panel on the right.
        panel = ttk.Frame(self.root, padding=10)
        panel.pack(side="right", fill="y")

        ttk.Label(panel, text="Cut type:").pack(anchor="w")
        self.mode_var = tk.StringVar(value="Straight line")
        self.mode_combo = ttk.Combobox(
            panel, textvariable=self.mode_var, state="readonly",
            values=["Straight line", "Crenellated"], width=20,
        )
        self.mode_combo.pack(anchor="w", pady=(0, 12))
        self.mode_combo.bind("<<ComboboxSelected>>", lambda e: self._on_mode_change())

        self.notches_label = ttk.Label(panel, text="Number of notches: 8")
        self.notches_label.pack(anchor="w")
        self.notches_var = tk.IntVar(value=8)
        self.notches_slider = ttk.Scale(
            panel, from_=1, to=40, orient="horizontal",
            variable=self.notches_var, command=lambda e: self._on_notches_change(),
        )
        self.notches_slider.pack(fill="x", pady=(0, 12))

        ttk.Label(panel, text="Assembly clearance (mm):").pack(anchor="w")
        self.clearance_var = tk.DoubleVar(value=0.10)
        self.clearance_spin = ttk.Spinbox(
            panel, from_=0.0, to=1.0, increment=0.05, width=8,
            textvariable=self.clearance_var, format="%.2f",
            command=self.redraw,
        )
        self.clearance_spin.pack(anchor="w", pady=(0, 2))
        self.clearance_spin.bind("<Return>", lambda e: self.redraw())
        self.clearance_spin.bind("<FocusOut>", lambda e: self.redraw())
        ttk.Label(panel,
                  text="Total gap between mating faces.\n"
                       "Compensates for the laser kerf.",
                  justify="left", foreground="#777").pack(anchor="w",
                                                          pady=(0, 12))

        ttk.Separator(panel, orient="horizontal").pack(fill="x", pady=6)

        help_txt = (
            "Place a line:\n"
            "  click-drag on the drawing.\n\n"
            "Move an endpoint:\n"
            "  drag the endpoint dot.\n\n"
            "Move a whole line:\n"
            "  drag its middle.\n\n"
            "Delete a line:\n"
            "  right-click on it."
        )
        ttk.Label(panel, text=help_txt, justify="left",
                  foreground="#555").pack(anchor="w", pady=(0, 10))

        ttk.Button(panel, text="Remove last line",
                   command=self._remove_last).pack(fill="x", pady=2)
        ttk.Button(panel, text="Clear all",
                   command=self._clear_lines).pack(fill="x", pady=2)

        ttk.Separator(panel, orient="horizontal").pack(fill="x", pady=6)

        self.info_var = tk.StringVar(value="")
        ttk.Label(panel, textvariable=self.info_var,
                  foreground="#333").pack(anchor="w", pady=(0, 10))

        # Large SPLIT button.
        style = ttk.Style()
        style.configure("Big.TButton", font=("Segoe UI", 14, "bold"),
                        padding=12)
        ttk.Button(panel, text="SPLIT", style="Big.TButton",
                   command=self._do_cut).pack(fill="x", pady=8)

        dims = f"Dimensions: {self.svg_w:.1f} x {self.svg_h:.1f} mm"
        ttk.Label(panel, text=dims, foreground="#777").pack(anchor="w",
                                                            side="bottom")

        # Canvas on the left.
        self.canvas = tk.Canvas(self.root, bg="white", highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self._on_resize())
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", self._on_right_click)

        self._on_mode_change()

    # ---- coordinate transforms ------------------------------------------

    def _compute_scale(self):
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        avail_w = max(cw - self.margin_left - self.margin_right, 10)
        avail_h = max(ch - self.margin_top - self.margin_bottom, 10)
        self.scale = min(avail_w / self.svg_w, avail_h / self.svg_h)

    def to_canvas(self, x, y):
        return (self.margin_left + x * self.scale,
                self.margin_top + y * self.scale)

    def to_svg(self, cx, cy):
        return ((cx - self.margin_left) / self.scale,
                (cy - self.margin_top) / self.scale)

    # ---- control callbacks ----------------------------------------------

    def _on_mode_change(self):
        crenellated = self.mode_var.get() == "Crenellated"
        state = "normal" if crenellated else "disabled"
        self.notches_slider.configure(state=state)
        self.redraw()

    def _on_notches_change(self):
        self.notches_label.configure(
            text=f"Number of notches: {self.notches_var.get()}")
        if self.mode_var.get() == "Crenellated":
            self.redraw()

    def _get_clearance(self):
        """Read the assembly clearance (mm), tolerating invalid input."""
        try:
            return max(0.0, float(self.clearance_var.get()))
        except (tk.TclError, ValueError):
            return 0.0

    def _remove_last(self):
        if self.lines:
            self.lines.pop()
            self.redraw()

    def _clear_lines(self):
        self.lines = []
        self.redraw()

    def _on_resize(self):
        self._compute_scale()
        self.redraw()

    # ---- mouse interaction ----------------------------------------------

    def _find_endpoint(self, cx, cy):
        """Return (line_index, point_index) if an endpoint dot is nearby."""
        for li, (a, b) in enumerate(self.lines):
            for pi, pt in enumerate((a, b)):
                px, py = self.to_canvas(*pt)
                if math.hypot(px - cx, py - cy) <= self.ENDPOINT_GRAB:
                    return li, pi
        return None

    def _find_line_body(self, cx, cy):
        """Return the index of a line if the click is near its stroke."""
        for li, (a, b) in enumerate(self.lines):
            ax, ay = self.to_canvas(*a)
            bx, by = self.to_canvas(*b)
            if self._dist_point_seg(cx, cy, ax, ay, bx, by) <= 6:
                return li
        return None

    @staticmethod
    def _dist_point_seg(px, py, ax, ay, bx, by):
        dx, dy = bx - ax, by - ay
        if dx == 0 and dy == 0:
            return math.hypot(px - ax, py - ay)
        t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
        t = max(0.0, min(1.0, t))
        cx, cy = ax + t * dx, ay + t * dy
        return math.hypot(px - cx, py - cy)

    def _on_press(self, event):
        cx, cy = event.x, event.y
        ep = self._find_endpoint(cx, cy)
        if ep is not None:
            self.drag = {"kind": "endpoint", "line": ep[0], "point": ep[1]}
            return
        lb = self._find_line_body(cx, cy)
        if lb is not None:
            sx, sy = self.to_svg(cx, cy)
            self.drag = {"kind": "line", "line": lb, "last": (sx, sy)}
            return
        # New line.
        sx, sy = self.to_svg(cx, cy)
        self.lines.append([(sx, sy), (sx, sy)])
        self.drag = {"kind": "new", "line": len(self.lines) - 1}

    def _on_motion(self, event):
        if not self.drag:
            return
        sx, sy = self.to_svg(event.x, event.y)
        kind = self.drag["kind"]
        li = self.drag["line"]
        if kind in ("new", "endpoint"):
            pi = self.drag.get("point", 1)
            self.lines[li][pi] = (sx, sy)
        elif kind == "line":
            lx, ly = self.drag["last"]
            ddx, ddy = sx - lx, sy - ly
            (ax, ay), (bx, by) = self.lines[li]
            self.lines[li] = [(ax + ddx, ay + ddy), (bx + ddx, by + ddy)]
            self.drag["last"] = (sx, sy)
        self.redraw()

    def _on_release(self, event):
        if self.drag and self.drag["kind"] == "new":
            li = self.drag["line"]
            (ax, ay), (bx, by) = self.lines[li]
            if math.hypot(bx - ax, by - ay) * self.scale < 5:
                # Too short: cancel the line.
                self.lines.pop(li)
        self.drag = None
        self.redraw()

    def _on_right_click(self, event):
        lb = self._find_line_body(event.x, event.y)
        if lb is not None:
            self.lines.pop(lb)
            self.redraw()

    # ---- rendering ------------------------------------------------------

    def _nice_step(self, target_px=70):
        """Pick a 'round' ruler step (mm) close to target_px."""
        raw = target_px / self.scale
        mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
        for m in (1, 2, 2.5, 5, 10):
            if mag * m >= raw:
                return mag * m
        return mag * 10

    def _draw_rulers(self):
        c = self.canvas
        cw, ch = c.winfo_width(), c.winfo_height()
        # ruler backgrounds
        c.create_rectangle(0, 0, cw, self.margin_top, fill="#f0f0f0",
                           outline="", width=0)
        c.create_rectangle(0, 0, self.margin_left, ch, fill="#f0f0f0",
                           outline="", width=0)

        step = self._nice_step()
        # X axis
        x = 0.0
        while x <= self.svg_w + 1e-6:
            px, _ = self.to_canvas(x, 0)
            c.create_line(px, self.margin_top - 6, px, self.margin_top,
                         fill="#888")
            c.create_line(px, self.margin_top, px, ch, fill="#eee")
            label = f"{x:g}"
            c.create_text(px, self.margin_top - 14, text=label,
                         font=("Segoe UI", 7), fill="#555")
            x += step
        # Y axis
        y = 0.0
        while y <= self.svg_h + 1e-6:
            _, py = self.to_canvas(0, y)
            c.create_line(self.margin_left - 6, py, self.margin_left, py,
                         fill="#888")
            c.create_line(self.margin_left, py, cw, py, fill="#eee")
            c.create_text(self.margin_left - 8, py, text=f"{y:g}", anchor="e",
                         font=("Segoe UI", 7), fill="#555")
            y += step
        # unit
        c.create_text(self.margin_left - 8, self.margin_top - 14, text="mm",
                     anchor="e", font=("Segoe UI", 7, "bold"), fill="#333")

    def _draw_polygon(self, poly, fill, outline):
        """Draw a shapely Polygon (holes included) on the canvas."""
        ext = [coord for pt in poly.exterior.coords
               for coord in self.to_canvas(*pt)]
        if len(ext) >= 6:
            self.canvas.create_polygon(*ext, fill=fill, outline="")
        # holes: fill them with the background to "punch" them out
        for interior in poly.interiors:
            hole = [coord for pt in interior.coords
                    for coord in self.to_canvas(*pt)]
            if len(hole) >= 6:
                self.canvas.create_polygon(*hole, fill="white", outline="")
        # outlines
        for ring in [poly.exterior] + list(poly.interiors):
            pts = [coord for pt in ring.coords
                   for coord in self.to_canvas(*pt)]
            if len(pts) >= 4:
                self.canvas.create_line(*pts, fill=outline, width=1)

    def redraw(self):
        c = self.canvas
        c.delete("all")
        if self.scale <= 0:
            return

        self._draw_rulers()

        # Compute the pieces for the real-time preview.
        mode = self.mode_var.get()
        n_notches = max(1, int(self.notches_var.get()))
        clearance = self._get_clearance()
        if self.lines:
            try:
                self.pieces = split_geometry(self.geometry, self.lines,
                                             mode, n_notches, clearance)
            except Exception:
                self.pieces = explode(self.geometry)
        else:
            self.pieces = explode(self.geometry)

        # Draw the pieces (colored when there are several).
        if len(self.pieces) <= 1:
            for poly in self.pieces:
                self._draw_polygon(poly, fill="#e6e6e6", outline="#000")
        else:
            for i, poly in enumerate(self.pieces):
                col = PIECE_COLORS[i % len(PIECE_COLORS)]
                self._draw_polygon(poly, fill=col, outline="#000")

        # Draw the cut lines and their endpoints.
        for (a, b) in self.lines:
            ax, ay = self.to_canvas(*a)
            bx, by = self.to_canvas(*b)
            self.canvas.create_line(ax, ay, bx, by, fill="#d00", width=2,
                                    dash=(6, 3))
            for (px, py) in ((ax, ay), (bx, by)):
                r = 5
                self.canvas.create_oval(px - r, py - r, px + r, py + r,
                                        fill="#d00", outline="white", width=2)

        self.info_var.set(
            f"Cut lines: {len(self.lines)}\n"
            f"Resulting pieces: {len(self.pieces)}"
        )

    # ---- final split ----------------------------------------------------

    def _do_cut(self):
        if not self.lines:
            messagebox.showwarning(
                "No line", "Place at least one cut line before splitting.")
            return
        mode = self.mode_var.get()
        n_notches = max(1, int(self.notches_var.get()))
        clearance = self._get_clearance()
        pieces = split_geometry(self.geometry, self.lines, mode, n_notches,
                                clearance)
        if len(pieces) <= 1:
            messagebox.showwarning(
                "Nothing to split",
                "The lines do not split the object into several pieces.")
            return
        out_dir, files = export_pieces(pieces, self.svg_path)
        messagebox.showinfo(
            "Splitting complete",
            f"The object was successfully split into {len(pieces)} pieces!\n\n"
            f"Files generated in:\n{out_dir}",
        )


def main():
    if len(sys.argv) < 2:
        print("Usage: python svg_splitter.py <file.svg>")
        sys.exit(1)
    svg_path = sys.argv[1]
    if not os.path.isfile(svg_path):
        print(f"File not found: {svg_path}")
        sys.exit(1)

    root = tk.Tk()
    try:
        SvgSplitterApp(root, svg_path)
    except Exception as exc:
        messagebox.showerror("Error", f"Could not load the SVG:\n{exc}")
        raise
    root.mainloop()


if __name__ == "__main__":
    main()
