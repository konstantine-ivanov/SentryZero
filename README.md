# SentryZero

A security camera app for the **M5Stack CardputerZero**.

SentryZero reacts to two things:

- **Motion:** whenever anything moves in front of the camera (a person, a pet, a door), it records a clip and saves it on the device.
- **A person:** if a person is in the picture, it also sends a photo and the clip to your phone through Telegram.

So every movement is recorded, but your phone only buzzes for people.

Everything runs on the CardputerZero itself: the camera, the person detection and the recording. There is no cloud service and no account to create, apart from your own Telegram bot.

> **Status:** early version (0.7.0). You can install it from the CardputerZero Store, or from this repository (see below).

## Screenshots

These are taken on the device with fn + J, at the screen's real size (320 × 170).

| | |
|---|---|
| ![The menu](store/screenshots/1-menu.png)<br>The menu | ![Test camera with a person box](store/screenshots/2-test-camera.png)<br>Test camera, with a person found |
| ![Start watch while watching](store/screenshots/3-start-watch.png)<br>Start watch, while watching | ![Setup](store/screenshots/4-setup.png)<br>Setup |
| ![Recorded clips](store/screenshots/5-recorded.png)<br>Recorded clips | |

## What it does

- **Records on motion.**
  - Each clip starts 5 seconds *before* the movement, so you see what led up to it, and ends 10 seconds after the movement stops.
  - Clips are 1280×720 at 15 frames per second, and at most 60 seconds long. The CardputerZero's hardware video encoder records them, at about 15 MB per minute.
