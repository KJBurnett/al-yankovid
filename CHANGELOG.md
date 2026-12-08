# Release notes

## 1.2.1

- Image builds now retry the signal-cli version lookup when GitHub refuses it.

## 1.2.0

- Log files now start fresh each day and are deleted 30 days after their last entry.

## 1.1.4

- Rocket.Chat upload size limit is now read correctly without admin permissions.
- Logs no longer include the text of Signal group or Rocket.Chat messages as they arrive.
- Removed a misleading `BOT_UUID` hint logged when someone else was mentioned.
- Fixed a shutdown cleanup path that could hide an unexpected error.

## 1.1.3

- Build and smoke-test x86 and ARM Docker images in parallel on native runners, then publish both under the existing tags.

## 1.1.2

- Added new chat quips for downloads, big-file compression, and batches, plus an occasional aside after unexplained errors.

## 1.1.0

- Added matching `about` and `version` replies and a command list in Signal and Rocket.Chat.
- The version reply identifies the running build and downloader versions, with links to its public build and these notes.
- Includes the recent move to Python 3.12 for newer yt-dlp versions, clearer download and delivery errors, and retries for rejected Signal uploads.
