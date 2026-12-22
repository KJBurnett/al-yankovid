"""Pick or build a version of an archived video that fits a chat's upload limit.

The archived video keeps its full quality. When it is too big for the chat that
asked for it, a smaller copy is encoded once and stored beside it for reuse.
"""
import json
import logging
import os
import shutil
import subprocess
import uuid

import delivery_copies
import failures
import video_handler

logger = logging.getLogger("AlYankoVid.Delivery")

TARGET_FRACTION = 0.925     # aim below the limit so encoder overshoot still fits
CONTAINER_OVERHEAD = 0.98   # share of the file left for audio and video
REUSE_FRACTION = 0.8        # reuse a copy unless this limit allows a much better one
MAX_ENCODE_ATTEMPTS = 3
MIN_VIDEO_KBPS = 300        # below this, a normal clip is not worth watching
SOURCE_QUALITY_SHARE = 0.7  # ...unless the source itself is nearly that small

# (minimum video kbps, length of the frame's short side), best first.
_RESOLUTIONS = ((2500, 1080), (1100, 720), (600, 540), (0, 480))


def get_deliverable(video_path, limit_mb, url=None, on_encode=None):
    """Return the best stored file that fits limit_mb, encoding a copy if needed.

    Raises video_handler.TooLongToShrinkError when the result would look too
    poor, or VideoHandlerError when encoding fails.
    """
    if video_handler.get_file_size_mb(video_path) <= limit_mb:
        return video_path

    folder = os.path.dirname(video_path)
    target_mb = limit_mb * TARGET_FRACTION
    existing = _best_existing_copy(folder, limit_mb, target_mb)
    if existing:
        logger.info(f"Reusing stored copy {os.path.basename(existing)} for a {limit_mb:g} MB limit.")
        return existing

    media = _probe(video_path)
    plan = _plan_encode(media, target_mb)
    if on_encode:
        on_encode()

    temp_dir = os.path.join(os.getcwd(), f"temp_download_{uuid.uuid4().hex}")
    os.makedirs(temp_dir)
    try:
        encoded = _encode_to_fit(video_path, temp_dir, plan, target_mb, limit_mb)
        copy_path = os.path.join(folder, _copy_name(video_path, target_mb))
        shutil.move(encoded, copy_path)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    size_mb = video_handler.get_file_size_mb(copy_path)
    delivery_copies.record_copy(folder, {
        "file": os.path.basename(copy_path),
        "target_mb": round(target_mb, 2),
        "size_mb": round(size_mb, 2),
        "short_side": plan["short_side"],
    }, url=url)
    logger.info(f"Stored a {size_mb:.2f} MB copy ({plan['short_side']}p) beside {video_path}")
    return copy_path


def _best_existing_copy(folder, limit_mb, target_mb):
    best = None
    for entry in delivery_copies.list_copies(folder):
        path = os.path.join(folder, entry["file"])
        made_for = entry.get("target_mb")
        if not isinstance(made_for, (int, float)) or made_for < target_mb * REUSE_FRACTION:
            continue
        if not os.path.isfile(path) or video_handler.get_file_size_mb(path) > limit_mb:
            continue
        if best is None or made_for > best[0]:
            best = (made_for, path)
    return best[1] if best else None


def _copy_name(video_path, target_mb):
    suffix = f".{int(target_mb)}mb.mp4"
    stem = os.path.splitext(os.path.basename(video_path))[0]
    # Filesystems cap names at 255 bytes, and long titles can already be close to that.
    stem = stem.encode("utf-8")[:255 - len(suffix)].decode("utf-8", errors="ignore")
    return stem + suffix


def _processing_error(detail):
    return video_handler.VideoHandlerError(stage=failures.STAGE_PROCESSING,
                                           detail=failures.redact(detail)[-500:])


