import json
import os
import shutil
import subprocess

import pytest

import delivery
import delivery_copies
import video_handler

MB = 1024 * 1024
MEDIA = {"duration": 60, "short_side": 1080, "fps": 30, "has_audio": True, "total_kbps": 8000}


@pytest.fixture
def archive(tmp_path, monkeypatch):
    """An archive entry in the layout used before copies existed, with encoding faked."""
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "archive" / "user" / "2026-01-01-00-00-00"
    folder.mkdir(parents=True)
    video = folder / "clip.mp4"
    video.write_bytes(b"v" * (4 * MB))
    (folder / "metadata.json").write_text(json.dumps({"original_url": "http://x", "title": "T"}))
    encodes = []

    def fake_two_pass(source, output, temp_dir, plan, video_kbps):
        encodes.append(video_kbps)
        with open(output, "wb") as f:
            f.write(b"c" * MB)

    monkeypatch.setattr(delivery, "_probe", lambda path: dict(MEDIA, duration=6))
    monkeypatch.setattr(delivery, "_run_two_pass", fake_two_pass)
    return video, encodes


def test_old_archive_gets_a_copy_and_keeps_its_original(archive):
    video, encodes = archive
    copy = delivery.get_deliverable(str(video), 2)

    assert os.path.basename(copy) == "clip.1mb.mp4"
    assert video.read_bytes() == b"v" * (4 * MB)
    metadata = json.loads((video.parent / "metadata.json").read_text())
    assert metadata["title"] == "T"
    assert [c["file"] for c in metadata["delivery_copies"]] == ["clip.1mb.mp4"]

    assert delivery.get_deliverable(str(video), 2) == copy
    assert len(encodes) == 1


def test_video_that_fits_is_sent_as_is(archive):
    video, encodes = archive
    assert delivery.get_deliverable(str(video), 5) == str(video)
    assert encodes == []


def test_much_higher_limit_gets_its_own_copy(archive):
    video, encodes = archive
    small = delivery.get_deliverable(str(video), 1.2)
    larger = delivery.get_deliverable(str(video), 3)
    assert small != larger
    assert len(encodes) == 2


def test_oversized_encode_is_retried_at_a_lower_bitrate(archive, monkeypatch):
    video, _ = archive
    sizes, bitrates = [3 * MB, MB], []

    def fake_two_pass(source, output, temp_dir, plan, video_kbps):
        bitrates.append(video_kbps)
        with open(output, "wb") as f:
            f.write(b"c" * sizes.pop(0))

    monkeypatch.setattr(delivery, "_run_two_pass", fake_two_pass)
    delivery.get_deliverable(str(video), 2)
    assert bitrates[1] < bitrates[0]


def test_failed_encode_leaves_nothing_behind(archive, monkeypatch):
    video, _ = archive

    def fail(*args):
        raise delivery._processing_error("boom")

    monkeypatch.setattr(delivery, "_run_two_pass", fail)
    with pytest.raises(video_handler.VideoHandlerError):
        delivery.get_deliverable(str(video), 2)
    assert sorted(p.name for p in video.parent.iterdir()) == ["clip.mp4", "metadata.json"]
    assert not list(video.parents[3].glob("temp_download_*"))


def test_long_video_is_refused_but_low_bitrate_source_is_not():
    with pytest.raises(video_handler.TooLongToShrinkError) as error:
        delivery._plan_encode(dict(MEDIA, duration=1200), 18.5)
    assert "20 minutes" in error.value.chat_message("Discord")

    plan = delivery._plan_encode(dict(MEDIA, duration=1200, total_kbps=80), 18.5)
    assert plan["video_kbps"] < delivery.MIN_VIDEO_KBPS


def test_copy_name_stays_within_filesystem_limit():
    name = delivery._copy_name("/a/" + "é" * 125 + ".mp4", 18.5)
    assert len(name.encode("utf-8")) <= 255
    assert name.endswith(".18mb.mp4")


def test_unreadable_metadata_is_not_overwritten(archive):
    video, _ = archive
    metadata = video.parent / "metadata.json"
    metadata.write_text("{broken")
    assert os.path.exists(delivery.get_deliverable(str(video), 2))
    assert metadata.read_text() == "{broken"


def test_metadata_cannot_point_outside_its_folder(tmp_path):
    (tmp_path / "metadata.json").write_text(json.dumps({"delivery_copies": [{"file": "../other.mp4"}]}))
    assert delivery_copies.list_copies(str(tmp_path)) == []


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg not installed")
def test_real_portrait_encode_fits_and_keeps_its_shape(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    video = tmp_path / "clip.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=720x1280:rate=30:duration=4",
        "-f", "lavfi", "-i", "sine=duration=4", "-c:v", "libx264", "-preset", "ultrafast",
        "-b:v", "8M", "-minrate", "8M", "-maxrate", "8M", "-bufsize", "8M",
        "-x264-params", "nal-hrd=cbr", "-c:a", "aac", str(video),
    ], check=True)
    limit = 0.6
    assert video_handler.get_file_size_mb(str(video)) > limit

    copy = delivery.get_deliverable(str(video), limit)
    assert video_handler.get_file_size_mb(copy) <= limit
    streams = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height", "-of", "json", copy],
        check=True, capture_output=True, text=True).stdout)["streams"]
    size = next(s for s in streams if s["codec_type"] == "video")
    assert size["height"] / size["width"] == pytest.approx(16 / 9, abs=0.02)
    assert any(s["codec_type"] == "audio" for s in streams)
