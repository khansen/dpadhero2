# Play Timing Analyzer

`analyze_play_timing.py` measures D-Pad Hero 2 cue timing from the source data.
It parses the song XM files, target XM files, `src/songtable.asm`, and
`src/targetdatatable.asm`, then models when spawned cues enter the hit zone.

The main purpose is to distinguish:

- a startup offset from the target-data pre-roll before music is unpaused
- steady-state cue alignment after the song is running
- song/target source-data mismatches such as different row counts

## Usage

Run from the repository root:

```sh
python3 tools/analyze_play_timing.py
```

Inspect Whip Man on Expert/Hard with the first cues listed:

```sh
python3 tools/analyze_play_timing.py --song whip --difficulty hard --detail 20
```

Write per-cue timing data as CSV:

```sh
python3 tools/analyze_play_timing.py --song whip --difficulty hard --csv
```

Analyze a specific scroll speed level instead of the normal one-player default
where Beginner/Normal/Expert start at speed levels 0/1/2:

```sh
python3 tools/analyze_play_timing.py --song whip --difficulty hard --speed-level 7
```

## Interpreting Output

Offsets are reported in NTSC frames relative to the cue's authored audio row:

- negative means the cue is hittable before the audio row
- positive means the cue is hittable after the audio row
- `startup` covers cues whose source row is inside the pre-roll lead window
- `steady` covers cues after normal music playback has begun

For example, Whip Man Expert should report both startup and steady-state cues
centered at `0` frames. If startup and steady-state differ by a constant number
of frames, the pre-roll timing is suspect. If steady-state drifts over time, the
song and target row timing disagree.

## Scope

This is a source-level timing model, not an emulator trace. It intentionally
does not model input, pausing, bullet time, clip mode, versus loops, or later
runtime speed bumps. Use `--speed-level` to inspect individual scroll speeds.
