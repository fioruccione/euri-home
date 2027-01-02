# Voice latency: removing repeated prompt reads

On 2 January 2027 we measured where Euri loses time between the end of a spoken question and the first spoken sentence. Much of the avoidable wait came from Gemma reading the same prompt again, because the early read did not match the request that followed.

## What was wrong

| Cause | Fix |
|---|---|
| The early read kept the last 24 messages, the request up to 32 | Both trim history the same way |
| A new conversation moved to another llama-server slot | It stays where the rules and home state were read |
| The request drops outdated "I have no data" exchanges, the early read kept them | Both drop them |
| A question could start between two early reads and take the wrong slot | It waits for the reads of its own conversation, 15 seconds at most in total |
| A home-state read could start after the answer had begun | It gives up |
| Two new conversations share the same rules and cancelled each other's reads | Each conversation has a random name |

The rules that compose the prompt are unchanged. Early reads need `EURI_DUE_PASSI=1`, always together with `--ctx-checkpoints 3` or another low cap in llama-server.

## Results

Seconds from the end of recording to the first sentence of audio reaching a local client. Jetson AGX Xavier 32 GB, Gemma 4 26B-A4B, two slots, invented home, synthetic speech.

| Case | Before, median | After, median | Turns before / after | Version measured |
|---|---:|---:|---:|---|
| New conversation | 6.9 | 4.1 | 6 / 12 | all fixes |
| Two people at once | 11.4 | 8.9 | 16 / 32 | all fixes |
| One person, 19 questions in a row | 5.2 | 4.3 | 57 / 57 | first four fixes |
| Questions 14 to 19 of that conversation | 10.6 | 5.0 | 18 / 18 | first four fixes |

**One target was missed.** We had asked for a 10% lower 90th percentile in the one-person conversation. It fell by 8%, from 11.7 to 10.7 seconds. Energy and gas summaries set that figure: they carry 1,200 to 2,300 new tokens and still take about 10 seconds.

## Limits

- Phone, Wi-Fi, browser audio conversion and loudspeaker are not included.
- Spoken questions lasted about 2.3 seconds. Longer ones take longer to transcribe.
- The long conversation was not measured again after the last two fixes.
- Each long run was done once. Differences of a few tenths of a second may be chance.
- Raising the checkpoint cap from 3 to 6 cut tokens read by 36% and used about 1.3 GB more memory, with little change in the wait. We kept 3.
