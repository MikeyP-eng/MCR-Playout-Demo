MCR CLOUD PLAYOUT - LOCAL DEMO ON WINDOWS
=========================================

A complete playout channel on one PC: schedule, playout, live switching,
graphics, SCTE-35 ad breaks, dual SRT mezzanine paths, HLS, ad insertion,
EPG, as-run, monitoring and dual-region automation. Everything runs inside
Docker; nothing else is installed on Windows.

YOU NEED
- Windows 10 (22H2) or Windows 11, 64-bit
- 8 GB RAM or more, about 15 GB free disk, an internet connection
- Hardware virtualization turned on (see step 1)

ONE-TIME SETUP (about 15 minutes)

1. Check virtualization is on.
   Open Task Manager > Performance > CPU. "Virtualization" must say Enabled.
   If it says Disabled: restart the PC, enter the BIOS/UEFI setup (usually
   F2, F10, F12 or Del while booting) and enable "Intel Virtualization
   Technology (VT-x)" or "SVM Mode" (AMD). Save and restart.

2. Install Docker Desktop (free for personal use and small companies).
   https://www.docker.com/products/docker-desktop/
   Run the installer with the default options (Use WSL 2). Restart Windows
   when asked. Open Docker Desktop once, accept the terms, skip sign-in, and
   wait until the bottom-left corner says "Engine running".
   If it asks to update WSL, let it (or run "wsl --update" in a terminal).

3. Unzip this folder somewhere simple, for example C:\mcr-demo
   (right-click the ZIP > Extract All).

START THE DEMO

   Double-click Start-Demo.bat in the folder.
   First run: 5-15 minutes (it downloads and builds everything and makes the
   demo media). Later starts take seconds. When it prints "On air" it opens
   http://localhost:8080 in your browser.

   If Windows shows "Windows protected your PC", click More info > Run anyway.
   If the firewall asks about Docker, click Allow.

OTHER BUTTONS
   Check-Demo.bat   PASS/FAIL check of the whole chain (engine, HLS, both
                    SRT paths, SCTE-35, automation leader, EPG, as-run, SSAI)
   Stop-Demo.bat    stop the demo (schedule and media are kept)
   Reset-Demo.bat   wipe the schedule and uploaded media, start fresh

   The demo keeps running in the background while Docker Desktop is running,
   and starts again by itself when Docker Desktop starts. Run Stop-Demo when
   you are done to free the CPU.

SHARE IT WITH SOMEONE ELSE (optional)
   Share-Demo.bat   gives the running demo a free public https link
                    (Cloudflare quick tunnel, no account needed), protected
                    by user "demo" and a password. It prints the link and
                    password, copies them to the clipboard and saves them
                    in share-link.txt. Works while this PC is on; the link
                    changes when the PC or Docker restarts (run Share-Demo
                    again). Over the link the program preview uses HLS.
   Stop-Sharing.bat turns the public link off; the demo keeps running.

WHAT TO TRY
   Playout tab      program preview, Take Next / Hold, Rescue now, take live
                    (a simulated studio feed is built in), graphics, Ad break now
   Schedule tab     today's 24 h playlist; drag clips, ad breaks and live
                    windows from the library panel
   Library tab      upload your own video (normalised to 720p25 and QC'd).
                    Upload clips one or two at a time; many at once is slow.
   Secondary events SCTE-35, logo, lower third, countdown tied to an asset
   Status / EPG / As-run tabs

   Live input from OBS (optional): in OBS set Stream > Custom, server
   srt://localhost:8890?streamid=publish:live1  (or rtmp://localhost/live1).
   To use OBS instead of the built-in simulated feed, first run
   "docker compose stop live-sim" in this folder.

   The playout engine here is a stand-in (Python + FFmpeg) for the in-house
   engine; everything around it is the real code. README.md has the full
   demo script and docs/ has the architecture.

TROUBLESHOOTING
   "Docker is not running"       open Docker Desktop and wait for
                                 "Engine running", then Start-Demo again
   "Virtualization not enabled"  see step 1
   Port already in use           the demo needs ports 8080, 1935, 8554, 8890
                                 and 8189; close the program using them
   Slow PC                       open .env in Notepad, set
                                 X264_PRESET=ultrafast, Start-Demo again
   Program preview stays black   it switches to HLS by itself after 8 s;
                                 or pick HLS in the player menu
   Anything else                 in this folder (Shift + right-click >
                                 Open PowerShell window here):
                                 docker compose ps
                                 docker compose logs engine
