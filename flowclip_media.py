"""Read local MP4 container and video-track metadata."""

from pathlib import Path
import struct

from flowclip_run import fingerprint


def boxes(stream, start, end):
    offset = start
    while offset < end:
        stream.seek(offset)
        header = stream.read(min(8, end - offset))
        if len(header) != 8:
            raise ValueError("Incomplete MP4 box header.")
        size, kind = struct.unpack(">I4s", header)
        header_size = 8
        if size == 1:
            extended = stream.read(8)
            if len(extended) != 8:
                raise ValueError("Incomplete extended MP4 box header.")
            size = int.from_bytes(extended, "big")
            header_size = 16
        elif size == 0:
            size = end - offset
        if not header_size <= size <= end - offset:
            raise ValueError("Incomplete or invalid MP4 box.")
        yield kind, offset + header_size, offset + size
        offset += size


def child_boxes(stream, box):
    return {kind: (start, end) for kind, start, end in boxes(stream, *box)}


def read_box(stream, box, limit):
    start, end = box
    stream.seek(start)
    return stream.read(min(end - start, limit))


def verify_mp4(path, *, resolution, ratio, seconds):
    path = Path(path)
    with path.open("rb") as stream:
        stream.seek(0, 2)
        size = stream.tell()
        top = list(boxes(stream, 0, size))
        if not any(kind == b"ftyp" and stop - start >= 8 for kind, start, stop in top):
            raise ValueError("MP4 format information is missing.")
        if not any(kind == b"mdat" and stop > start for kind, start, stop in top):
            raise ValueError("MP4 media data is missing.")
        for kind, start, end in top:
            if kind != b"moov":
                continue
            for track_kind, track_start, track_end in boxes(stream, start, end):
                if track_kind != b"trak":
                    continue
                track = child_boxes(stream, (track_start, track_end))
                if b"mdia" not in track or b"tkhd" not in track:
                    continue
                metadata = child_boxes(stream, track[b"mdia"])
                if not {b"hdlr", b"mdhd", b"minf"} <= metadata.keys():
                    continue
                handler = read_box(stream, metadata[b"hdlr"], 12)
                if handler[8:12] != b"vide":
                    continue
                media = child_boxes(stream, metadata[b"minf"])
                table = child_boxes(stream, media[b"stbl"]) if b"stbl" in media else {}
                descriptions = read_box(stream, table[b"stsd"], 8) if b"stsd" in table else b""
                if len(descriptions) != 8 or int.from_bytes(descriptions[4:], "big") == 0:
                    raise ValueError("Video sample description is missing.")
                header = read_box(stream, track[b"tkhd"], 96)
                timing = read_box(stream, metadata[b"mdhd"], 32)
                if not header or not timing or header[0] not in (0, 1) or timing[0] not in (0, 1):
                    raise ValueError("Unknown video metadata version.")
                dimensions = 88 if header[0] else 76
                if len(header) < dimensions + 8 or len(timing) < (32 if timing[0] else 20):
                    raise ValueError("Incomplete video metadata.")
                width, height = (value / 65536 for value in struct.unpack_from(">II", header, dimensions))
                scale, length = struct.unpack_from(">IQ" if timing[0] else ">II", timing, 20 if timing[0] else 12)
                if not scale or min(width, height) != int(resolution.removesuffix("p")):
                    raise ValueError("Saved video resolution does not match the job.")
                a, b = map(int, ratio.split(":"))
                if abs(width * b - height * a) > max(a, b) * 2:
                    raise ValueError("Saved video aspect ratio does not match the job.")
                duration = length / scale
                if abs(duration - seconds) > 0.25:
                    raise ValueError("Saved video duration does not match the job.")
                return {"bytes": size, "width": int(width), "height": int(height),
                        "duration_seconds": duration, "sha256": fingerprint(path)}
    raise ValueError("MP4 has no readable video track.")
