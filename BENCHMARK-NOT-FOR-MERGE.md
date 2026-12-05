# Benchmark branch: not for merge

This branch exists only so LVQ / LeanVec benchmarks can run with SVS_VAMANA's background repairs before they reach `intel-svs-vamana-submodule-leanvec-lvq`. Don't open a PR from it or merge it; it will be deleted once the changes arrive through the normal sync.

**Contents:** `intel-svs-vamana-submodule-leanvec-lvq` at `8ddda913`, plus these commits from the stack under review on `intel-svs-vamana-submodule`:

| Commit here | From | What |
|---|---|---|
| `fd13ae8b` | #83 (`610aead2`) | docs: a reload after every vector is deleted reports no deleted slots |
| `5d1afd2b` | #87 (`4ca013cf`) | free the SVS handle when deletes empty an index |
| `1b738737` | #88 (`b8693a0f`) | repair the graph after each delete in the background |
| `47819792` | #88 (`539343b0`) | let background repairs use the whole maintenance budget |

**Build with `--svs-prebuilt` only.** The repairs use the SVS task API (`svs_task_create_points_deletion`), which the prebuilt package `svs-c-api-no-omp-2026-12-02-232` has. The source build's SVS pin on this branch predates it, so a source build doesn't compile.

```bash
./build.sh --svs-prebuilt
# module: .build-release-svs-prebuilt/libsearch.so
```

**Behavior to expect:**
- Each delete queues SVS's repair of the deleted vector's graph neighborhood, and the repairs run on the writer pool, on up to `search.svs-maintenance-threads` threads.
- The background pass then only compacts.
- At Cohere 1M x 768-d on 16 vCPU, compaction took 0.8-0.94 s and the worst search 0.9-1.1 s for every SVS kind, against 2.4-9.4 s without the repairs. Writes were 11-20% slower.
