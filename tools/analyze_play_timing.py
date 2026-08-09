#!/usr/bin/env python3
"""Analyze D-Pad Hero 2 play-mode target timing from source data.

The normal one-player game starts target data before unpausing music. This
tool models that startup pre-roll and reports where each cue's hit window
falls relative to the XM row that authored the cue.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import re
import statistics
import struct
import sys
from pathlib import Path
from typing import Iterable


DIFFICULTIES = ("beginner", "normal", "expert")
DIFFICULTY_ALIASES = {
    "easy": "beginner",
    "hard": "expert",
}

ROCKER_NAMES = (
    "LED MAN",
    "LOVE MAN",
    "WHIP MAN",
    "FREE MAN",
    "DETH MAN",
    "LIFE MAN",
)

LANE_NAMES = ("LEFT", "RIGHT", "SELECT", "B", "A")
TARGET_CHANNEL_BASE = 5
SPAWN_Y = 48
NTSC_FPS = 60.0988

# Tables from src/game.asm.
HIT_EXTENT = (14, 16, 18, 21, 24, 28, 32, 34)
HIT_START_Y = (197, 196, 195, 194, 192, 190, 188, 186)
SPEED_Y = (
    (1, 0x00),
    (1, 0x80),
    (2, 0x00),
    (2, 0x80),
    (3, 0x00),
    (3, 0x80),
    (4, 0x00),
    (4, 0x80),
)


@dataclasses.dataclass(frozen=True)
class PatternSlot:
    note: int
    instrument: int
    volume: int
    effect_type: int
    effect_param: int


@dataclasses.dataclass(frozen=True)
class Pattern:
    row_count: int
    slots: tuple[PatternSlot, ...]


@dataclasses.dataclass(frozen=True)
class XmModule:
    path: Path
    song_length: int
    channel_count: int
    pattern_count: int
    default_tempo: int
    default_bpm: int
    order: tuple[int, ...]
    patterns: tuple[Pattern, ...]

    @property
    def row_frames(self) -> int:
        # xm2btn writes default_tempo + 1, matching sequencer speed adjustment.
        return self.default_tempo + 1

    @property
    def total_order_rows(self) -> int:
        return sum(self.patterns[self.order[i]].row_count for i in range(self.song_length))


@dataclasses.dataclass(frozen=True)
class SongEntry:
    index: int
    name: str
    song_id: int
    song_stem: str
    target_stem: str
    delay_rows_by_speed: tuple[int, ...]


@dataclasses.dataclass(frozen=True)
class Cue:
    source_row: int
    order: int
    pattern: int
    pattern_row: int
    lanes: tuple[int, ...]


@dataclasses.dataclass(frozen=True)
class CueTiming:
    cue: Cue
    spawn_frame: int
    audio_frame: int
    lead_frames: int
    hit_first_offset: int
    hit_last_offset: int

    @property
    def hit_center_offset(self) -> float:
        return (self.hit_first_offset + self.hit_last_offset) / 2


def read_u16(data: bytes, offset: int) -> int:
    return struct.unpack_from("<H", data, offset)[0]


def read_u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def read_xm(path: Path) -> XmModule:
    data = path.read_bytes()
    if data[:17] != b"Extended Module: ":
        raise ValueError(f"{path}: not an XM file")

    header_size = read_u32(data, 60)
    song_length = read_u16(data, 64)
    channel_count = read_u16(data, 68)
    pattern_count = read_u16(data, 70)
    default_tempo = read_u16(data, 76)
    default_bpm = read_u16(data, 78)
    order = tuple(data[80 : 80 + 256])

    offset = 60 + header_size
    patterns: list[Pattern] = []
    for pattern_index in range(pattern_count):
        header_length = read_u32(data, offset)
        offset += 4
        packing_type = data[offset]
        offset += 1
        if packing_type != 0:
            raise ValueError(f"{path}: unsupported pattern packing type {packing_type}")

        row_count = read_u16(data, offset)
        packed_size = read_u16(data, offset + 2)
        offset += 4
        offset += header_length - 9

        pattern_end = offset + packed_size
        slots: list[PatternSlot] = []
        if packed_size:
            for _row in range(row_count):
                for _channel in range(channel_count):
                    pattern_byte = data[offset]
                    offset += 1
                    note = instrument = volume = effect_type = effect_param = 0
                    if pattern_byte & 0x80:
                        if pattern_byte & 0x01:
                            note = data[offset]
                            offset += 1
                        if pattern_byte & 0x02:
                            instrument = data[offset]
                            offset += 1
                        if pattern_byte & 0x04:
                            volume = data[offset]
                            offset += 1
                        if pattern_byte & 0x08:
                            effect_type = data[offset]
                            offset += 1
                        if pattern_byte & 0x10:
                            effect_param = data[offset]
                            offset += 1
                    else:
                        note = pattern_byte
                        instrument = data[offset]
                        volume = data[offset + 1]
                        effect_type = data[offset + 2]
                        effect_param = data[offset + 3]
                        offset += 4

                    # Match tools/xm2btn/xm.c's arpeggio normalization.
                    if effect_type == 0 and effect_param != 0:
                        effect_type = 5
                    slots.append(PatternSlot(note, instrument, volume, effect_type, effect_param))

            if offset != pattern_end:
                raise ValueError(
                    f"{path}: pattern {pattern_index} ended at {offset}, expected {pattern_end}"
                )
        else:
            slots = [PatternSlot(0, 0, 0, 0, 0)] * (row_count * channel_count)

        patterns.append(Pattern(row_count, tuple(slots)))

    return XmModule(
        path=path,
        song_length=song_length,
        channel_count=channel_count,
        pattern_count=pattern_count,
        default_tempo=default_tempo,
        default_bpm=default_bpm,
        order=order,
        patterns=tuple(patterns),
    )


def parse_song_table(path: Path) -> dict[int, str]:
    stems: dict[int, str] = {}
    in_table = False
    index = 0
    for raw_line in path.read_text().splitlines():
        line = raw_line.split(";", 1)[0].strip()
        if line == "song_table:":
            in_table = True
            continue
        if not in_table:
            continue
        if not line or line == ".end":
            continue
        match = re.match(r"\.dw\s+([A-Za-z0-9_]+)_song\b", line)
        if match:
            stems[index] = match.group(1)
            index += 1
    return stems


def parse_target_data_table(root: Path) -> list[SongEntry]:
    song_stems = parse_song_table(root / "src" / "songtable.asm")
    entries: list[SongEntry] = []

    table_path = root / "src" / "targetdatatable.asm"
    for raw_line in table_path.read_text().splitlines():
        line = raw_line.split(";", 1)[0].strip()
        if not line.startswith(".db "):
            continue

        db_part, _, dw_part = line.partition(":")
        numbers = [int(n.strip(), 0) for n in db_part.removeprefix(".db").split(",")]
        if len(numbers) != 10 or not dw_part:
            continue

        pointer_match = re.search(r"\.dw\s+([A-Za-z0-9_]+)_easy\b", dw_part)
        if not pointer_match:
            continue

        index = len(entries)
        song_id = numbers[1]
        try:
            song_stem = song_stems[song_id]
        except KeyError as exc:
            raise ValueError(f"{table_path}: song id {song_id} not found in song_table") from exc

        entries.append(
            SongEntry(
                index=index,
                name=ROCKER_NAMES[index] if index < len(ROCKER_NAMES) else f"song {index}",
                song_id=song_id,
                song_stem=song_stem,
                target_stem=pointer_match.group(1),
                delay_rows_by_speed=tuple(numbers[2:]),
            )
        )

    if not entries:
        raise ValueError(f"{table_path}: no target_data_table entries found")
    return entries


def lane_indexes_for_note(note: int) -> tuple[int, ...]:
    if note == 0:
        return ()
    note_class = (note - 1) % 12
    lanes_by_note = (
        (0,),
        (0, 3),
        (1,),
        (0, 4),
        (2,),
        (3,),
        (1, 3),
        (4,),
        (1, 4),
        (3, 4),
        (3, 4),
        (3, 4),
    )
    return lanes_by_note[note_class]


def collect_cues(xm: XmModule, difficulty: int) -> list[Cue]:
    channel = TARGET_CHANNEL_BASE + difficulty
    if channel >= xm.channel_count:
        raise ValueError(
            f"{xm.path}: expected target channel {channel}, but file has {xm.channel_count} channels"
        )

    cues: list[Cue] = []
    source_row = 0
    for order_index in range(xm.song_length):
        pattern_index = xm.order[order_index]
        pattern = xm.patterns[pattern_index]
        for pattern_row in range(pattern.row_count):
            slot = pattern.slots[pattern_row * xm.channel_count + channel]
            lanes = lane_indexes_for_note(slot.note)
            if lanes:
                cues.append(Cue(source_row, order_index, pattern_index, pattern_row, lanes))
            source_row += 1
    return cues


def collect_speed_events(xm: XmModule) -> list[tuple[int, int, int, int, int]]:
    events: list[tuple[int, int, int, int, int]] = []
    source_row = 0
    for order_index in range(xm.song_length):
        pattern_index = xm.order[order_index]
        pattern = xm.patterns[pattern_index]
        for pattern_row in range(pattern.row_count):
            for channel in range(xm.channel_count):
                slot = pattern.slots[pattern_row * xm.channel_count + channel]
                if slot.effect_type == 0x0F:
                    events.append((source_row, order_index, pattern_row, channel, slot.effect_param))
            source_row += 1
    return events


def hit_window_offsets(speed_level: int, lead_frames: int) -> tuple[int, int]:
    hit_start = HIT_START_Y[speed_level]
    hit_end = hit_start + HIT_EXTENT[speed_level]
    speed_int, speed_frac = SPEED_Y[speed_level]

    pos_y = SPAWN_Y
    frac_y = 0
    offsets: list[int] = []
    for moves in range(1, 256):
        frac_y += speed_frac
        carry = frac_y >> 8
        frac_y &= 0xFF
        pos_y += speed_int + carry

        # process_active_targets() tests after moving. Offset 0 is the spawn frame.
        frame_offset = (moves - 1) - lead_frames
        if hit_start <= pos_y < hit_end:
            offsets.append(frame_offset)
        if pos_y >= hit_end + 8:
            break

    if not offsets:
        raise ValueError(f"speed level {speed_level}: target never entered hit window")
    return min(offsets), max(offsets)


def analyze_cues(
    cues: Iterable[Cue],
    *,
    song_row_frames: int,
    target_row_frames: int,
    delay_rows: int,
    speed_level: int,
) -> list[CueTiming]:
    # The pre-roll now waits one full target-data row after the final simulated
    # row before the first real music row can be processed by update_sound().
    audio_row0_frame = (delay_rows + 1) * target_row_frames
    timings: list[CueTiming] = []
    for cue in cues:
        if cue.source_row < delay_rows:
            spawn_frame = (cue.source_row + 1) * target_row_frames
        else:
            spawn_frame = audio_row0_frame + (cue.source_row - delay_rows) * song_row_frames
        audio_frame = audio_row0_frame + cue.source_row * song_row_frames
        lead_frames = audio_frame - spawn_frame
        hit_first, hit_last = hit_window_offsets(speed_level, lead_frames)
        timings.append(CueTiming(cue, spawn_frame, audio_frame, lead_frames, hit_first, hit_last))
    return timings


def select_songs(entries: list[SongEntry], selector: str) -> list[SongEntry]:
    if selector == "all":
        return entries

    normalized = selector.lower().replace(" ", "").replace("_", "").replace("-", "")
    matches = []
    for entry in entries:
        names = (
            str(entry.index),
            entry.name.lower().replace(" ", ""),
            entry.song_stem.lower(),
            entry.target_stem.lower(),
        )
        if normalized in names or any(name.startswith(normalized) for name in names):
            matches.append(entry)
    if not matches:
        valid = ", ".join(f"{entry.index}:{entry.name}" for entry in entries)
        raise ValueError(f"unknown song {selector!r}; valid songs: all, {valid}")
    if len(matches) > 1:
        valid = ", ".join(f"{entry.index}:{entry.name}" for entry in matches)
        raise ValueError(f"ambiguous song {selector!r}; matched: {valid}")
    return matches


def select_difficulties(selector: str) -> list[int]:
    if selector == "all":
        return list(range(len(DIFFICULTIES)))
    normalized = DIFFICULTY_ALIASES.get(selector.lower(), selector.lower())
    if normalized not in DIFFICULTIES:
        raise ValueError("difficulty must be one of: all, beginner/easy, normal, expert/hard")
    return [DIFFICULTIES.index(normalized)]


def lanes_text(lanes: Iterable[int]) -> str:
    return "+".join(LANE_NAMES[lane] for lane in lanes)


def format_offset_range(first: int, last: int) -> str:
    return f"{first:+d}..{last:+d}"


def ms(frames: float) -> float:
    return frames * 1000 / NTSC_FPS


def print_summary(rows: list[dict[str, object]]) -> None:
    print("Offsets are hit-window frames relative to the cue's authored audio row.")
    print("Negative means early; positive means late. NTSC frame ~= 16.64 ms.")
    print()
    header = (
        f"{'song':8} {'diff':8} {'spd':>3} {'rowf':>4} {'delay':>5} "
        f"{'cues':>5} {'startup':>7} {'steady':>7} {'startup center':>14} {'steady center':>13} notes"
    )
    print(header)
    print("-" * len(header))
    for row in rows:
        notes = row["notes"]
        print(
            f"{row['song']:8} {row['difficulty']:8} {row['speed_level']:>3} "
            f"{row['row_frames']:>4} {row['delay_rows']:>5} {row['cue_count']:>5} "
            f"{row['startup_range']:>7} {row['steady_range']:>7} "
            f"{row['startup_center']:>7.1f}f/{row['startup_center_ms']:>5.0f}ms "
            f"{row['steady_center']:>7.1f}f/{row['steady_center_ms']:>5.0f}ms "
            f"{notes}"
        )


def write_csv(rows: list[CueTiming], fp) -> None:
    writer = csv.writer(fp)
    writer.writerow(
        (
            "song",
            "difficulty",
            "speed_level",
            "source_row",
            "order",
            "pattern",
            "pattern_row",
            "lanes",
            "spawn_frame",
            "audio_frame",
            "lead_frames",
            "hit_first_offset",
            "hit_last_offset",
            "hit_center_offset",
            "hit_center_ms",
        )
    )
    for timing in rows:
        writer.writerow(
            (
                getattr(timing, "song_name"),
                getattr(timing, "difficulty_name"),
                getattr(timing, "speed_level"),
                timing.cue.source_row,
                timing.cue.order,
                timing.cue.pattern,
                timing.cue.pattern_row,
                lanes_text(timing.cue.lanes),
                timing.spawn_frame,
                timing.audio_frame,
                timing.lead_frames,
                timing.hit_first_offset,
                timing.hit_last_offset,
                f"{timing.hit_center_offset:.1f}",
                f"{ms(timing.hit_center_offset):.1f}",
            )
        )


def annotate_timing(timing: CueTiming, song: str, difficulty: str, speed_level: int) -> CueTiming:
    # Avoid carrying a separate wrapper solely for CSV/detail printing.
    object.__setattr__(timing, "song_name", song)
    object.__setattr__(timing, "difficulty_name", difficulty)
    object.__setattr__(timing, "speed_level", speed_level)
    return timing


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="repository root (default: inferred from this script)",
    )
    parser.add_argument(
        "--song",
        default="all",
        help="song index/name/stem, e.g. all, whip, 'WHIP MAN', ripepray, 2",
    )
    parser.add_argument(
        "--difficulty",
        default="all",
        help="all, beginner/easy, normal, expert/hard",
    )
    parser.add_argument(
        "--speed-level",
        type=int,
        help="override scroll speed level; default is selected difficulty in one-player play mode",
    )
    parser.add_argument(
        "--detail",
        type=int,
        default=0,
        metavar="N",
        help="print the first N cue timings for each selected song/difficulty",
    )
    parser.add_argument(
        "--csv",
        action="store_true",
        help="write per-cue CSV instead of the summary table",
    )
    return parser


def main(argv: list[str]) -> int:
    args = build_arg_parser().parse_args(argv)
    root = args.root.resolve()
    entries = select_songs(parse_target_data_table(root), args.song)
    difficulty_indexes = select_difficulties(args.difficulty)
    if args.speed_level is not None and not 0 <= args.speed_level < len(SPEED_Y):
        raise ValueError("--speed-level must be in range 0..7")

    summary_rows: list[dict[str, object]] = []
    csv_rows: list[CueTiming] = []

    for entry in entries:
        song_xm = read_xm(root / "src" / "songs" / f"{entry.song_stem}.xm")
        target_xm = read_xm(root / "src" / "targetdata" / f"{entry.target_stem}.xm")

        for difficulty in difficulty_indexes:
            difficulty_name = DIFFICULTIES[difficulty]
            speed_level = args.speed_level if args.speed_level is not None else difficulty
            delay_rows = entry.delay_rows_by_speed[speed_level]
            row_frames = song_xm.row_frames
            cues = collect_cues(target_xm, difficulty)
            timings = analyze_cues(
                cues,
                song_row_frames=song_xm.row_frames,
                target_row_frames=target_xm.row_frames,
                delay_rows=delay_rows,
                speed_level=speed_level,
            )

            for timing in timings:
                annotate_timing(timing, entry.name, difficulty_name, speed_level)
            csv_rows.extend(timings)

            startup = [timing for timing in timings if timing.cue.source_row < delay_rows]
            steady = [timing for timing in timings if timing.cue.source_row >= delay_rows]
            startup_centers = [timing.hit_center_offset for timing in startup]
            steady_centers = [timing.hit_center_offset for timing in steady]

            notes: list[str] = []
            if song_xm.row_frames != target_xm.row_frames:
                notes.append(f"tempo mismatch song={song_xm.row_frames} target={target_xm.row_frames}")
            song_speed_events = collect_speed_events(song_xm)
            if song_speed_events:
                notes.append(f"{len(song_speed_events)} song Fxx events; constant-speed model")
            if target_xm.total_order_rows != song_xm.total_order_rows:
                notes.append(f"rows song/target={song_xm.total_order_rows}/{target_xm.total_order_rows}")

            summary_rows.append(
                {
                    "song": entry.name.split()[0],
                    "difficulty": difficulty_name,
                    "speed_level": speed_level,
                    "row_frames": row_frames,
                    "delay_rows": delay_rows,
                    "cue_count": len(timings),
                    "startup_range": (
                        format_offset_range(
                            min(t.hit_first_offset for t in startup),
                            max(t.hit_last_offset for t in startup),
                        )
                        if startup
                        else "n/a"
                    ),
                    "steady_range": (
                        format_offset_range(
                            min(t.hit_first_offset for t in steady),
                            max(t.hit_last_offset for t in steady),
                        )
                        if steady
                        else "n/a"
                    ),
                    "startup_center": statistics.mean(startup_centers) if startup_centers else 0.0,
                    "startup_center_ms": ms(statistics.mean(startup_centers))
                    if startup_centers
                    else 0.0,
                    "steady_center": statistics.mean(steady_centers) if steady_centers else 0.0,
                    "steady_center_ms": ms(statistics.mean(steady_centers))
                    if steady_centers
                    else 0.0,
                    "notes": "; ".join(notes),
                }
            )

            if args.detail and not args.csv:
                print(f"\n{entry.name} {difficulty_name} speed={speed_level}")
                print(
                    "source_row order pattern row lanes       spawn audio lead hit_window center"
                )
                for timing in timings[: args.detail]:
                    print(
                        f"{timing.cue.source_row:10d} {timing.cue.order:5d} "
                        f"{timing.cue.pattern:7d} {timing.cue.pattern_row:3d} "
                        f"{lanes_text(timing.cue.lanes):10s} {timing.spawn_frame:5d} "
                        f"{timing.audio_frame:5d} {timing.lead_frames:4d} "
                        f"{format_offset_range(timing.hit_first_offset, timing.hit_last_offset):>9} "
                        f"{timing.hit_center_offset:+5.1f}f/{ms(timing.hit_center_offset):+6.1f}ms"
                    )

    if args.csv:
        write_csv(csv_rows, sys.stdout)
    elif not args.detail:
        print_summary(summary_rows)
    else:
        print()
        print_summary(summary_rows)

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except BrokenPipeError:
        raise SystemExit(1)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
