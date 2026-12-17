# Progress

An offline Linux desktop app for tracking routines, study time, exercise and personal habits.

## Features

- Recurring routines, focus timer and calendar.
- Water, meals, sleep and exercise tracking.
- Progress charts, XP and achievements.
- Local storage and backup/restore.

## Install

Ubuntu / Debian-based Linux with Python 3.12+, GTK 4 and PyGObject:

```bash
sudo apt install python3 python3-gi python3-gi-cairo gir1.2-gtk-4.0
./scripts/install.sh
progress
```

The first launch starts empty. Create your own routine or explicitly choose the example schedule.

## Demo

```bash
./scripts/run_demo.sh
```

The demo runs from source with fictional data in a temporary profile and does not modify your personal records.

## Privacy

Data stays on your computer, outside the source repository. The app respects XDG directories; defaults are `~/.local/share/progress/` for records and `~/.config/progress/` for preferences. Backups are available under **Preferências**.

To update, run `./scripts/install.sh` again. To uninstall without deleting personal data, run `./scripts/uninstall.sh`.

## Development

Python, GTK 4 and SQLite. Built entirely using AI-assisted development with human-defined requirements, testing and iterative review.
