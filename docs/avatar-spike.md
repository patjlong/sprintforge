# Talking avatar spike: the numbers that were actually recorded

Written 2026-11-11. This page holds only numbers that someone wrote down, with where each came from. It is not the
full comparison the Trello card "Natural looking avatar" (labels SHOULD and SPIKE) asks for.

## Recorded numbers

| Engine | Number | Where it was measured | Where the number is written |
|---|---|---|---|
| Wav2Lip | about 6 frames per second | The 8 GB laptop | The Trello card "Natural looking avatar", read on 2026-11-10: Wav2Lip "ran at about 6 fps on the 8 GB laptop" |
| MuseTalk (Professor Duke, backend id `prof_duke_mt` in `config/avatars.json`) | 24.99 frames per second, 18 of 18 self-test checks passed | The class server, by its own self-test (`controller/selftest.py`, the video_rate check) | The overnight log on Pat's laptop for 10 to 11 November 2026, courier job d211c397 |
| MuseTalk, same avatar, release 2026.11.10-4 | 25.0 frames per second, first video frame after 0.52 seconds, 18 of 18 checks passed | The class server, same self-test | The same log, "Checkpoint 1", courier job 60c35db8 |

## How to read them

- The two engines were measured on **different machines**: Wav2Lip on the laptop, MuseTalk on the class server.
  The table does not show that MuseTalk is four times faster on the same hardware.
- The self-test measures the average rate of video frames that reach the client during a short test exam. It
  cannot see or hear, so it says nothing about how natural the face looks.
- On 10 November Pat watched release 2026.11.10-3 on the server and noted the MuseTalk avatar "always moving"
  (same log, "Starting point"). That is the only recorded human look at it.

## Not measured

- The card's acceptance criteria ask for at least two candidates on the RTX 3070 laptop with the same inputs, and
  for each the delay to the first moving frame, the frames per second and the GPU memory used. No such side by side
  run is recorded in this repository.
- The other candidates on the card's shortlist were not measured.
- GPU memory use was not recorded for either engine.

## Licenses, as the files state them

- Wav2Lip: `THIRD-PARTY-NOTICES.md` records that the research project limits use to personal, research and
  non-commercial purposes.
- MuseTalk model code: the file `upstream/src/avatars/musetalk/models/LICENSE` states "MIT License", "Copyright (c)
  2024 Tencent Music Entertainment Group". The weights' terms are recorded in `deploy/ubuntu/download_manifest.json`
  and still need a human read of the model card (see `THIRD-PARTY-NOTICES.md`).

## Still owed on the card

A written recommendation for the laptop and for the class server, shown to the team.
