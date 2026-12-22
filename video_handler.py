import os
import subprocess
import json
import re
import datetime
import shutil
import sys
import logging
import time
from shutil import which
from config import ARCHIVE_ROOT, MAX_SIZE_MB, UPLOAD_LIMIT_MB
import failures

class FileTooLargeError(Exception):
    """Raised when the final file size exceeds the upload limit."""
    pass

class TooLongToShrinkError(FileTooLargeError):
    """Raised when fitting the upload limit would make the video too poor to watch."""
    def __init__(self, duration_seconds, limit_mb):
        self.minutes = duration_seconds / 60
        self.limit_mb = limit_mb
        super().__init__(f"{self.minutes:.1f} min video is too long to look decent under {limit_mb:g} MB")

    def chat_message(self, service_name):
        return (f"I yanked it and archived the full version, but it's {self.minutes:.0f} minutes long. "
                f"Squeezed under {service_name}'s {self.limit_mb:g} MB limit, it'd look like it was filmed "
                "through an accordion. 🪗 So I'm not sending that one here.")

def safe_subprocess_run(command, **kwargs):
    """Wrapper for subprocess.run that handles encoding safely."""
    # Force text=True if encoding is specified, unless explicitly set otherwise
    if 'encoding' in kwargs:
        kwargs['text'] = True
        # Always use replace to avoid crashes on weird chars (emojis, etc)
        kwargs['errors'] = 'replace'
    
    # If text/universal_newlines is True but no encoding, default to utf-8 generally for this app, 
    # but let's stick to what was passed or default. 
    # If the user didn't pass encoding but passed text=True, Python defaults to locale encoding.
    # We want to be robust. 
    if kwargs.get('text') or kwargs.get('universal_newlines'):
        if 'encoding' not in kwargs:
            kwargs['encoding'] = 'utf-8'
        kwargs['errors'] = 'replace'
            
    return subprocess.run(command, **kwargs)

class VideoHandlerError(Exception):
    """Base class for video handler errors.

    stage and category come from failures.py. The message (str(e)) is the
    chat-safe reply; detail is the redacted underlying error for logs.
    """
    def __init__(self, message=None, stage=None, category=failures.UNKNOWN, detail=None):
        self.stage = stage
        self.category = category
        self.detail = detail
        super().__init__(message or failures.chat_message(stage, category))

class UnsupportedURLError(VideoHandlerError):
    """Raised when the URL is not supported by yt-dlp."""
    def __init__(self, message=None, stage=failures.STAGE_METADATA, detail=None):
        super().__init__(message, stage=stage, category=failures.UNSUPPORTED_URL, detail=detail)

class DownloadError(VideoHandlerError):
    """Raised when fetching metadata or media fails."""
    pass

def _ytdlp_failure(stage, e):
    """Log a failed yt-dlp call and build the matching exception."""
    stderr = e.stderr or ""
    category = failures.classify(stderr)
    detail = failures.summarize(stderr)
    logger.error(f"yt-dlp {stage} step failed (exit {e.returncode}, reason={category}): {detail}")
    for line in failures.error_lines(stderr)[:20]:
        logger.info(f"yt-dlp stderr: {failures.redact(line)[:500]}")
    if category == failures.UNSUPPORTED_URL:
        return UnsupportedURLError(stage=stage, detail=detail)
    return DownloadError(stage=stage, category=category, detail=detail)

# Configuration
YT_DLP_CMD = None
FFMPEG_CMD = 'ffmpeg'
AUDIO_BITRATE_KBPS = 192
RETRY_DELAY_SECONDS = 5  # wait before the automatic second try of a failed download

logger = logging.getLogger("AlYankoVid.VideoHandler")

# Ordered fallback strategy for yt-dlp format selection.
# Start with explicit audio+video pairings to avoid silent outputs.
# TikTok (and some other platforms) serve combined streams only — no separate
# video+audio tracks — so selectors that require merging will fail with
# "Requested format is not available". The plain 'best' selector at the end
# handles those cases since it accepts any available combined format.
FORMAT_SELECTORS = [
    'bestvideo+bestaudio',
    'best[acodec!=none]',
    'bestvideo*+bestaudio*',
    'bestvideo*+bestaudio*/best*[acodec!=none]/best',
    'best',
]

