# hwb-cap proof, 17 Dec 2026 (lead 2c3ccc95, after the us1 Docker incident)

Cap: 3 hardware boxes live at once, total, on drew-gtr-pro (every hardware launcher runs there). The setting lives in
/home/drew/.local/state/hwb-cap/max-concurrent. It's required: a missing setting refuses with exit 78 before any
create. The ceiling of 3 is fixed in tools/hwb-cap.sh, so the setting can only lower it. Installed at
/home/drew/.local/bin/hwb-cap, sha256 b18bbcf471af8fe6c34ff460c78acd6ea0012e13f96719d58136bb9799d9db4a.

1. Cap setting removed: refusal.log. The launch refused (exit 78) and its command never ran.
2. Four real Sandbox jobs launched together at cap 3 (Firecracker, 1 CPU, default environment): job-1..4.log and
   live-samples.txt. Jobs 1-3 held slots 0-2. Job 4 waited and started after a slot freed. Peak boxes live at once,
   by the boxes' own clocks: 3. Peak slots held, by 1 s samples: 3.
3. Launchers that create hardware boxes, each refusing before any create without the cap:
   - hardware-bench lane tools/v2-search-shards.sh: every box runs inside `hwb-cap run`; refuses when hwb-cap is missing.
   - hardware-bench lane v2-tools/hwb-handoff.sh: refuses when hwb-cap is missing, and when the commit's
     tools/hwb-runs.sh creates a box outside `hwb-cap run`. Shown on 1558e4f: "creates a box outside hwb-cap;
     refusing before any create", exit 78.
   - applied-boards runs/hw-row-solo2.sh (the board loops): each grid call, one task's cells with their agent and
     checker boxes, holds one slot; a refusal stops the loop.
Next, once the image runs on Firecracker: launchers pass --runtime firecracker and refuse Docker without an explicit
override. Not yet possible: FIRECRACKER_IMAGE_BUILD_FAILED on the toolchain digest, though it fits the size caps.
