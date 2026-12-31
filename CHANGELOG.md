# Release notes

## 1.4.0

- Al now catches up after being offline. In each chat with unanswered Yanks, he announces he's alive with a joke, lists the waiting URLs, and Yanks them. Chats with nothing waiting get no message.
- This covers Yanks cut off by a restart and requests sent while he was away, on Signal, Rocket.Chat, and Discord.
- On Discord, give Al the Read Message History permission so he can find missed requests in servers.

## 1.3.0

- Added optional Discord support: mention the bot in a server, message it directly, or use `/yank` in any chat, including DMs with friends. It is off by default and limited to the users and servers you approve.
- Videos over a chat's upload limit (20 MB on Discord) are now sent as a smaller copy, while the archive keeps the full-quality version. Copies are saved beside the original and reused.
- Videos too long to look decent at that size are archived, and the bot explains why it did not send them.
- If a video is archived but sending it fails, the next Yank reuses the archived file.
- Existing archives are not renamed or converted.
- The "streaming to a chat near you" quip now names the chat it is posting in.
- Added 18 new quips, mostly for failed downloads and big files. The hamsters are now ferrets, except Harvey.
- When a video can't be downloaded, the bot now opens with a joke before giving the reason.
- Signal is now optional: set `SIGNAL_ENABLED=false` to run only Discord, only Rocket.Chat, or both, with no phone number or `signal-cli`.
- Existing setups need no changes. Signal stays on unless it is explicitly turned off.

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
