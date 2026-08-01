# SVG Splitter — split laser CNC parts

A Python graphical tool to **split an SVG file into several smaller pieces**, so
that parts too large for the machine bed can still be laser-cut and then
reassembled.

Two cut modes:

- **Straight line** — a clean cut along the lines you draw.
- **Crenellated** — a notched cut (like a castle wall): the pieces **interlock**
  with one another, which makes assembly easier and strengthens the joint.

An adjustable **assembly clearance** compensates for the laser kerf to get a fit
that is neither too loose nor too tight.

![Application overview](docs/images/coupe_crenelage.png)

---

## Contents

- [Installation](#installation)
- [Usage](#usage)
- [Interface](#interface)
- [The two cut modes](#the-two-cut-modes)
- [Assembly clearance](#assembly-clearance)
- [Generated files](#generated-files)
- [Supported SVG features](#supported-svg-features)
- [How it works](#how-it-works)

---

## Installation

Requires **Python 3.9+** (Tkinter ships with Python).

```bash
pip install -r requirements.txt
```

Dependencies:

| Package   | Purpose                                             |
|-----------|----------------------------------------------------|
| `shapely` | Robust geometric splitting of polygons (holes included) |
| `numpy`   | `shapely` dependency                               |
| `Pillow`  | *(optional)* only to regenerate the documentation screenshots |

---

## Usage

```bash
python svg_splitter.py my_file.svg
```

The SVG file to split is passed as the **first argument**. A sample file,
`quille.svg` (a 1082 × 236 mm boat keel), is provided at the repo root:

```bash
python svg_splitter.py quille.svg
```

### In a nutshell

1. Place one or more **cut lines** on the drawing.
2. Choose the **cut type** (straight line or crenellated).
3. If needed, adjust the **number of notches** and the **assembly clearance**.
4. Check the **real-time preview** (each piece is colored).
5. Click **SPLIT**: one SVG file is generated per piece.

---

## Interface

![Initial view](docs/images/apercu_initial.png)

- **Graduated ruler** in millimeters on the X and Y axes, to gauge the real
  dimensions of the part.
- **Drawing area** showing the SVG scaled automatically.
- **Control panel** on the right (cut type, notches, clearance, buttons).

### Manipulating the cut lines

| Action                        | Gesture                                 |
|-------------------------------|-----------------------------------------|
| **Place** a line              | click-drag on the drawing               |
| **Move an endpoint**          | drag the red endpoint dot               |
| **Move** a whole line         | drag its middle                         |
| **Delete** a line             | right-click on it                       |
| Remove last / clear all       | dedicated buttons                       |

Lines can be **horizontal, vertical or slanted**. Each line is automatically
extended to cross the whole object, and several lines combine (you can, for
example, build a cutting grid).

---

## The two cut modes

### Straight line

The object is cut cleanly along each line.

![Straight-line cut](docs/images/coupe_ligne_droite.png)

*Above: two vertical lines split the keel into three pieces.*

### Crenellated

The cut edge follows a notched profile: one piece has **notches** (teeth) that
slot into the **crenels** (gaps) of the neighboring piece. The two pieces
interlock perfectly.

![Notch close-up](docs/images/detail_creneaux.png)

*Close-up of the crenellated joint: the green teeth slot into the pink gaps. The
small space between the faces is the assembly clearance.*

A **slider** sets the **number of notches**. Each notch **size is computed
automatically** from that number and the cut length through the material:

```
notch width = cut length / number of notches
```

---

## Assembly clearance

During laser cutting, the beam removes a little material (the *kerf*), and two
pieces cut on the exact same boundary would be either too loose or impossible to
fit together. The **Assembly clearance (mm)** field adds a controlled gap between
the two mating faces.

- Each piece is pulled back by `clearance / 2` along the shared cut edge.
- The **total gap** between the two faces is therefore exactly the entered value.

**Default value: `0.10 mm`** — a good "snug but not forced" compromise for laser-
cut plywood or MDF.

| Clearance | Assembly feel                                    |
|-----------|--------------------------------------------------|
| `0.00`    | Perfect contact (often too tight after cutting)  |
| `0.10`    | Snug fit, recommended *(default)*                |
| `0.20`    | Slight play, easy to assemble/disassemble        |
| `0.30+`   | Loose                                            |

> Adjust it to suit your material, its thickness and your laser's power.

---

## Generated files

When you click **SPLIT**, one SVG file is created **per piece**, in a subfolder
next to the source file:

```
quille.svg
quille_pieces/
├── quille_piece_01.svg
├── quille_piece_02.svg
└── quille_piece_03.svg
```

Each file:

- keeps the **real scale** (units in millimeters);
- is cropped to the piece, with a small margin;
- reuses the cut stroke style (`fill:none; stroke:#000; stroke-width:0.1`).

A **pop-up** confirms that the object has been split and reports the output
folder.

---

## Supported SVG features

- `<path>` elements with the `M`, `L`, `H`, `V`, `Z` commands (handled exactly)
  and `C`, `S`, `Q`, `T` (Bezier curves, sampled into segments).
- Multiple outlines and **holes** (text, drill holes) detected automatically via
  the even/odd nesting rule.
- Dimensions read from `viewBox` and/or the `width` / `height` attributes.

**Not supported:** elliptical arcs (`A`) and transforms (`transform`). Most SVGs
meant for laser cutting use neither; if needed, "flatten" the transforms in your
drawing software before exporting.

---

## How it works

1. **Read** the SVG → a [Shapely](https://shapely.readthedocs.io/) geometry
   (polygons with holes).
2. Each cut line defines a **region** covering one side of the cut.
   - In crenellated mode, the edge of that region follows a notched profile.
   - The clearance is applied by eroding the region (`buffer`) by `clearance / 2`.
3. **Split**: intersection / difference of each piece with the region, applied
   in turn for every line.
4. **Export** one SVG per resulting piece.

Everything lives in a single file: [`svg_splitter.py`](svg_splitter.py).