def resolve_ytdlp_cmd():
    """Find a runnable yt-dlp command across local venvs, PATH, or module execution."""
    global YT_DLP_CMD
    candidates = [
        [os.path.join(sys.prefix, 'Scripts', 'yt-dlp.exe')],
        [os.path.join(sys.prefix, 'bin', 'yt-dlp')],
        ['yt-dlp'],
        [sys.executable, '-m', 'yt_dlp'],
    ]

    for candidate in candidates:
        executable = candidate[0]
        if os.path.sep in executable and not os.path.exists(executable):
            continue
        if executable == 'yt-dlp' and which('yt-dlp') is None:
            continue
        try:
            safe_subprocess_run(candidate + ['--version'], capture_output=True, check=True, encoding='utf-8')
            YT_DLP_CMD = candidate
            return candidate
        except Exception:
            continue

    YT_DLP_CMD = None
    raise RuntimeError("Missing required dependency: yt-dlp")

def check_dependencies():
    """Checks if required tools are installed."""
    missing = []
    
    # Check yt-dlp
    try:
        resolve_ytdlp_cmd()
    except Exception:
        missing.append("yt-dlp")
            
    # Check ffmpeg
    try:
        safe_subprocess_run([FFMPEG_CMD, '-version'], capture_output=True, check=True, encoding='utf-8')
    except:
        missing.append("ffmpeg")
        
    if missing:
        raise RuntimeError(f"Missing required dependencies: {', '.join(missing)}")
    
    logger.info("Dependencies verified: yt-dlp, ffmpeg")

def clean_filename(title):
    return re.sub(r'[\\/*?:"<>|]', "", title)

def get_video_info(url):
    """Retrieves video metadata using yt-dlp."""
    try:
        command = resolve_ytdlp_cmd() + ['-J', url]
        result = safe_subprocess_run(command, capture_output=True, text=True, check=True, encoding='utf-8')
        return json.loads(result.stdout)
    except subprocess.CalledProcessError as e:
        raise _ytdlp_failure(failures.STAGE_METADATA, e)

def _remove_new_files(output_dir, baseline_files):
    """Delete files created after an attempt, used to clean up silent candidates."""
    for name in os.listdir(output_dir):
        if name not in baseline_files:
            try:
                os.remove(os.path.join(output_dir, name))
            except Exception:
                pass

def _find_downloaded_video_path(output_dir, video_id):
    """Find downloaded mp4 by video ID in filename."""
    for file in os.listdir(output_dir):
        if video_id in file and file.endswith('.mp4'):
            return os.path.join(output_dir, file)
    return None

def _subtitle_flags():
    return ['--write-subs', '--write-auto-subs', '--sub-langs', 'en,.*']

def download_video_with_format(url, output_dir, format_selector, video_id):
    """Run one yt-dlp attempt with a specific format selector."""
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)

    output_template = os.path.join(output_dir, '%(title)s [%(id)s].%(ext)s')
    command = resolve_ytdlp_cmd() + [
        '-f', format_selector,
        '-o', output_template,
        '--merge-output-format', 'mp4',
        *_subtitle_flags(),
        url
    ]

    try:
        result = safe_subprocess_run(command, capture_output=True, text=True, check=True, encoding='utf-8')
        logger.info(f"yt-dlp output for selector `{format_selector}`:\n{result.stdout}")
    except subprocess.CalledProcessError as e:
        stderr = e.stderr or ""
        subtitle_failure = "Unable to download video subtitles" in stderr
        if not subtitle_failure:
            raise
        logger.warning(
            f"Subtitle fetch failed for selector `{format_selector}`; retrying this selector without subtitle flags."
        )
        command_without_subs = resolve_ytdlp_cmd() + [
            '-f', format_selector,
            '-o', output_template,
            '--merge-output-format', 'mp4',
            url
        ]
        result = safe_subprocess_run(
            command_without_subs,
            capture_output=True,
            text=True,
            check=True,
            encoding='utf-8'
        )
        logger.info(
            f"yt-dlp output for selector `{format_selector}` (subtitle fallback disabled):\n{result.stdout}"
        )
    return _find_downloaded_video_path(output_dir, video_id)

