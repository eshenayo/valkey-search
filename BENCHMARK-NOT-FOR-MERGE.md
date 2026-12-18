# Benchmark branch: not for merge

## This branch: `bench/lvq-full-stack-not-for-merge`

`intel-svs-vamana-submodule-leanvec-lvq` with the whole SVS_VAMANA background-repair stack merged in, so LVQ / LeanVec benchmarks can run on it before the stack reaches that branch through the normal sync. Don't open a PR from it or merge it; it will be deleted once the stack lands.

**Contents:** one merge of the stack's top branch into the LVQ / LeanVec branch.

| Part | Branch | Head | What |
|---|---|---|---|
| Base | `intel-svs-vamana-submodule-leanvec-lvq` | `c53b3b2e` | LVQ / LeanVec, synced with `intel-svs-vamana-submodule` on 2026-12-18 (#95); prebuilt package `svs-c-api-no-omp-2026-12-17-313` |
| #83 | `svs-487-470` | `f9f55403` | keep deleted slots across save and load |
| #87 | `svs-reset-emptied-index` | `f6ef1c4c` | free the SVS index when deletes empty it |
| #88 | `svs-background-repairs` | `46111539` | repair the graph after each delete in the background |
| #94 | `svs-meter-deletes` | `3a521960` | pass deletes to SVS a batch at a time |

**Configuration:** the best benchmark configuration is the code's default; no environment knobs are needed. Compaction runs every 1024 deleted slots (fewer on small indexes), each drain turn runs 16 repairs, and a pass that takes more than 100 ms halves the next batch of deletes. Deletes past the batch wait (INFO `svs_deletes_waiting`) and never appear in search results.

**Build with `--svs-prebuilt` for LVQ / LeanVec:**

```bash
./build.sh --svs-prebuilt
valkey-server --loadmodule .build-release-svs-prebuilt/libsearch.so \
  --reader-threads 16 --writer-threads 16 --svs-maintenance-threads 16
```

A source build uses the stack's SVS pin (`07ada20e`) and has no LVQ / LeanVec.

**Known issues:**
- Package 313 does not include SVS #518. Concurrent adds can leave a few vectors unreachable: on an Intel CI runner two concurrent-add unit tests fail on 313 (EightWritersAddConcurrentlyAfterLoad, EightWritersModifyConcurrentlyAndEveryIdIsFound).
- Indexes under about 256 live vectors are not validated on this branch; use larger indexes for benchmarking and correctness checks.