- **Checks for people.** While something moves, a small AI model (NanoDet) looks for a person about once a second, on the device.
- **Alerts only for people.** You get a photo with the person boxed, then the clip. A cat or a moving curtain is recorded but doesn't ping your phone. After an alert, the next one comes at least a minute later.
- **Works without Telegram too.** In REC ONLY mode the clips just stay on the device.
- **Can record only people.** In Setup you can choose to record only when a person is in view, and to keep recording while they stay (see [Person recording mode](#person-recording-mode)).
- **Keeps within a storage limit.** SentryZero may use 4 GB by default (you can change it). Telegram warns you at 80%, 90% and 95% full, then tells you when it starts deleting the oldest clips (see [Storage limit](#storage-limit)).
- **Only your phone can control it.** You link your phone with a one-time code shown on the screen.
- **Watches the power.** It sends a message when USB power is lost or comes back, and when the battery drops to 20%.
- **Watches only while the app is open.** Nothing runs in the background and nothing starts at boot. When you close the app, your phone gets "SentryZero stopped · not watching".

## What you need

- A CardputerZero with its built-in camera (the standard model).
- Wi-Fi with internet access, for the Telegram alerts.
- Telegram on your phone.

## Install from the Store

1. Open the **Store** app on the CardputerZero.
2. Find **SentryZero** and install it.
3. SentryZero now appears in the launcher, with its icon.

It only watches while it is open. Nothing runs in the background.

**Removing it:** uninstall SentryZero in the Store app. This keeps your settings, your phone pairing and your clips, so you lose nothing if you install it again later. They are in these folders:

- `~/.config/sentryzero`: settings and pairing;
- `~/Videos/SentryZero`: your clips;
- `~/.cache/sentryzero`: the person detection model, but only if it had to be downloaded. The Store version brings its own copy, so this folder may not exist.

Delete these folders yourself if you want them gone too.

## Install from source (developers)

Run these commands in the device's terminal or over SSH.

The CardputerZero's system already has everything SentryZero needs (the camera library, OpenCV and the video tools), so nothing big gets downloaded.

```bash
git clone https://github.com/konstantine-ivanov/SentryZero ~/sentryzero
cd ~/sentryzero
python3 -m venv --system-site-packages .venv   # lets the app use the system's camera library
.venv/bin/pip install --no-deps -e .
.venv/bin/sentryzero fetch-model                  # the person detection model, about 4 MB
```

Put SentryZero into the app list. This asks for your password once, because it writes into the launcher's folders:

```bash
sudo sh ~/sentryzero/packaging/dev/install-dev.sh "$HOME/sentryzero" "$USER"
```

SentryZero now appears in the app list with its icon.

- **Updating:** run `cd ~/sentryzero && git pull`. The app always runs the code in that folder.
- **Removing it from the list:** run `sudo sh ~/sentryzero/packaging/dev/remove-dev.sh`.
- **Coming from an earlier version:** if you used an earlier version under its old name, SentryZero moves its settings, pairing and clips over the first time it starts.

## Set up Telegram (once, about 3 minutes)

SentryZero talks to you through your *own* private Telegram bot.

**1. Create the bot.**
1. In Telegram, open **@BotFather** (it has a blue check mark) and send `/newbot`.
2. Choose a name, for example `Garage Camera`.
3. Choose a username that ends in `bot`, for example `my_garage_cam_bot`.
4. BotFather replies with a **token** that looks like `123456789:AAH...`.

   **Treat the token like a password:** anyone who has it can control your bot.

**2. Give the token to SentryZero.**
1. Open SentryZero and go to **SETUP → TELEGRAM → BOT TOKEN**.
2. Type the token and press **OK**.
3. The screen shows `TOKEN OK` and your bot's name.

The token is long. If you'd rather paste it, run `~/sentryzero/.venv/bin/sentryzero setup` over SSH instead. It asks for the token and also does step 3.

**3. Link your phone.**
1. Choose **PAIR A PHONE**. The screen shows a line like `SEND /pair 482913 TO @my_garage_cam_bot`.
2. Open your bot in Telegram, press **Start** and send that line.
3. The screen shows `PAIRED`.

The code works once, and expires after 10 minutes or 5 wrong tries. To add another phone or a group chat, pair again.

## Using it

### Keys

| Key | What it does |
|---|---|
| **4 5 6 7 8** (the row right under the screen) | The five on-screen buttons. Each label sits above its key, with an orange line down to it |
| **F / X / Z / C** | Up / down / left / right in lists (no Fn needed) |
| **OK** | Open the selected item |
| **ESC** | Back. In the menu it shows `HOLD ESC 3 S TO EXIT`. Hold ESC for 3 seconds to close the app from anywhere |
| **fn + H** | Help for the screen you are on (fn + H or BACK closes it) |
| **fn + J** | Save a screenshot to `~/Pictures/Screenshots` |
| **del** | Delete (press twice) in Recorded and Storage |

The top bar on every screen shows the CPU load, Wi-Fi, battery and time.

### Menu

The menu has five items: **TEST CAMERA**, **START WATCH**, **SETUP**, **RECORDED** and **HELP**. The **EXIT** button closes the app.

Next to START WATCH it shows the Telegram state:

| Label | Meaning |
|---|---|
| `TG OK` | Telegram is ready |
| `NO TG` | No bot token yet |
| `NO CHAT` | No phone linked |
| `TG ERR` | The token was rejected |
| `OFFLINE` | No internet |

### Test camera

Shows the live picture and what the detection sees, so you can aim the camera and tune it. **Nothing is recorded here.**

- The screen shows the whole camera picture, with black bars at the sides.
- A white box marks a person.
- A short line shows how much of the picture is moving, how sure the model is about the person, and the picture speed. For example: `MOVE 6% · PERSON 87% · 5 FPS`.
- The camera and the model take a few seconds to load. A moving bar shows while they do.

| Button | What it does |
|---|---|
| PRS ON / OFF | Turns the person check on or off (on this screen only, to see the CPU difference) |
| CHK | How sure the model must be before a person alert: 30, 50 or 70% |
| FPS | Picture speed: 5, 10 or 15 per second |
| SNS | Motion sensitivity: LOW, MED or HIGH |
| BACK | Back to the menu |

CHK, FPS and SNS are saved, so START WATCH uses whatever you tuned here.

### Start watch

This is where SentryZero watches. It is **off until you press ON**.

**Starting:** after **ON**, it takes a few seconds to start, then shows `WATCHING · MOTION` or `WATCHING · PEOPLE`, the Telegram state, the last event and today's count of clips and alerts.

**The screen:** it goes dark after 10 seconds to save power. You can change that time in Setup. Any key wakes the screen.

**Buttons:**

| Button | What it does |
|---|---|
| ON / OFF | Starts or stops watching |
| VIEW | Shows the whole live picture for 10 seconds |
| PHOTO | Sends a photo to Telegram right now |
| DARK | Turns the screen off right away |
| BACK | Stops watching and goes back. The last clip is saved first |

**From your phone:** while this screen is open, `/arm` and `/disarm` switch watching on and off.

**Without Telegram:** if Telegram isn't set up, ON first asks you to choose **SETUP** or **REC ONLY**. With REC ONLY the screen shows `RECORDING` and `NO ALERTS`.

### Setup

| Item | Choices |
|---|---|
| TELEGRAM | Bot token, pair a phone, list of linked chats |
| MOTION SENSITIVITY | LOW, MEDIUM, HIGH |
| PERSON CHECK | 30, 50, 70% |
| FLIP PICTURE | For mounting the device upside down |
| PREVIEW SPEED | 5, 10, 15 pictures per second, for Test camera and VIEW (faster uses more battery) |
| SCREEN OFF AFTER | 10, 30, 60 seconds, or never |
| STILL-ALIVE MSG | 15, 30, 60, 120 minutes, or off. The pinned Telegram status, updated this often. When it is off, the next ON unpins the old message |
| WATCH MODE | MOTION or PEOPLE. MOTION: any movement starts a recording. PEOPLE: only people do (people on screens count). Applies the next time you press ON |
| STORAGE LIMIT | 500 MB, 1, 2, 4, 8, 16 or 32 GB. Shows how much is used. The oldest clips are deleted past this. Changing it deletes nothing right away |
| STORAGE | Free space; delete all clips |

### Recorded

Your clips, newest first.

| Button or key | What it does |
|---|---|
| PLAY | Plays the clip on the screen |
| SEND | Sends the clip to Telegram |
| del | Deletes the clip (press it twice) |

The clips are saved in `~/Videos/SentryZero/`. A clip with a person also gets a `.jpg` snapshot next to it.

### Person recording mode

By default (WATCH MODE = MOTION) any movement starts a recording. In Setup you can set **WATCH MODE** to **PEOPLE**. Then only a person starts a recording, and pets, curtains and changing lights are ignored.

**While a person is in view** (a "stay"):
- The camera checks for a person once a second, even if the person hardly moves. Someone sitting at a laptop keeps the recording going.
- The recording is saved in pieces of at most 60 seconds, with no gap between them.
- The stay ends when no person has been seen for 30 seconds.
- The START WATCH screen shows `WATCHING · PEOPLE`, and during a stay `PERSON IN VIEW` with the minutes.

**What your phone gets:**

| What happens | Your phone gets |
|---|---|
| A person appears | The alert photo at once, with a sound. A second alert comes only if more people are in view than before, and never within a minute of the last one |
| The first piece ends | Its video |
| A later piece ends | Its video, only if the person moved during it. Otherwise nothing new |
| Every minute of the stay | A silent photo of the scene, edited into one message with `Person still in view`, so you can see what is going on |
| The person leaves | The message is edited to `Person left`, and a silent summary lists the pieces |

A short stay, such as someone walking past, gets only the alert photo and the video. The status photo and the summary appear only when a stay lasts longer than the first piece.

"Moved" means the person moved: they walked, stood up or leaned far, or another person came in. Typing and small movements don't count, and neither does anything changing on a screen. Test camera shows `STILL` or `MOVING` next to the person's box, so you can try it with your own setup.

**Good to know:**
- **People on a screen count as people.** A video call or a film on a laptop or TV starts and extends a stay like a real person. SentryZero can't tell the difference yet.
- **To read a screen,** put the camera closer. At 1280x720 from a metre or two you see what kind of thing is on a screen, not small text.
- **Storage:** about 15 MB for every minute of recording. With the default 4 GB limit that is about 4.4 hours.
- `/mute` holds back the person messages, as it does for alerts. Recording continues.
- If you close the app during a stay, the "stopped" message says how long a person was in view. If watching stops during a stay (OFF, `/disarm`, closing the app), the status message and the summary say `Stopped` and `until watching stopped` instead of `Person left`.
- Use `/get` to fetch any piece (see Telegram commands).

### Help on the device

The **HELP** item in the menu lists topics: getting started, watching and modes, Test camera, keys, Telegram commands, recordings and storage, and privacy. Press **fn + H** on any screen to open the help page for that screen. Press fn + H or BACK to close it. While watching is on, a help page closes by itself after a minute without a key, so the screen can go dark.

### Storage limit

SentryZero may use 4 GB for its clips by default. Change it in Setup under **STORAGE LIMIT**: 500 MB, 1, 2, 4, 8, 16 or 32 GB. It is a limit, not a reservation: nothing is set aside, and other apps can still use the space.

- **The memory card counts too.** SentryZero always leaves 1 GB free on the card for the system. If the card has less room than your limit, the real room counts, and the messages say so.
- **Telegram warns you three times:** at 80%, 90% and 95% full, each with how many minutes of recording are left. When the limit is reached it tells you that the oldest clips are being deleted to make room. Each message comes once; the warnings start again after space is freed. These messages are not held back by `/mute`.
- **Deleting:** when each new recording (or piece) starts, the oldest clips are deleted until it fits. Clips still waiting to be sent, and the recording in progress, are never deleted. Recording doesn't stop because of storage.
- **In REC ONLY mode** (no Telegram) you get no messages. The oldest clips are still deleted.
- **Changing the limit** deletes nothing right away. The new limit applies when the next recording starts.
- **After updating SentryZero**, if more than the limit is already stored, the first recording deletes the oldest clips beyond the limit.

## Telegram commands

| Command | What it does |
|---|---|
| `/arm` | Start watching |
| `/disarm` | Stop watching |
| `/snap` | Send a photo right now |
| `/status` | Watching or not, uptime, clips and person alerts since start, last event, CPU load and temperature, Wi-Fi name and signal, battery, storage (used of the limit, and free space on the card, for example `Storage: 3.2 of 4 GB used · 12.3 GB free on the card`; it adds `deleting the oldest clips` while that is happening), and when the mute ends. While the camera is off it says so and still shows the device lines |
| `/mute` | Hold back person photos and clips for 1 hour. Use `/mute 30m` or `/mute 2h` for another time (1 minute to 24 hours). Recording continues |
| `/unmute` | Send person alerts again |
| `/get` | Send a recording. `/get 14:12` sends the recording that covers 14:12 (the newest one within the last 24 hours). `/get` alone lists the latest 10. A recording over 50 MB isn't sent: the reply says it is on the device. Works in both recording modes |
| `/help` | List the commands |

The bot only answers while SentryZero is open on the START WATCH screen. `/status` and `/get` work whether watching is on or off.

### Muting

`/mute` keeps recording, but holds back the person photos and clips, so your phone stays quiet. Power and battery messages still arrive. When the mute ends, one message tells you what happened meanwhile; after `/unmute`, that summary is the reply to `/unmute`. The START WATCH screen shows `MUTED UNTIL` and the time.

### Still-alive message

While watching, SentryZero keeps one silent pinned message in your chat and edits it every 30 minutes, so you can see at a glance that the camera is working. Change the interval in Setup under STILL-ALIVE MSG (15, 30, 60, 120 minutes or off). It applies the next time you press ON. An old time in the message means the camera isn't reporting.

Anything that couldn't be sent, such as a stop without a goodbye or a "stopped" message with no internet, is told to you the next time you press ON. After 2 minutes or more without a connection you also get a "back online" summary of what happened meanwhile.

## Good to know

- **One camera app at a time.** Close the official Camera app before you start SentryZero. If the camera is busy, SentryZero says so instead of starting.
- **The picture is turned the right way up automatically.** The camera sits upside down in the case, and SentryZero corrects for it. If you mount the device itself upside down, turn on FLIP PICTURE.
- **In the dark** the camera slows down to 5 pictures per second to gather more light. It still needs some light: there is no night vision.
- **Battery:** about 5 to 6 hours of watching on battery alone. Use USB power for longer.
- **Speed:** one person check takes about 0.4 seconds on the CardputerZero.

## Settings file (optional)

Most people never need this, because the Setup screen covers the common settings. For finer control:
1. Copy `config.example.toml` to `~/.config/sentryzero/config.toml`.
2. Change what you need. Every setting is explained in the file.

What you change on the Setup screen is saved separately and takes priority over the file.

The settings for the two features above (in the `[recording]` section):

| Setting | Default | What it does |
|---|---|---|
| `trigger` | `"motion"` | `"motion"` records on any movement. `"person"` records only while a person is in view |
| `storage_limit_gb` | `4` | Most space SentryZero's clips may use. The oldest are deleted past it |
| `min_free_gb` | `1` | Always left free on the memory card, for the system |

## Trying it on a PC

SentryZero also runs on a Windows or Linux PC with a webcam. That's handy for trying it out or for development.

You need:
- Python 3.11 or newer;
- ffmpeg, so clips play inside Telegram (on Windows: `winget install Gyan.FFmpeg`).

There is no screen app on the PC. It runs in a terminal.

```bash
python -m venv .venv
# Windows (PowerShell): .venv\Scripts\Activate.ps1
# Linux / macOS:        source .venv/bin/activate
pip install -e .
sentryzero fetch-model
sentryzero setup        # paste the bot token, then send the /pair line to your bot
sentryzero run          # watches until you press Ctrl+C
```

## Roadmap

### Next (the order isn't fixed yet)

- **Live view on your phone,** without stopping the recording or the person check.
  - At home: open a private link on your Wi-Fi, shown on the screen as a QR code.
  - Away from home: a `/live` command that sends a short clip, or the home link through Tailscale.
- **Microphone,** off unless you turn it on.
  - Sound in the clips.
  - Listening live.
  - An alert on loud sounds, even outside the camera's view.
- **More ways to get alerts:** LoRa (works without Wi-Fi), SMS over 4G, ntfy and webhooks.

### Ideas for later

- Every setting editable on the device, not only in the settings file.
- Longer recordings (5–10 minutes per file), with status updates while the motion or the person is still there.
- Take a photo or a video from the main menu.
- Detection zones: ignore movement in parts of the picture.
- Watching on a schedule.

### Not planned

- **Running in the background or starting at boot.** SentryZero watches only while its app is open, so it never records without you knowing.

## Privacy and the law

A camera that records people is regulated in many places. Only record where you're allowed to. Tell people when your local rules require it. Don't point the camera at your neighbours' property or at public spaces you have no right to film.

## For developers

```bash
pip install -e ".[dev]"
python -m pytest
```

The model tests download about 4 MB once.

`python packaging/check_desktop.py <file>` checks a launcher entry against the CardputerZero launcher's rules.

### Building the Store package

On the CardputerZero, run `sh packaging/build-deb.sh`. It builds a test package in `dist/` and runs all the Store checks. It never needs sudo.

`sh packaging/build-deb.sh --release` builds the real package. It refuses to build until the publisher details are filled in:

- in `app-builder.json`: `store.summary`, `store.description`, `author.display_name` and the top-level `description`;
- in `packaging/build_deb.py`: the `MAINTAINER` line at the top, as `Name <email>`.

The Store icon, `store/icon.png`, is `render_icon(256)` from `sentryzero.ui.icon`.

## License

MIT, see `LICENSE`. The NanoDet person detection model is Apache-2.0, see `THIRD_PARTY_NOTICES.md`.