def download_video(url, output_dir, video_id=None, format_selectors=None):
    """Downloads video using yt-dlp with audio-first format retries."""
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)

    try:
        selectors = format_selectors or FORMAT_SELECTORS
        if not video_id:
            info = get_video_info(url)
            video_id = info.get('id') if info else None
        if not video_id:
            return None

        last_path = None
        for idx, format_selector in enumerate(selectors):
            baseline_files = set(os.listdir(output_dir))
            try:
                video_path = download_video_with_format(url, output_dir, format_selector, video_id)
            except subprocess.CalledProcessError as e:
                stderr = e.stderr or ""
                if "Requested format is not available" in stderr:
                    logger.warning(
                        f"Format selector `{format_selector}` not available for this URL; trying next fallback."
                    )
                    _remove_new_files(output_dir, baseline_files)
                    continue
                raise
            if not video_path:
                _remove_new_files(output_dir, baseline_files)
                continue
            last_path = video_path
            if has_audio_stream(video_path):
                logger.info(f"Selected format `{format_selector}` with audio stream present.")
                return video_path
            logger.warning(f"Downloaded silent media with selector `{format_selector}`. Trying next fallback.")
            if idx < len(selectors) - 1:
                _remove_new_files(output_dir, baseline_files)

        return last_path
    except subprocess.CalledProcessError as e:
        raise _ytdlp_failure(failures.STAGE_DOWNLOAD, e)
    except VideoHandlerError:
        raise
    except Exception as e:
        logger.error(f"Unexpected error during download: {failures.redact(str(e))}", exc_info=True)
        raise DownloadError(stage=failures.STAGE_DOWNLOAD, category=failures.UNKNOWN,
                            detail=failures.redact(str(e)))

def archive_metadata(archive_dir, info, request_service=None):
    """Saves relevant metadata to a JSON file in the archive."""
    title = info.get("title", "")
    description = info.get("description", "")
    service = info.get("extractor_key", "Generic")

    # TikTok Fix: yt-dlp truncates 'title' and 'fulltitle' for TikToks.
    # The 'description' usually contains the full caption.
    if service == 'TikTok' and title.endswith('...'):
        title = description if description else title

    metadata = {
        "title": title,
        "description": description,
        "uploader": info.get("uploader", ""),
        "service": service,  # extractor/platform (YouTube, TikTok, …)
        "request_service": request_service,  # bot front-end (signal/rocketchat/discord) or None for legacy
        "timestamp": info.get("timestamp") or datetime.datetime.now().isoformat(),
        "original_url": info.get("original_url", info.get("webpage_url", ""))
    }
    metadata_path = os.path.join(archive_dir, "metadata.json")
    with open(metadata_path, 'w', encoding='utf-8') as f:
        json.dump(metadata, f, indent=4, ensure_ascii=False)
    return metadata_path, title, description, service

def get_file_size_mb(path):
    return os.path.getsize(path) / (1024 * 1024)

def has_audio_stream(path):
    """Returns True when ffprobe sees at least one audio stream."""
    try:
        probe = safe_subprocess_run([
            'ffprobe', '-v', 'error',
            '-select_streams', 'a',
            '-show_entries', 'stream=index',
            '-of', 'csv=p=0',
            path
        ], capture_output=True, text=True, check=True, encoding='utf-8')
        return bool(probe.stdout.strip())
    except Exception as e:
        logger.warning(f"Audio stream probe failed for {path}: {e}")
        # Default to True on probe failure so we do not warn users spuriously.
        return True

