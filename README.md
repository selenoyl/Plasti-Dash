# Plasti-Dash

By Ethan Brady & Ryan Raikes

The maintenance dashboard for the P833 machines. A screen on the floor shows which machines run, which are down and why.
Behind a sign-in it keeps every fault, audit and note, and makes the weekly and monthly reports.

It runs on the Plasti-Page laptop, beside [Plasti-Page](https://github.com/selenoyl/Plasti-Page-), as a program of its
own. Plasti-Page keeps doing the paging and is not touched.

## Install on the laptop (AlmaLinux 8 or 9)

1. Get the files. If `git` is missing, install it first with `sudo dnf install git`.

   ```bash
   git clone https://github.com/selenoyl/Plasti-Dash ~/plasti-dash
   ```

2. Install:

   ```bash
   sudo bash ~/plasti-dash/server/install.sh
   ```

   The installer tries the new program before it changes anything. Then it sets it up as a service of its own
   (`p833-dash`) on a port of its own (8834), for the networks that may open Plasti-Page. At its end it says where to
   look, and that Plasti-Page runs on as before.

3. Open `http://<laptop>:8834/monitor` on the screen on the floor: it needs no sign-in.

4. SIGN IN is at the top of MONITOR: the name and password you use for Plasti-Page. At the bottom of WRITE AN ENTRY, set
   the plant's shifts first.

A machine is heard once its PLC has the dashboard's routine and its Andon board the board's program 1.2.0 or newer. Until
then it says NOT HOOKED UP YET: that is right. The notes, the follow-ups, the tote label problems and the shift note work
from the first minute.

**No internet on the laptop?** On another PC click Code, then Download ZIP, and bring the zip over by USB:

```bash
/usr/libexec/platform-python -m zipfile -e Plasti-Dash-main.zip .
```

```bash
sudo bash Plasti-Dash-main/server/install.sh
```

## Update to a new version

```bash
git -C ~/plasti-dash pull
```

```bash
sudo bash ~/plasti-dash/server/install.sh
```

The settings, the notes and the database stay. The old program is kept in a new folder in `/root`. Unlike Plasti-Page,
it does not update itself.

## Take it off again

```bash
sudo systemctl disable --now p833-dash
```

The database and the settings stay. What the program says: `sudo journalctl -u p833-dash -n 30`.

## Try it on a Windows PC

Click Code, then Download ZIP. Extract All, open the folder, double-click START. It runs with a made-up floor of thirteen
machines and a test panel to break them with. It brings its own Python and installs nothing. `READ ME FIRST.txt` says
what to try.

## The pages

| Page | Sign-in | What is on it |
| --- | --- | --- |
| MONITOR | no | Every machine's state, parts, run time, last fault; late audits, follow-ups; the way in |
| One machine | no | From its tile: its day as a strip, parts by the hour, what stopped it over 1, 7 or 30 days |
| VERSION INFO | no | This program's version and date, the credits, each machine's PLC program, the boards |
| REPORTS | yes | A week or a month: the worst problem presses first, what cost the most, did the fix work |
| LOG | yes | Every fault, tote, audit and note: numbered, searchable, never deleted; the machines beside it |
| WRITE AN ENTRY | yes | Maintenance, turnover, shift note, tote label problem; the plant's shifts are set here |
| AUDITS | yes | Every machine's audit log, late ones first; by supervisor; the names on the machines' lists |
| FOLLOW-UPS | yes | The notes that still want something done |

The pages with no sign-in show no person's name. The calls for help are not here: Plasti-Page's own log has them.

## What is in this folder

| Folder | In it |
| --- | --- |
| `server/` | The program and its installer. Python's own library only, 3.6 or newer |
| `try/`, the START files | The made-up floor, for a PC |
| `python/` | Python for Windows, for START only, as the Python Software Foundation gives it out (its licence is in it) |

A script puts these files here from the project's own repository, where they are tested. Changes are made there.
