# Wave-2 design: RF and thermal

Wave 1 left two families at ceiling for the top vendor (`docs/method.md`, Known limits). Codex + gpt-6.3-astra
passed RF 12/12 and thermal 12/12 in rep 0. The two have different causes, so they get different fixes.

## RF: the reference is weak

The limits are tier slack around a textbook reference: Pozar coupled-line bandpass and stepped-impedance lowpass
(`hwbench/rf/reference.py`). An agent that iterates with openEMS beats a textbook design. Codex's margins were
0.03-0.17 against the references' 0.03-0.14, and it passed hard 4/4.

Fix: derive limits from a searched optimum, not the synthesis.
1. Start from the textbook layout and run a bounded local search in openEMS: section lengths and widths, coupling
   gaps, a fixed budget of about 40 fixed-length runs. Maximize the worst normalized margin over the spec's masks.
   The search uses the same mesh, fixed timestep count and grader as grading.
2. Set tier slack from the searched design. The searched design is the reference.
3. Calibrate before freezing. Record how much the searched design gains over the textbook one per seed. If hard
   instances gain under about 5%, the mask, not the design, is binding: tighten the mask (narrower transition,
   more rejection) and repeat.
4. Cost: about 40 runs x 15-180 s per seed, so 10-120 min per seed on 12 CPUs. Run seeds in parallel in one box.

Also measure mesh sensitivity (wave 1 did not): grade each reference at 1x and 1.5x mesh density, and require
margins to move less than the tier slack.

## Thermal: the problem is too forgiving

The reference is already optimized: density-based topology optimization (SIMP) on the grader's own plate model
(`hwbench/thermal/reference.py`). Even so, agents land within 2% of it in 1-3 minutes. A better reference will not
help. The design space has to make good designs rarer.

Candidate changes, to test on hard probe cells before freezing:
1. Coupled objectives: a mass budget and a stiffness or first-mode-frequency floor on the same frame. The grader
   adds an Elmer modal solve, so cooling and structure trade against each other.
2. Non-convex layout: keep-outs that split the card, components on both sides, and a clamped edge on one side only,
   so the heat path must route around obstacles.
3. Transient duty: a pulsed-power component, where the peak case temperature over a duty cycle is the binding limit
   (Elmer transient), so thermal mass placement matters, not only conductance.
4. Calibration rule (same as wave 1): run hard probes for the two vendors, and re-tier or redesign if hard lands
   above 70% or below 10% for both.

## Proof and freeze

Unchanged from wave 1:
- a box proof per family in a fresh Sandbox from the image by digest: references reward 1, every negative rejected,
  determinism lines all same=True;
- `tools/board-export.py` freezes a new set and never rewrites an old one.