def load_archive_index():
    index_path = os.path.join(ARCHIVE_ROOT, 'index.json')
    if os.path.exists(index_path):
        try:
            with open(index_path, 'r') as f:
                return json.load(f)
        except:
            logger.warning("Archive index corrupted, starting fresh.")
            return {}
    return {}

def save_archive_index(index):
    if not os.path.exists(ARCHIVE_ROOT):
        os.makedirs(ARCHIVE_ROOT)
    index_path = os.path.join(ARCHIVE_ROOT, 'index.json')
    with open(index_path, 'w') as f:
        json.dump(index, f, indent=4)

def check_archive(url):
    """Checks if the URL has already been downloaded."""
    index = load_archive_index()
    return index.get(url)

def compress_video(input_path, target_size_mb, force_normalize=True):
    """Compresses or normalizes video for iOS compatibility."""
    file_size = get_file_size_mb(input_path)
    
    # We always want to normalize for iOS compatibility (faststart + yuv420p)
    # unless it's already a result of our own processing.
    if not force_normalize and file_size <= target_size_mb:
        return input_path

    logger.info(f"Processing {input_path} ({file_size:.2f} MB) for iOS/Signal compatibility")
    
    output_path = os.path.splitext(input_path)[0] + "_normalized.mp4"
    temp_dir = os.path.dirname(input_path)
    pass_log_prefix = os.path.join(temp_dir, f"ffmpeg2pass_{os.getpid()}")
    
    # Retry mechanism for compression (handles transient 'rename' file locking errors on Windows)
    max_retries = 3
    for attempt in range(max_retries):
        try:
            # Get duration and bitrate
            probe = safe_subprocess_run([
                'ffprobe', '-v', 'error', 
                '-show_entries', 'format=duration:format=bit_rate', 
                '-of', 'default=noprint_wrappers=1:nokey=1', 
                input_path
            ], capture_output=True, text=True, check=True, encoding='utf-8')
            
            # Output might be multiline, e.g. duration\nbit_rate
            probe_output = probe.stdout.strip().split()
            if len(probe_output) >= 1:
                duration = float(probe_output[0])
                # Default to high bitrate if unknown, so we use target based calc
                original_bitrate = float(probe_output[1]) if len(probe_output) > 1 and probe_output[1] != 'N/A' else 50000000 
            else:
                 # Fallback
                duration = 60
                original_bitrate = 50000000

            # Target bitrate = target size / duration
            target_total_bitrate = (target_size_mb * 8 * 1024 * 1024) / duration
            
            # Smart Compression: Don't exceed original bitrate if file is small
            if file_size < target_size_mb:
                 target_total_bitrate = min(target_total_bitrate, original_bitrate)

            audio_bitrate = AUDIO_BITRATE_KBPS * 1024
            video_bitrate = max(target_total_bitrate - audio_bitrate, 100 * 1024) # Min 100k
            
            # Pass 1
            dev_null = 'NUL' if os.name == 'nt' else '/dev/null'
            command = [
                FFMPEG_CMD, '-y',
                '-i', input_path,
                '-map', '0:v:0',
                '-c:v', 'libx264',
                '-b:v', str(int(video_bitrate)),
                '-pass', '1',
                '-passlogfile', pass_log_prefix,
                '-an',
                '-f', 'mp4',
                '-movflags', '+faststart',
                '-pix_fmt', 'yuv420p',
                dev_null
            ]
            # Use run but handle errors manually to allow retrying
            result = safe_subprocess_run(command, capture_output=True, text=True, encoding='utf-8')
            if result.returncode != 0:
                raise subprocess.CalledProcessError(result.returncode, command, output=result.stdout, stderr=result.stderr)
            
            # Pass 2
            command = [
                FFMPEG_CMD, '-y',
                '-i', input_path,
                '-map', '0:v:0',
                '-map', '0:a:0?',
                '-c:v', 'libx264',
                '-b:v', str(int(video_bitrate)),
                '-pass', '2',
                '-passlogfile', pass_log_prefix,
                '-c:a', 'aac',
                '-b:a', f'{AUDIO_BITRATE_KBPS}k',
                '-ac', '2',
                '-ar', '48000',
                '-movflags', '+faststart',
                '-pix_fmt', 'yuv420p',
                output_path
            ]
            result = safe_subprocess_run(command, capture_output=True, text=True, encoding='utf-8')
            if result.returncode != 0:
                 raise subprocess.CalledProcessError(result.returncode, command, output=result.stdout, stderr=result.stderr)
            
            # Cleanup pass logs
            for f in os.listdir(temp_dir):
                if f.startswith(os.path.basename(pass_log_prefix)):
                    try: os.remove(os.path.join(temp_dir, f))
                    except: pass
            
            return output_path

        except Exception as e:
            logger.warning(f"Compression attempt {attempt+1}/{max_retries} failed: {e}")
            if hasattr(e, 'stderr'):
                logger.warning(f"FFmpeg Stderr: {e.stderr}")
            if attempt < max_retries - 1:
                time.sleep(2) # Wait a bit before retrying (let file locks release)
            else:
                logger.error(f"Normalization/Compression failed after {max_retries} attempts.")
                # Return original input path on final failure
                return input_path