def _probe(path):
    try:
        result = video_handler.safe_subprocess_run([
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration:stream=codec_type,width,height,avg_frame_rate",
            "-of", "json", path,
        ], capture_output=True, check=True, encoding="utf-8")
        data = json.loads(result.stdout)
        streams = data["streams"]
        video = next(s for s in streams if s.get("codec_type") == "video")
        duration = float(data["format"]["duration"])
        short_side = min(int(video["width"]), int(video["height"]))
        if duration <= 0 or short_side <= 0:
            raise ValueError(f"duration={duration} short_side={short_side}")
    except (subprocess.CalledProcessError, StopIteration, KeyError, ValueError) as e:
        raise _processing_error(f"could not probe archived video: {e!r}") from e

    try:
        numerator, denominator = video.get("avg_frame_rate", "").split("/")
        fps = float(numerator) / float(denominator)
    except (ValueError, ZeroDivisionError):
        fps = 0
    return {
        "duration": duration,
        "short_side": short_side,
        "fps": fps,
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
        "total_kbps": os.path.getsize(path) * 8 / 1000 / duration,
    }


def _plan_encode(media, target_mb):
    """Split the size budget into bitrates and choose a resolution that suits them."""
    budget_kbps = target_mb * 1024 * 1024 * 8 / 1000 * CONTAINER_OVERHEAD / media["duration"]
    audio_kbps = 0
    if media["has_audio"]:
        audio_kbps = 96 if budget_kbps >= 800 else 64
    video_kbps = budget_kbps - audio_kbps

    floor = min(MIN_VIDEO_KBPS, media["total_kbps"] * SOURCE_QUALITY_SHARE)
    if video_kbps < floor:
        raise video_handler.TooLongToShrinkError(media["duration"], target_mb / TARGET_FRACTION)

    wanted = next(side for minimum, side in _RESOLUTIONS if video_kbps >= minimum)
    return {
        "video_kbps": video_kbps,
        "audio_kbps": audio_kbps,
        "short_side": min(wanted, media["short_side"]) // 2 * 2,
        "limit_fps": media["fps"] > 31 and video_kbps < 2500,
    }


def _encode_to_fit(source, temp_dir, plan, target_mb, limit_mb):
    video_kbps = plan["video_kbps"]
    output = os.path.join(temp_dir, "copy.mp4")
    for attempt in range(1, MAX_ENCODE_ATTEMPTS + 1):
        logger.info(f"Encoding a copy for a {limit_mb:g} MB limit: {video_kbps:.0f} kbps, "
                    f"{plan['short_side']}p (attempt {attempt}/{MAX_ENCODE_ATTEMPTS})")
        _run_two_pass(source, output, temp_dir, plan, video_kbps)
        size_mb = video_handler.get_file_size_mb(output)
        if size_mb <= limit_mb:
            return output
        logger.warning(f"Copy came out at {size_mb:.2f} MB, over the {limit_mb:g} MB limit.")
        video_kbps *= target_mb / size_mb * 0.95
    raise _processing_error(f"copy still over {limit_mb:g} MB after {MAX_ENCODE_ATTEMPTS} attempts")


def _run_two_pass(source, output, temp_dir, plan, video_kbps):
    side = plan["short_side"]
    filters = f"scale='if(gt(iw,ih),-2,{side})':'if(gt(iw,ih),{side},-2)'"
    if plan["limit_fps"]:
        filters += ",fps=30"
    base = [
        video_handler.FFMPEG_CMD, "-y", "-v", "error", "-i", source,
        "-map", "0:v:0", "-vf", filters,
        "-c:v", "libx264", "-b:v", f"{int(video_kbps)}k", "-pix_fmt", "yuv420p",
        "-passlogfile", os.path.join(temp_dir, "ffmpeg2pass"),
    ]
    audio = ["-an"]
    if plan["audio_kbps"]:
        audio = ["-map", "0:a:0", "-c:a", "aac", "-b:a", f"{plan['audio_kbps']}k", "-ac", "2", "-ar", "48000"]
    null_device = "NUL" if os.name == "nt" else "/dev/null"
    for command in (
        base + ["-pass", "1", "-an", "-f", "mp4", null_device],
        base + ["-pass", "2", *audio, "-movflags", "+faststart", output],
    ):
        result = video_handler.safe_subprocess_run(command, capture_output=True, encoding="utf-8")
        if result.returncode != 0:
            raise _processing_error(f"ffmpeg exit {result.returncode}: {result.stderr}")
