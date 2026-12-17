# RF simulation interface (for the Arena Physica replication play)

This is everything a surrogate needs to reproduce hardware-bench's RF grader: geometry in, openEMS S-parameters out.
It deliberately says nothing about which geometries the outside check will draw.

## The solver
- Image: `ghcr.io/tangle-network/hardware-bench-toolchain@sha256:b99fec95fb251ad9218bec8c83d7b80b6bf19d0e9528066b5745dc7a7c594957`
  (openEMS and CSXCAD built from source; ngspice 42, gmsh, Elmer as in the wave-1 image).
- Simulator: `hwbench/rf/sim.py` (the same file agents get as `/app/kit/rfsim.py`).
  `python3 hwbench/rf/sim.py --spec spec.json --design <dir with layout.json> --out <dir> [--threads N]`
  writes `<out>/sparams.json`: `f_hz`, `s11_re`, `s11_im`, `s21_re`, `s21_im` (port 1 excited, 50 ohm), plus `stats`
  (mesh, cells, wall seconds).

## Geometry (input)
- `design/layout.json`: `{"rects": [[x0, y0, x1, y1], ...]}` in mm, every coordinate on `spec.rules.grid_mm`, inside the
  board `[0, L_mm] x [0, W_mm]`, 1..`rules.max_rects` rectangles. Overlaps are merged on the raster.
- Rules checked before simulating (a violation exits 3 with `layout_error.txt`): metal width >= `rules.min_width_mm`
  everywhere, every gap >= `rules.min_gap_mm`, at least one metal cell.
- Model: zero-thickness PEC on a substrate of thickness `substrate.h_mm`, permittivity `substrate.er`, loss tangent
  `substrate.tand` (constant conductivity at `f_tand_hz`), PEC ground. 50 ohm microstrip feeds of the stated widths
  outside the left and right board edges at `ports.p1` / `ports.p2` (y ranges in mm).

## Spec (the per-instance parameters)
`spec.json` fields a surrogate should condition on: `board` (L_mm, W_mm), `substrate` (h_mm, er, tand, f_tand_hz),
`rules` (grid_mm, min_width_mm, min_gap_mm, max_rects), `ports` (p1, p2 y ranges), `sim` (f_min_hz, f_max_hz,
n_freq, and the fixed-run settings max_timesteps, end_criteria = 0, feed_mm, side_mm, air_mm, feed_shift_mm,
meas_before_board_mm). Graded runs use a fixed timestep count, so a re-run is bit-identical.

## Making training data
`hwbench/rf/generate.py` builds specs and reference layouts for the two wave-1 classes (coupled-line bandpass,
stepped-impedance lowpass); `sample(seed, attempt, tier)` gives the spec parameters. A data engine is free to write its
own geometries against any spec, as long as they pass the rules; the outside check scores against openEMS on this
image only.

## How the outside check scores a surrogate
Held-out set: at least 500 planar microstrip geometries drawn after the surrogate freezes, plus one structure class
the play never trained on; their openEMS results are computed on this image and committed by hash before the draw is
revealed. Metrics: band-max |S11| and |S21| error in dB over `[f_min_hz, f_max_hz]`, reported per class (median, p90,
max), and the surrogate's inference time against openEMS on the same CPU. Protocol: docs/arena-outside-check.md.