def find_subtitle_file(directory, video_filename_base):
    """Finds the best subtitle file matching the video base name."""
    candidates = []
    video_base = os.path.splitext(video_filename_base)[0]
    
    for f in os.listdir(directory):
        if f.startswith(video_base) and f.endswith(('.vtt', '.srt', '.ass')):
             candidates.append(f)
    
    if not candidates:
        return None
        
    # Priority: English (en, eng, en-US, etc.), then first available
    selected = None
    # Look for common English patterns in filename
    for c in candidates:
        lower_c = c.lower()
        if '.en.' in lower_c or '.eng.' in lower_c or '.en-' in lower_c or '.eng-' in lower_c:
            selected = os.path.join(directory, c)
            break
    
    if not selected:
        selected = os.path.join(directory, candidates[0])
        
    return selected

def _ytdlp_version(timeout=30):
    try:
        result = safe_subprocess_run(resolve_ytdlp_cmd() + ['--version'], capture_output=True,
                                     text=True, encoding='utf-8', timeout=timeout)
        return (result.stdout or "").strip() or None
    except Exception:
        return None

def update_ytdlp():
    """Attempts to update yt-dlp to the latest version."""
    logger.info("Attempting to update yt-dlp...")
    try:
        before = _ytdlp_version()
        safe_subprocess_run([sys.executable, '-m', 'pip', 'install', '-U', 'yt-dlp'], check=True, capture_output=True, encoding='utf-8')
        resolve_ytdlp_cmd()
        after = _ytdlp_version()
        if before and before == after:
            logger.info(f"yt-dlp already at newest installable version ({after}); retrying anyway.")
        else:
            logger.info(f"yt-dlp updated successfully ({before or 'unknown'} -> {after or 'unknown'}).")
        return True
    except Exception as e:
        logger.error(f"Failed to update yt-dlp: {e}")
        return False

