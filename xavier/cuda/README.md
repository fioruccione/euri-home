# Gemma on Jetson AGX Xavier

Three optional patches target Volta SM 7.2, the GPU generation of the Xavier. On other GPUs, build llama.cpp without them. The reference build used CMake 3.30.5, GCC 9.4 and CUDA 12.2 on ARM64. The benchmark used a Jetson AGX Xavier 32 GB, Gemma 4 26B-A4B Q4_K_XL, one Q8_0 MTP draft per cycle, a total context of 32,768 and two slots. See the [server unit](../systemd/gemma4-serve.service) for arguments.

## Fixed-length server benchmark (8C)

On the 6C build, enabling one MTP draft reduced mean completion time from 12.25 to 9.99 seconds with one active request. See the [2,048-input / 128-output results](8c/README.md) for all 150 timings, the eight-request load test and the AGX Orin reference.

## Earlier patch benchmarks

Each experiment below used an A/B/B/A order and six full prefill measurements per length per engine. The table shows medians in tokens per second with prompt reuse disabled. The baseline for each experiment was measured again.

| Prompt | Original → Flash Attention (3C) | 3C → expert kernel (4D) |
|---:|---:|---:|
| 512 | 310.9 → 344.6 (+10.8%) | 340.5 → 361.2 (+6.06%) |
| 2,048 | 292.3 → 343.1 (+17.4%) | 339.5 → 360.6 (+6.21%) |
| 4,096 | 281.6 → 341.4 (+21.3%) | 339.0 → 358.0 (+5.60%) |

**3C** enables Volta MMA for selected Flash Attention shapes and splits the output calculation for 512-wide heads to reduce register spills. Top-token agreement was 96.1% over 181 positions, below the original 98% target. Changes to microbatch size in the baseline also yielded 96.1–96.4%. Generated wording can differ. The blind review of 44 cases gave 13 preferences for the baseline, 14 for 3C and 17 ties, with one reviewer.

**4D** uses a narrower dot product for selected Q4_0 expert operations with 508 or 512 input tokens. It saved 0.64 seconds to first token on the 4,096-token case. Decode changed from 30.00 to 30.04 tokens/s with one stream and from 17.21 to 17.13 per stream with two. The top 100 candidates and reported log probabilities matched at 256 sampled positions. Short follow-ups with a warm cache may see little benefit.

**6C** builds on 4D. When two tokens are decoded together, it lets the same block process the expert they share. It covers Q4_0 weights, eight selected experts and two matrix shapes of Gemma 4 26B-A4B. The comparison with 4D used the same A/B/B/A order.

| Metric | 4D | 6C | Change |
|---|---:|---:|---:|
| Decode, one stream (tokens/s) | 29.73 | 30.61 | +2.93% |
| Decode, two streams (tokens/s each) | 17.04 | 17.14 | +0.59% |
| Prefill, 512 tokens (tokens/s) | 359.0 | 351.5 | −2.10% |
| Prefill, 2,048 tokens (tokens/s) | 355.9 | 352.6 | −0.91% |
| Prefill, 4,096 tokens (tokens/s) | 356.5 | 354.2 | −0.65% |

The gain is small and prefill was slightly slower at every length. The 12 test replies were identical, and so were the top 100 log probabilities at 256 positions. The sample covers two server starts per version. The reference household has used 6C since 31 December 2026.

## Build notes

Use a fresh checkout of [llama.cpp at the benchmark commit](https://github.com/ggml-org/llama.cpp/tree/00756dea4c6d7499958f37f013e723f0c47f101b). Start at the Euri Home root. The patches include upstream code under the [MIT license](LICENSE.llama.cpp).

```sh
patches="$PWD/xavier/cuda"
cd ../llama.cpp
git checkout --detach 00756dea4c6d7499958f37f013e723f0c47f101b
git apply "$patches/3c.patch"
git apply --directory=ggml/src/ggml-cuda "$patches/4d.patch"
git apply --directory=ggml/src/ggml-cuda "$patches/6c.patch"
```

For 4D alone, leave out the last line. The measured 4D build recompiled seven CUDA units separately, and 6C then replaced only `mmvq.cu`. To request those same definitions in a clean build, append the following to the checkout's `ggml/src/ggml-cuda/CMakeLists.txt` before configuring. This CMake recipe still needs a fresh build on Xavier. The benchmark used the original per-file compilation procedure.

```cmake
if (GGML_CUDA_FA_SM72_MMA)
    foreach(shape IN ITEMS 8-ncols2_8 4-ncols2_8 8-ncols2_4 16-ncols2_4 16-ncols2_2 32-ncols2_2)
        set_property(SOURCE "${CMAKE_CURRENT_SOURCE_DIR}/template-instances/fattn-mma-f16-instance-f16-f16-ncols1_${shape}.cu"
            APPEND PROPERTY COMPILE_DEFINITIONS GGML_CUDA_FA_SM72_SPLIT_DV)
    endforeach()
    set_property(SOURCE "${CMAKE_CURRENT_SOURCE_DIR}/template-instances/mmq-instance-q4_0.cu"
        APPEND PROPERTY COMPILE_DEFINITIONS EURI_4D=1)
endif()
```

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=ON \
    -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=72 \
    -DGGML_CUDA_FA=ON -DGGML_CUDA_FA_SM72_MMA=ON
cmake --build build --parallel 4 --target llama-server test-backend-ops llama-bench
```

Compare against a separate baseline build. Check process exit codes, CUDA errors, numerical accuracy and full-model outputs before using a new library. The measured rates depend on the prompt, model files, compiler and sampling settings.
