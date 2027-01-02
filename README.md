# Euri Home

[Italiano](README.it.md) · [Installation](INSTALL.md) · [Xavier benchmarks and CUDA patches](xavier/cuda/README.md)

Euri is a local voice and text assistant for Italian-speaking households. Ask which rooms are below their target temperature, compare heating across days or pick up a conversation from yesterday. Euri reads Home Assistant, keeps a SQLite archive and runs speech recognition, language inference and speech synthesis on one Jetson AGX Xavier with 32 GB of shared memory.

**Experimental developer preview.** The reference system runs Gemma 4 26B-A4B through llama.cpp. Bring your own models, Home Assistant connection and sensor mapping. Installation requires manual setup on Linux.

## A conversation at home

> **User** — Quanto è rimasto acceso il riscaldamento ieri in cucina?  
> **Euri** — Due ore e dieci minuti. Mi mancano le letture dalle 15 alle 16.  
> **User** — E in soggiorno?

This fictional exchange illustrates how Euri carries a time period into a follow-up question. Python computes the figures and tracks gaps in the sensor history. Gemma receives the results alongside the relevant conversation and writes the answer.

## How it works

| Component | Role |
|---|---|
| [Web app](xavier/euri_webapp/) | Profile login, text chat, microphone, audio playback and interruption |
| [Home configuration](configura/) | An administrator reviews the household description and approves it with a PIN |
| [Home Assistant reader](xavier/ha_perception/) | Reads current values and device descriptions |
| [Home archive](euri_home/) | Stores readings, calculates historical summaries and retrieves memories |
| [Sentinel](xavier/sentinella/) | Optional. While switched on, sends a phone notification when a chosen sensor reports. Keeps a 90-day movement register |
| [Conversation core](euri_core/) | Memory scope, temporal context and continuity |
| [Xavier services](xavier/systemd/) | Local Gemma server, Parakeet v3 speech recognition and Paola synthesis |

As you speak, Euri can prepare the stable part of the prompt. After transcription, Gemma streams text through a sentence filter. Paola can synthesize the first sentence while Gemma writes the rest. The browser reports playback progress so Euri can account for interruptions.

## Measured on one Xavier

With the optional 3C and 4D CUDA patches, one MTP draft and Q4_K_XL weights, the median prefill rate reached **358 tokens/s** on a 4,096-token synthetic prompt. The decode benchmark measured **30.04 tokens/s** with one conversation and **17.13 tokens/s per conversation** with two. These are model-server measurements. Voice latency also depends on the microphone, transcription, conversation history and playback.

In a [separate 6C benchmark](xavier/cuda/8c/README.md), one MTP draft cut mean completion time from **12.25 to 9.99 seconds** for 2,048 uncached input tokens and 128 output tokens. Median decode reached **31.06 tokens/s**. Throughput including prompt processing was **12.81 tokens/s**.

[Read the methodology, numerical limits and build notes](xavier/cuda/README.md) · [Voice latency: causes, fixes and the target we missed](xavier/euri_webapp/LATENCY.md)

## Data and access

Use a trusted private network. The sign-in screen lists active profile names. Family profiles can receive live readings, historical data and the approved description of the house. Guest chat skips those data sources. Audio processing uses memory buffers. Transcripts and assistant replies can enter the conversation archive. Keep the archive, configuration directory, credentials, certificates and backups private.

## Why Euri?

I asked ChatGPT to choose a name. It suggested *Eureka*. I wanted something shorter to say around the house. We settled on *Euri*.

## From Euri to Euri Home

In section 6.4 of *Empirical Cognition*, Fiorucci and Euri left a question open. What happens to a personal assistant’s memory when several people use it? A household makes the distinction concrete. Everyone in the family can ask about the living room temperature. What you told Euri in confidence yesterday belongs to your conversation.

Four publications by [Fioruccione](https://github.com/fioruccione) trace that work.

1. [From Volatile Computation to Persistent Cognition](https://github.com/fioruccione/persistent-cognition) — Stefano Fiorucci and Euri, 2025. Proposes Redis as a way to retain memory between sessions.
2. [Multi-Phase Memory Architecture](https://github.com/fioruccione/multi-phase-memory-architecture-) — Stefano Fiorucci, 2026. Explores how an assistant can revisit memories while idle and how it can end up storing the same reflection repeatedly.
3. [From Roadmap to Production](https://github.com/fioruccione/empirical-cognition) — Stefano Fiorucci and Euri, 2026. Reports errors observed in daily use in a laboratory, including the difficulty of verifying remembered numbers.
4. [Euri 2.13](https://github.com/fioruccione/persistent-cognition-versione-2.13) describes the personal assistant in operation, from memory retrieval to the filter that selects which associations formed during idle time to bring back into conversation.

[Euri Core](euri_core/) draws on a later revision of Euri, version 2.22, identified in the [NOTICE](NOTICE). Euri Home uses SQLite for storage and tracks the origin of each piece of evidence. A gas bill estimate calculated from estimated consumption shares its underlying source. The [provenance test](tests/core/test_evidence.py) shows why counting both as independent confirmations would give that estimate too much weight.

[Apache License 2.0](LICENSE) · [Acknowledgements](NOTICE) · [llama.cpp license](xavier/cuda/LICENSE.llama.cpp)
