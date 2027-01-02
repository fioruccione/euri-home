# Gemma 4 26B-A4B on Jetson AGX Xavier 32 GB

**One MTP draft per cycle cut mean response time from 12.25 to 9.99 seconds.** The first token still took about 5.8 seconds. For this workload, faster generation saved an average of 2.26 seconds per request.

[150 per-request measurements](timings.csv) · [CUDA patches and build notes](../README.md) · [Euri Home](../../../README.md)

## What the server delivered

This 2 January 2027 benchmark (8C) used 50 synthetic requests per run. Each request contained 2,048 uncached input tokens and generated exactly 128 tokens. All three runs used the same patched llama.cpp build (6C).

| Concurrent requests | MTP | Median prefill per request (tok/s) | Median decode per request (tok/s) | Aggregate output (tok/s) | Mean time to first token | Mean time to completion |
|---:|---|---:|---:|---:|---:|---:|
| 1 | Off | 364.11 | 19.64 | 10.45 | 5.78 s | 12.25 s |
| 1 | One draft | 362.84 | **31.06** | **12.81** | 5.82 s | 9.99 s |
| 8 | Off | 139.19 | 2.41 | 14.41 | 18.96 s | 70.20 s |

With one active request, MTP shortened all 50 paired completion times. It increased median decode speed by 58.2% and aggregate throughput by 22.6%. The server accepted 2,763 of 3,555 draft tokens (77.7%). The eight-request run traded latency for aggregate throughput. The usual home configuration has two slots.

The GPU peaked at 62.5 °C and the CPU at 56.5 °C. Available system memory stayed above 5.8 GiB. The power log was empty, so this run provides no energy-efficiency result.

## How to read the numbers

- **Decode** is the median of the generation rates reported by llama-server for individual requests. Prefill uses the corresponding prompt processing rates.
- **Aggregate output** counts all 6,400 generated tokens in a run and divides by elapsed time from the first request to the last completion, including prefill. The three timed windows lasted 612.53, 499.43 and 444.14 seconds, respectively.
- **Time to first token** runs from the client sending a request to receiving the first streaming event containing a token or text. Completion includes the entire response stream. These timings cover the local model server. Speech recognition, synthesis, home automation and phone latency are outside the measurement.

## AGX Orin reference

[Jetson AI Lab](https://www.jetson-ai-lab.com/models/gemma4-26b-a4b/) reports the following **output rates with speculative decoding off**. We read them as aggregate across concurrent requests; the source labels them only as output tokens per second. The [NVIDIA data file](https://github.com/NVIDIA-AI-IOT/jetson-ai-lab/blob/main/src/data/benchmarks.json) stores them under `gemma4-26b-a4b` → `orin` → `llama.cpp` → `off` → `throughput`.

| Concurrent requests | Xavier 32 GB, this run | Orin 64 GB, NVIDIA |
|---:|---:|---:|
| 1 | 10.45 tok/s | 18.1 tok/s |
| 8 | 14.41 tok/s | 31.0 tok/s |

On that reading, the Orin figure of 31.0 tok/s covers eight concurrent requests including prefill. The Xavier figure of 31.06 tok/s measures the generation phase of one request with MTP. They answer different questions.

This is a cross-study reference. The [NVIDIA recipe](https://github.com/NVIDIA-AI-IOT/jetson-ai-lab/blob/main/src/content/models/gemma4-26b-a4b.md) lists Q4_0, while Xavier used UD-Q4_K_XL. We could not verify identical weights, clients, builds, inputs or power settings across devices. The NVIDIA table has no matching llama.cpp MTP result. Its vLLM MTP figures use SPEED-Bench, a separate workload.

## Repeating the workload

1. Use [llama.cpp at 00756de](https://github.com/ggml-org/llama.cpp/tree/00756dea4c6d7499958f37f013e723f0c47f101b) with the [3C, 4D and 6C patches](../README.md) on Volta SM 7.2. The model was `gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf`. The MTP assistant was `mtp-gemma-4-26B-A4B-it-qat-Q8_0.gguf`.
2. Start a fresh local server for each table row in order. Use the [server arguments](../../systemd/gemma4-serve.service) with 32,768 total context, six CPU threads and GPU offload. For both single-request runs use two slots with only slot 0 active. For the load test use `-np 8`, giving 4,096 tokens per slot. For MTP off omit `-md` and all `--spec-*` options. For MTP on use `--spec-type draft-mtp --spec-draft-n-max 1 --spec-draft-ngl 99` with the draft file.
3. Issue one excluded warm-up request on slot 0 with index −1. Then send requests 0–49 in order to the local streaming `/completion` endpoint. Each worker owns a slot and takes the next input as soon as its previous request finishes. The client pre-generates the input arrays before starting the timed batch.

The Python standard-library generator and request fields were as follows.

```python
import random

def request(index, slot):
    rng = random.Random(80172 + index)
    return dict(prompt=[rng.randrange(10000, 200000) for _ in range(2048)],
                id_slot=slot, n_predict=128, seed=8100 + index, temperature=0,
                stream=True, return_tokens=True, cache_prompt=False, ignore_eos=True)
```

The [NVIDIA benchmarking guide](https://www.jetson-ai-lab.com/tutorials/genai-benchmarking/) informed the workload. Our client used Python and local HTTP. The CSV contains run-relative times in seconds. Use the request index to pair inputs across runs. To check the aggregate and median rates, run the following in this directory.

```python
import csv
from statistics import median

with open("timings.csv", newline="") as file:
    rows = list(csv.DictReader(file))
for run in ("single", "single_mtp", "eight"):
    group = [r for r in rows if r["run"] == run]
    elapsed = max(float(r["end_s"]) for r in group) - min(float(r["start_s"]) for r in group)
    throughput = sum(int(r["output_tokens"]) for r in group) / elapsed
    decode = median(float(r["decode_tps"]) for r in group)
    print(run, round(throughput, 2), round(decode, 2))
```

There was one server start per configuration. Synthetic token IDs, greedy decoding and forced output length affect acceptance. Real conversations can reuse prompt cache and may give different results. This experiment measures the effect of enabling MTP on 6C. It cannot isolate the contribution of the patches themselves.