def process_video(url, user_id="Unknown", retry=True, progress_callback=None, retry_callback=None,
                  upload_limit_mb=None, service=None):
    """Main workflow for a video URL.

    The archived video is shared by every chat, so a chat with a small upload
    limit does not lower its quality; delivery.py makes smaller copies for those.
    """
    limit = max(upload_limit_mb or 0, UPLOAD_LIMIT_MB)

    # 1. Check Archive
    archived_path = check_archive(url)
    if archived_path and os.path.exists(archived_path):
        logger.info(f"Found in archive: {archived_path}")
        # Try to find metadata.json and subtitles in the same directory
        archive_dir = os.path.dirname(archived_path)
        metadata_path = os.path.join(archive_dir, "metadata.json")
        title, description, extractor_service = "", "", "Generic"
        if os.path.exists(metadata_path):
            try:
                with open(metadata_path, 'r', encoding='utf-8') as f:
                    meta = json.load(f)
                    title = meta.get("title", "")
                    description = meta.get("description", "")
                    extractor_service = meta.get("service", "Generic")
            except: pass

        sub_path = find_subtitle_file(archive_dir, os.path.basename(archived_path))
        return archived_path, title, description, (metadata_path if os.path.exists(metadata_path) else None), sub_path, extractor_service, has_audio_stream(archived_path)

    # Unique temp dir for concurrency
    import uuid
    temp_dir = os.path.join(os.getcwd(), f'temp_download_{uuid.uuid4().hex}')
    try:
        # 2. Extract Info + 3. Download (wrapped together for yt-dlp update retry)
        try:
            info = get_video_info(url)
            title = info.get("title", "")
            description = info.get("description", "")

            downloaded_path = download_video(url, temp_dir, video_id=info.get('id'))
        except DownloadError as e:
            if retry and failures.should_retry(e.category):
                update = failures.should_update_ytdlp(e.category)
                logger.warning(f"{e.stage} step failed (reason={e.category}); retrying once in "
                               f"{RETRY_DELAY_SECONDS}s{' after a yt-dlp update check' if update else ''}.")
                if retry_callback:
                    retry_callback(e)
                if update:
                    update_ytdlp()
                time.sleep(RETRY_DELAY_SECONDS)
                return process_video(url, user_id=user_id, retry=False,
                                     progress_callback=progress_callback, retry_callback=retry_callback,
                                     upload_limit_mb=upload_limit_mb, service=service)
            else:
                if retry:
                    logger.warning(f"Not retrying: {e.stage} step failed with reason={e.category}, "
                                   "which a second try cannot fix.")
                raise

        if not downloaded_path:
            return None, None, None, None, None, None, True

        # 4. Normalize/Compress
        final_path = compress_video(downloaded_path, MAX_SIZE_MB, force_normalize=True)

        # 4.5. Oversized File Guard
        final_size = get_file_size_mb(final_path)
        if final_size > limit:
            if progress_callback:
                progress_callback()
            logger.info(f"Attempting aggressive compression for {final_size:.2f}MB video...")
            aggressive_path = compress_video(final_path, MAX_SIZE_MB * 0.85, force_normalize=True)
            final_path = aggressive_path
            final_size = get_file_size_mb(final_path)
            if final_size > limit:
                raise FileTooLargeError(f"Video still too large ({final_size:.2f}MB) after aggressive compression.")

        # 5. Archive
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
        archive_dir = os.path.join(ARCHIVE_ROOT, str(user_id), timestamp)
        os.makedirs(archive_dir, exist_ok=True)

        # Save Metadata
        metadata_path, title, description, extractor_service = archive_metadata(
            archive_dir, info, request_service=service
        )

        filename = os.path.basename(final_path)
        archived_file_path = os.path.join(archive_dir, filename)
        shutil.move(final_path, archived_file_path)

        # 6. Handle Subtitles
        download_filename = os.path.basename(downloaded_path)
        selected_sub = find_subtitle_file(temp_dir, download_filename)
        archived_sub_path = None
        if selected_sub:
            sub_ext = os.path.splitext(selected_sub)[1]
            video_base = os.path.splitext(filename)[0]
            new_sub_name = video_base + sub_ext
            archived_sub_path = os.path.join(archive_dir, new_sub_name)
            shutil.move(selected_sub, archived_sub_path)
            logger.info(f"Archived subtitle: {archived_sub_path}")

        # Update index
        index = load_archive_index()
        index[url] = archived_file_path
        save_archive_index(index)

        return archived_file_path, title, description, metadata_path, archived_sub_path, extractor_service, has_audio_stream(archived_file_path)

    except Exception as e:
        logger.error(f"Failed to process video {url}: {e}", exc_info=True)
        raise
    finally:
        if os.path.exists(temp_dir):
            try: shutil.rmtree(temp_dir)
            except: pass

# Verify dependencies on module load
try:
    check_dependencies()
except Exception as e:
    logger.error(f"CRITICAL ERROR: {e}")
