# SVS-VAMANA Vector Index in Redis — Intel® Agent Toolkit

The shared Redis of the Agent Toolkit is open-source **Redis 8** (`redis_stack_tag`, default `8.10.3`). Redis 8 has three vector index types built in: `FLAT`, `HNSW` and **`SVS-VAMANA`**, the graph index from Intel® [Scalable Vector Search](https://github.com/intel/ScalableVectorSearch). SVS-VAMANA can also compress the vectors in the index with Intel's **LVQ** and **LeanVec**.

The toolkit does not create vector indexes itself: each agent app creates its own. The **SVS switch** (`redis_stack_svs_enabled`, off by default) tells apps to use SVS-VAMANA with the compression you choose, and protects the shared Redis with a search timeout.

- [Turn SVS on](#turn-svs-on)
- [Which index and compression to choose](#which-index-and-compression-to-choose)
- [Measured results](#measured-results)
- [Filtered search: set the hybrid policy](#filtered-search-set-the-hybrid-policy)
- [Create and search an SVS-VAMANA index](#create-and-search-an-svs-vamana-index)
- [Settings](#settings)
- [Upgrade from Redis Stack 7.4](#upgrade-from-redis-stack-74)
- [Limits](#limits)

## Turn SVS on

Set the switch in `env/<name>/config.agent-toolkit.yaml` and install the layer again:

```yaml
redis_stack_svs_enabled: true
redis_stack_svs_compression: "none"     # none | LVQ4x4 | LVQ4x8 | LVQ8 | LVQ4 | LeanVec4x8 | LeanVec8x8
```

```bash
./toolkit_manager.sh install agent-toolkit
./toolkit_manager.sh validate agent-toolkit
```

When the switch is on, the toolkit:

1. adds these keys to the `redis-stack-server-credentials` Secret, next to `REDIS_URL`, for apps that create vector indexes:

   | Key | Example | Meaning |
   |---|---|---|
   | `REDIS_VECTOR_ALGORITHM` | `SVS-VAMANA` | Index type to create |
   | `REDIS_VECTOR_COMPRESSION` | `LVQ4x8` | `COMPRESSION` to set; `none` = no compression |
   | `REDIS_VECTOR_REDUCE` | `384` | LeanVec `REDUCE`; only present when `redis_stack_svs_reduce` is set |
   | `REDIS_HYBRID_ADHOC_MAX` | `10000` | Filters that match up to this many entries should use `HYBRID_POLICY ADHOC_BF` ([why](#filtered-search-set-the-hybrid-policy)) |

2. starts Redis with `--search-timeout 10000 --search-on-timeout fail`, so one runaway query cannot block the shared Redis ([why](#filtered-search-set-the-hybrid-policy));
3. for LVQ / LeanVec: runs the Intel build of Redis, only on Intel Xeon nodes with AVX-512, and stops the install if there is no such node;
4. checks in `validate` that the timeout settings are in place and that Redis really uses the requested compression.

Existing indexes are not changed. An app picks up the keys when it creates an index; to move an existing index, drop it without its data (`FT.DROPINDEX <name>`, no `DD`) and create it again.

Turning the switch off again removes the keys and the timeout settings and goes back to the official image. Indexes created with LVQ / LeanVec keep that compression in their definition; on the official image Redis serves them with 8-bit scalar compression (`GlobalSQ8`).

### LVQ and LeanVec: build the Intel image

The official `redis` image has SVS-VAMANA, but it has no Intel compression library: `COMPRESSION LVQ*` / `LeanVec*` quietly become 8-bit scalar compression (`GlobalSQ8`). LVQ and LeanVec need Redis built with `BUILD_INTEL_SVS_OPT=yes`. Build that image once and push it to a registry your cluster can pull from:

```bash
cd images/redis-intel-svs
docker build -t <registry>/redis-intel-svs:8.10.3 .
docker push <registry>/redis-intel-svs:8.10.3
```

```yaml
redis_stack_svs_enabled: true
redis_stack_svs_compression: "LVQ4x8"              # or LeanVec4x8, LeanVec8x8, ...
redis_stack_svs_image: "<registry>/redis-intel-svs"
redis_stack_svs_tag: "8.10.3"
```

The build downloads Intel's prebuilt SVS library. Redis states that a Redis built with it may be used only under **RSALv2** (not AGPLv3 or SSPLv1); see [`images/redis-intel-svs/NOTICE`](../../images/redis-intel-svs/NOTICE). LVQ and LeanVec run on Intel® Xeon® processors with AVX-512; on other CPUs Redis falls back to `GlobalSQ8`.

## Which index and compression to choose

| Your data | Use | Why (measured, see below) |
|---|---|---|
| Up to about 10,000 vectors | Any index, `FLAT` is fine | All index types take about 1–2 ms. SVS compression only starts after about 10,240 vectors (training threshold) |
| About 20,000 vectors or more | A graph index: `HNSW` or `SVS-VAMANA` | `FLAT` grows with the data (274 ms at 1M vectors); graph indexes stay at about 1–3 ms up to 10M |
| Large data where memory matters | `SVS-VAMANA` + LVQ or LeanVec (Intel image, Xeon) | About 62–73% less index memory than HNSW; LVQ4x8 at about the same speed |
| Large data, official image only | `HNSW` or plain `SVS-VAMANA` | `GlobalSQ8` (the official image's compression) did not reach recall 0.95 from 100,000 vectors up |

**Which compression:** Intel's selection guide ([Similarity Search Optimization Guides](https://github.com/intel/optimization-zone/blob/main/software/similarity-search/README.md), and its [Redis guide](https://github.com/intel/optimization-zone/blob/main/software/similarity-search/redis/README.md)) gives the rule of thumb: **fewer than 768 dimensions → LVQ** (LVQ4x4, LVQ4x8 or LVQ8), **768 dimensions or more → LeanVec** (LeanVec4x8 or LeanVec8x8). Our measurements on one Xeon 6 server, with Redis' default build settings:

- **1536 dimensions** (OpenAI ada-002), 1M vectors: LeanVec4x8 (`REDUCE 384`) was faster than LVQ4x8 with a smaller index (1.42 ms vs 1.57 ms, 1.8 GB vs 2.3 GB) at recall 0.95.
- **768 dimensions** (Cohere), 20k to 10M vectors, with Redis' default settings (search window up to 320):
  - **LVQ4x8** kept recall 0.976–0.999 at about HNSW's speed (10M: 1.92 ms, 17,428 searches/s) with a 62% smaller index.
  - **LVQ4x4** gave the smallest index (73% smaller than HNSW at 10M) and stayed above recall 0.95 at every size, but needed
    larger windows at 1M+ vectors, so it was slower there (10M: 2.96 ms, 8,912 searches/s).
  - **LeanVec8x8** (`REDUCE 384`, the default) reached recall 0.95 up to 5M vectors (0.948 at 10M); **LeanVec4x8** up to 500k
    (0.942 at 1M). Reducing further (`REDUCE 192`) lowered LeanVec4x8 to 0.875 at 10M.

- **With tuned build settings** (`GRAPH_MAX_DEGREE 64` for SVS, `M 32` for HNSW; see [Tuned build settings](#tuned-build-settings-and-larger-search-windows)), every compression reached recall 0.95 at 10M vectors, and LVQ4x8 and LeanVec8x8 did it at about HNSW's speed (1.9–2.0 ms).

Check recall on your own data before you choose. If LeanVec recall is too low, Intel's Redis guide lists the steps: a larger `SEARCH_WINDOW_SIZE`, a larger `REDUCE`, a higher `TRAINING_THRESHOLD` (20,000–50,000), LeanVec8x8, or a larger `GRAPH_MAX_DEGREE`. In our tests at 10M vectors, `GRAPH_MAX_DEGREE 64` raised the best recall of LeanVec8x8 from 0.948 to 0.979 and of LeanVec4x8 from 0.943 to 0.975 (search windows up to 1000).

**SVS-VAMANA without compression** gave the highest recall (0.985 at 10M) but was not faster than HNSW with Redis' default settings (10M: 2.76 ms vs 1.99 ms per search). With `GRAPH_MAX_DEGREE 64` it reached recall 0.999 and was about as fast as HNSW at recall 0.95.

## Measured results

### Test setup

| | |
|---|---|
| CPU | Intel® Xeon® 6 6783P-C, 2 sockets × 80 cores, 2 threads per core, 4 NUMA nodes, 672 MiB L3, up to 3.9 GHz, turbo on, `performance` governor |
| Memory | 1 TB DDR5-6400 (16 DIMMs) |
| OS | Ubuntu 24.04.5 LTS, kernel 6.8.0-134 |
| Redis | 8.10.3 in Kubernetes 1.35.4, one pod with a 16-CPU limit, 16 search workers. LVQ / LeanVec on the Intel build (`images/redis-intel-svs`, `BUILD_INTEL_SVS_OPT=yes`); `none` and GlobalSQ8 on the official `redis:8.10.3` image |
| Indexes | HNSW `M 16`, `EF_CONSTRUCTION 200`. SVS-VAMANA with Redis' default build settings. LeanVec `REDUCE` as stated per result. [Tuned build settings](#tuned-build-settings-and-larger-search-windows): SVS `GRAPH_MAX_DEGREE 64`, HNSW `M 32` |
| Search | k = 10, cosine distance, search window (`EF_RUNTIME` / `SEARCH_WINDOW_SIZE`) swept 10–320 (10–1000 for the tuned build settings); each result is the fastest window that reaches the shown recall |
| Client | Python (redis-py), on the same host. Search time = 1 client; searches per second = 64 concurrent clients |
| Datasets | [VectorDBBench](https://github.com/zilliztech/VectorDBBench) Cohere (768-d, up to 10M vectors) and OpenAI (1536-d, up to 5M). Recall@10 against exact answers for every size |
| Runs | 100k and 1M: median of 3 runs; other sizes: 1 run. Tested in December 2026 |

**Results may vary.** These numbers come from one server with the setup above. Speed, memory and recall depend on your hardware, CPU and memory settings, Redis version and build, index settings, data and query mix. Measure with your own data before you choose. Performance varies by use, configuration and other factors.

Each chart has its values in a table under it.

![Search time by number of vectors](../assets/redis-svs/1_search_time_by_size.png)

![Searches per second by number of vectors](../assets/redis-svs/2_searches_per_second_by_size.png)

![Vector index memory by number of vectors](../assets/redis-svs/3_index_memory_by_size.png)

![Best recall by number of vectors](../assets/redis-svs/4_best_recall_by_size.png)

**Writes, restart and correctness** (1M vectors, 768-d):

| Index | New entries per second (until indexed) | Restart (`DEBUG RELOAD`) | After restart | Deleted entries returned | Updated entries found |
|---|---|---|---|---|---|
| SVS-VAMANA | 4,000 | 213 s | same documents and compression | 0 / 300 | 300 / 300 |
| SVS-VAMANA + LVQ4x8 | 6,667 | 139 s | same documents and compression | 0 / 300 | 300 / 300 |

A restart rebuilds the graph: plan for minutes of loading at 1M vectors and more.

**In a real agent** (LLM on CPU, about 16 s per turn), memory search was under 0.2% of task time with every index type, even with 100,000 memories per user. The index type matters when agents search a lot, memory is large, many agents run at once and the LLM is fast.

### Tuned build settings and larger search windows

The results above use Redis' default build settings and search windows up to 320. We ran 1M, 5M and 10M Cohere vectors again with:

- **SVS-VAMANA:** `GRAPH_MAX_DEGREE 64` (default 32), `CONSTRUCTION_WINDOW_SIZE 200`;
- **HNSW:** `M 32` (default 16), `EF_CONSTRUCTION 200`;
- **search windows** 10, 20, 40, 80, 160, 320, 500 and 1000.

Everything else is as in the test setup above. 1 run per point.

![10M vectors, tuned settings: recall for each search window](../assets/redis-svs/6_tuned_recall_by_window.png)

![10M vectors, tuned settings: search time for each search window](../assets/redis-svs/7_tuned_search_time_by_window.png)

**10M vectors, default → tuned settings** (search time and searches per second at the smallest window that reaches recall 0.95):

| Index | Search time at recall 0.95 | Searches per second (64 clients) | Best recall (window) | Index memory | Build time |
|---|---|---|---|---|---|
| HNSW | 1.99 → 2.07 ms | 20,204 → 20,314 | 0.974 (320) → 0.990 (1000) | 31.8 → 32.9 GB | 37 → 50 min |
| SVS-VAMANA | 2.76 → **1.60 ms** | 12,742 → **19,460** | 0.985 (320) → **0.999** (1000) | 29.8 → 31.0 GB | 50 → 94 min |
| SVS + LVQ4x8 | 1.92 → 1.96 ms | 17,428 → 16,106 | 0.979 (320) → **0.996** (1000) | 12.0 → 13.2 GB | 44 → 74 min |
| SVS + LVQ4x4 | 2.96 → **1.92 ms** | 8,912 → **16,445** | 0.958 → 0.972 (1000) | 8.5 → 9.7 GB | 48 → 81 min |
| SVS + LeanVec8x8 | not reached → **1.88 ms** | – → **20,885** | 0.948 → 0.979 (1000) | 12.1 → 13.3 GB | 44 → 65 min |
| SVS + LeanVec4x8 | not reached → 4.54 ms | – → 5,843 | 0.943 → 0.975 (1000) | 10.3 → 11.5 GB | 47 → 65 min |

**All sizes, tuned settings** (search time at the smallest window that reaches recall 0.95, and the best recall over windows 10–1000):

| Index | 1M: time at 0.95 | 5M: time at 0.95 | 10M: time at 0.95 | Best recall 1M / 5M / 10M |
|---|---|---|---|---|
| HNSW, `M 32` | 2.02 ms | 2.05 ms | 2.07 ms | 0.996 / 0.995 / 0.990 |
| SVS-VAMANA, degree 64 | 2.00 ms | 2.06 ms | 1.60 ms | 0.999 / 0.999 / 0.999 |
| SVS + LVQ4x8, degree 64 | 1.65 ms | 1.99 ms | 1.96 ms | 0.996 / 0.996 / 0.996 |
| SVS + LVQ4x4, degree 64 | 2.38 ms | 2.79 ms | 1.92 ms | 0.968 / 0.967 / 0.972 |
| SVS + LeanVec8x8, degree 64 | 1.73 ms | 1.96 ms | 1.88 ms | 0.975 / 0.976 / 0.979 |
| SVS + LeanVec4x8, degree 64 | 3.63 ms | not reached | 4.54 ms | 0.974 / 0.728 / 0.975 |

What this shows:

- **Higher graph degree helps SVS most.** Every SVS variant reached recall 0.95 at 10M. Plain SVS-VAMANA, LVQ4x4 and LeanVec8x8 became 35–50% faster at that recall, or reached it for the first time.
- **The cost is at build time and in memory.** Builds took 1.4–1.9× longer (10M: 65–94 min), and indexes were about 10% larger. A restart rebuilds the graph, so restarts take longer too.
- **Windows above 320 are for top recall only.** SVS-VAMANA, LVQ4x8 and HNSW still gain a little (10M, window 320 → 1000: 0.996 → 0.999, 0.992 → 0.996, 0.984 → 0.990), but each search takes 2–3× longer (for example LVQ4x8: 5.7 → 17.1 ms).
- **Compression sets a ceiling.** LVQ4x4 and the LeanVec variants level off at about 0.97–0.98 whatever the window.
- **One odd result:** at 5M vectors, LeanVec4x8 reached only 0.728 at window 1000, while 1M and 10M reached 0.974–0.975. We did not find the cause. Check LeanVec4x8 recall on your own data.

**Which settings to use:**

| Your goal | Settings |
|---|---|
| Recall about 0.95, fast search | Default build settings, or `GRAPH_MAX_DEGREE 64` if your SVS index does not reach 0.95. Window 40–80 |
| Recall 0.98–0.99 | `GRAPH_MAX_DEGREE 64` with SVS-VAMANA or LVQ4x8, window 160–320 (3–6 ms at 10M) |
| Highest recall (0.995 or more) | SVS-VAMANA or LVQ4x8 with `GRAPH_MAX_DEGREE 64`, window 500–1000 (8–22 ms at 10M) |
| Smallest index | LVQ4x4 with `GRAPH_MAX_DEGREE 64`: recall 0.95 at 1.9 ms, 9.7 GB at 10M, but no more than about 0.97 |
| Fast builds or frequent restarts | Keep the default graph degree |

`GRAPH_MAX_DEGREE` and `CONSTRUCTION_WINDOW_SIZE` are set in `FT.CREATE` and need a rebuild to change. The search window can be set per query, so you can try larger windows on a running index.

## Filtered search: set the hybrid policy

A filtered vector search (`(@user_id:{alice})=>[KNN 4 @embedding $vec]`) runs in one of two ways:

- `ADHOC_BF`: compare the query with only the entries that match the filter;
- `BATCHES`: walk the graph and keep the entries that match the filter.

Redis 8.10.3 picks one with fixed limits in its vector library (`preferAdHocSearch` in `VecSim/algorithms/svs/svs.h`):

| Filter matches | Redis picks `ADHOC_BF` when | Otherwise |
|---|---|---|
| under 7% of the index | the index has fewer than 750,000 vectors | `BATCHES` |
| 7% – 21% | the index has fewer than 75,000 vectors, or `k` > 12 | `BATCHES` |
| over 21% | the index has fewer than 75,000 vectors | `BATCHES` |

From 750,000 vectors on, a filter that matches only a few entries makes Redis walk the whole graph:

![Filter matching 1 entry](../assets/redis-svs/5_filter_one_entry_by_size.png)

While such a query runs, Redis answers no other command. With Redis' default `search-on-timeout return`, the query `TIMEOUT` is not applied to it (a 5 s timeout let it run 44.8 s); with `search-on-timeout fail` it stops at the timeout (5.1 s, `SEARCH_TIMEOUT` error). That is why the switch sets `fail` and a 10 s timeout.

**Rule for apps** (measured up to 10M vectors):

- the filter matches **up to `REDIS_HYBRID_ADHOC_MAX` entries (default 10,000)** → add `HYBRID_POLICY ADHOC_BF`: under 3 ms with exact results at every size we tested;
- otherwise → `HYBRID_POLICY BATCHES` with a larger window (`SEARCH_WINDOW_SIZE` 160 or more): at window 80, recall was 0.91–0.95 for filters matching 1–21% of a large index.

```
FT.SEARCH agent_memory "(@user_id:{alice})=>[KNN 4 @embedding $vec HYBRID_POLICY ADHOC_BF AS score]" PARAMS 2 vec "<bytes>" RETURN 2 text score SORTBY score DIALECT 2
```

`HYBRID_POLICY ADHOC_BF` together with `EF_RUNTIME` is rejected on an HNSW index (`SEARCH_ADHOC_EF_RUNTIME_IRRELEVANT`); on SVS-VAMANA, `SEARCH_WINDOW_SIZE` is accepted with it.

## Create and search an SVS-VAMANA index

Get the Redis URL and the vector settings from the toolkit's Secret (see [Backend connections](backend-connections.md#redis)):

```bash
S=redis-stack-server-credentials
export REDIS_URL=$(kubectl get secret $S -n redis -o jsonpath='{.data.REDIS_URL}' | base64 -d)
export REDIS_VECTOR_COMPRESSION=$(kubectl get secret $S -n redis -o jsonpath='{.data.REDIS_VECTOR_COMPRESSION}' | base64 -d)
# Only present for LeanVec with redis_stack_svs_reduce set; empty otherwise.
export REDIS_VECTOR_REDUCE=$(kubectl get secret $S -n redis -o jsonpath='{.data.REDIS_VECTOR_REDUCE}' | base64 -d)
```

### With redis-cli

```
# SVS-VAMANA, 768-dimension vectors, cosine distance, filter by user
FT.CREATE agent_memory ON HASH PREFIX 1 memory: SCHEMA user_id TAG text TEXT embedding VECTOR SVS-VAMANA 6 TYPE FLOAT32 DIM 768 DISTANCE_METRIC COSINE

# Same, with compression (LVQ / LeanVec need the Intel image)
FT.CREATE agent_memory ON HASH PREFIX 1 memory: SCHEMA user_id TAG text TEXT embedding VECTOR SVS-VAMANA 8 TYPE FLOAT32 DIM 768 DISTANCE_METRIC COSINE COMPRESSION LVQ4x8
```

The number after `SVS-VAMANA` is the count of the words that follow it (`6` or `8` above). `FT.INFO agent_memory` shows `algorithm SVS-VAMANA` and the compression Redis really uses (`GlobalSQ8` means the Intel library is missing).

The search is the same as for HNSW. Only the tuning option has another name: `SEARCH_WINDOW_SIZE` instead of `EF_RUNTIME` (`EF_RUNTIME` on an SVS-VAMANA index returns an error):

```
FT.SEARCH agent_memory "*=>[KNN 4 @embedding $vec SEARCH_WINDOW_SIZE 80 AS score]" PARAMS 2 vec "<bytes>" RETURN 2 text score SORTBY score DIALECT 2
```

In our tests, windows of 80–160 reached recall 0.95 at 1M–10M vectors; small indexes need less.

### With RedisVL (Python)

[RedisVL](https://github.com/redis/redis-vl-python) supports SVS-VAMANA from 0.11.0 (`pip install redisvl`); the results above used 0.34.0:

```python
import os
import numpy as np
from redisvl.index import SearchIndex
from redisvl.query import VectorQuery

attrs = {"algorithm": "svs-vamana", "dims": 768, "distance_metric": "cosine", "datatype": "float32"}
compression = os.environ.get("REDIS_VECTOR_COMPRESSION", "")  # empty when the switch is off
if compression not in ("", "none"):
    attrs["compression"] = compression
reduce = os.environ.get("REDIS_VECTOR_REDUCE", "")  # only set for LeanVec with redis_stack_svs_reduce
if reduce and compression.startswith("LeanVec"):
    attrs["reduce"] = int(reduce)
schema = {
    "index": {"name": "agent_memory", "prefix": "memory", "storage_type": "hash"},
    "fields": [{"name": "user_id", "type": "tag"}, {"name": "text", "type": "text"},
               {"name": "embedding", "type": "vector", "attrs": attrs}],
}
index = SearchIndex.from_dict(schema, redis_url=os.environ["REDIS_URL"])
index.create(overwrite=False)

vec = np.random.rand(768).astype(np.float32)
index.load([{"user_id": "alice", "text": "Prefers email updates", "embedding": vec.tobytes()}])
query = VectorQuery(vector=vec.tolist(), vector_field_name="embedding", return_fields=["text"],
                    num_results=4, search_window_size=80)
print(index.query(query))
```

RedisVL 0.34.0 reads a compressed index back with the wrong compression name (`GlobalSQ8` reads as `lvq4x4`). An app that compares the schema before it reuses an index may then create a new, empty index; create with `overwrite=False` and reuse the existing index without that comparison.

## Settings

| Setting | Where | Default | What it does |
|---|---|---|---|
| `redis_stack_svs_enabled` | `env/<name>/config.agent-toolkit.yaml` | `false` | The SVS switch |
| `redis_stack_svs_compression` | same | `none` | Compression apps are told to use |
| `redis_stack_svs_reduce` | same | `0` | LeanVec `REDUCE` (LeanVec only; install stops if set with another compression); `0` = Redis default (half the dimensions) |
| `redis_stack_svs_image` / `redis_stack_svs_tag` | same | `""` / `8.10.3` | Intel build of Redis, used for LVQ / LeanVec |
| `redis_stack_svs_adhoc_max` | same | `10000` | `REDIS_HYBRID_ADHOC_MAX` for apps |
| `redis_stack_search_timeout_ms` | same | `10000` | `search-timeout` while SVS is on |
| `redis_stack_search_on_timeout` | same | `fail` | `search-on-timeout` while SVS is on |
| `redis_stack_image` / `redis_stack_tag` | same | `redis` / `8.10.3` | Redis image while SVS is off or without LVQ / LeanVec. SVS-VAMANA needs **8.2 or later** |
| `redis_stack_image_pull_policy` | same | `Always` | Image pull policy; `IfNotPresent` for an image loaded on the nodes instead of a registry |
| `GRAPH_MAX_DEGREE` | `FT.CREATE` | `32` | Links per vector in the graph. Higher = more accurate, more memory, slower build. 64 tested above |
| `CONSTRUCTION_WINDOW_SIZE` | `FT.CREATE` | `200` | Search window while building. Higher = better graph, slower build |
| `TRAINING_THRESHOLD` | `FT.CREATE` | `10240` | Vectors used to learn the compression; below it the index behaves like FLAT |
| `SEARCH_WINDOW_SIZE` | `FT.CREATE` or the query | `10` | Search window. Higher = more accurate, slower |

RedisVL uses its own build defaults (`graph_max_degree` 40, `construction_window_size` 250, `search_window_size` 20) unless you set them. Redis 8.10 searches with 16 worker threads by default (fewer if Redis sees fewer CPU cores); check with `CONFIG GET search-workers`.

## Upgrade from Redis Stack 7.4

**Storage permissions.** Redis 8 runs as UID 999; Redis Stack 7.4 ran as root. Redis 8 must be able to read the old data (`dump.rdb`) and write to its data folder. Storage that applies the pod's `fsGroup` (local-path, Ceph, and the toolkit's own NFS) needs nothing. For other storage, check first:

```bash
kubectl exec -n redis redis-stack-server-0 -- ls -lan /data
```

If the folder is not writable by UID or GID 999, or `dump.rdb` is not readable by them, stop Redis and give the files to UID 999 on the storage itself. The Redis pod cannot do it: it drops all Linux capabilities, so it cannot change file owners.

```bash
kubectl scale statefulset -n redis redis-stack-server --replicas=0
PV=$(kubectl get pvc -n redis db-redis-stack-server-0 -o jsonpath='{.spec.volumeName}')
kubectl get pv "$PV" -o jsonpath='{.spec.hostPath.path}{.spec.csi.volumeAttributes}{"\n"}'   # node folder, or NFS server, share and subdir
sudo chown -R 999:999 <that folder>          # on that node or on the NFS server
```

Then install and validate the layer again (`./toolkit_manager.sh install agent-toolkit`, `./toolkit_manager.sh validate agent-toolkit`) and check that Redis can save:

```bash
kubectl exec -n redis redis-stack-server-0 -- sh -c \
  'redis-cli -a "$REDIS_PASSWORD" --no-auth-warning BGSAVE; sleep 2; redis-cli -a "$REDIS_PASSWORD" --no-auth-warning INFO persistence | grep rdb_last_bgsave_status'
# rdb_last_bgsave_status:ok
```

## Limits

- **LVQ and LeanVec are not in the official image.** They need the Intel build (`images/redis-intel-svs`, used under RSALv2) and an Intel Xeon CPU with AVX-512. Elsewhere Redis uses `GlobalSQ8` without an error; `validate` reports it.
- **SVS-VAMANA does not make Redis faster in general.** At the same recall it was about as fast as HNSW with LVQ4x8, and slower without compression. Its gain is memory, and accuracy at high search windows.
- **A restart reloads the graph**, which takes minutes at 1M+ vectors.
- **Only on Redis 8.2 or later.** On an older Redis, `FT.CREATE` with `SVS-VAMANA` fails with `Bad arguments for vector similarity algorithm`.
- **Measured on one Intel Xeon 6 server with one client host**, two datasets, mostly single runs; LeanVec at 768 dimensions with default settings only. Measure with your own data before you switch.
