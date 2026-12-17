# Pinned toolchain recipe (wave 1)

Verbatim `Dockerfile`, `install.sh` and `smoke.sh` from commit `4c25361e` (PR #3), which built
`ghcr.io/tangle-network/hardware-bench-toolchain@sha256:7efc5d72f635ddb1d7c994de27aab4caa8f9ca196a87ca8c28111d5a0626eeb3`,
the image `board/wave1b-20261216T114115Z` was frozen on. Nothing here changes. `tools/sandbox-image.sh` builds it
where the private image cannot be pulled (a boxed lane's Tangle Sandbox run) and proves the result by its package
manifest digest. `images/toolchain/` at `main` has moved on (openEMS layers); this copy stays as the image's recipe.
