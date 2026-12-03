EPD 3D PRINT FARM DASHBOARD
WINDOWS AND RASPBERRY PI INSTALLATION MANUAL
============================================================

Purpose
-------

This manual explains how to set up and run the read-only printer
status dashboard on the dedicated Beelink Windows computer or a
supported Raspberry Pi. It is written for someone comfortable
with ordinary Windows tasks such as opening PowerShell, editing
a file in Notepad, and opening a web page. The Raspberry Pi
section also explains its basic setup in simple steps.

The dashboard displays printer status. It is not a printer-control
tool. Do not use it to change printer settings, start jobs, or send
commands to printers.

1. WHAT YOU NEED BEFORE STARTING
-------------------------------

Ask the system administrator to confirm these items before you
begin:

  - You are signed in to the Beelink using the dedicated Windows
    account named epd-dashboard.
  - Git for Windows and Docker Desktop are installed.
  - Docker Desktop is running and configured to use its WSL 2
    engine. The Beelink is configured to start Docker Desktop
    after a reboot and is prevented from sleeping.
  - Your GitHub account is allowed to read jasontruby/clue-print.
  - The Beelink has a reserved address on the local network.
  - The network administrator has allowed the Beelink to reach
    printers on the required printer networks over TCP port 8883.
    TCP port 990 must remain closed.
  - You can obtain printer names, models, LAN IP addresses, serial
    numbers, and access codes from the approved, restricted
    inventory source. Do not use information copied into chat,
    email, or an unrestricted document.

The web dashboard uses port 8080. It is for the trusted local
network only. Do not expose it to the public internet.

2. OPEN AND CHECK POWERSHELL
----------------------------

Sign in to Windows as epd-dashboard. Open the Start menu, type
"PowerShell", and open Windows PowerShell.

Check that the required programs are available by entering:

  git --version
  docker --version
  docker compose version
  wsl --status
  docker info

Each command should finish without an error. Docker Desktop must be
open and running for "docker info" to work. If a program is missing
or a command reports an error, stop and ask the administrator for
help. Do not install software or change Windows security settings
unless authorized.

3. GET THE PROJECT FILES
------------------------

The standard installation folder is C:\epd-farm-monitor. If that
folder does not already contain the project, clone it once:

  Set-Location C:\
  git clone https://github.com/jasontruby/clue-print.git C:\epd-farm-monitor

If GitHub asks you to sign in, use the approved Git Credential
Manager sign-in. Never put a password or access token in a command.
If the folder already contains the project, do not clone it again.

Move into the project folder:

  Set-Location C:\epd-farm-monitor

The Docker Compose file can build the image from the project files
or pull the published multi-architecture image from GitHub
Container Registry. The Windows steps below build locally. For a
Raspberry Pi, use the prebuilt ARM image when a release is
available; this avoids doing the build work on the Pi.

4. CREATE THE PRINTER CONFIGURATION FILE
----------------------------------------

The real printer information must stay in a private file on the
Beelink. The file path is:

  C:\epd-farm-monitor\config\printers.json

It is not built into the Docker image. Docker Compose passes this
host file into the container as /app/config/printers.json, and the
container receives it as read-only. In docker-compose.yml the mount
is written:

  ./config/printers.json:/app/config/printers.json:ro

The path before the colon is the file on the Beelink, relative to
docker-compose.yml. The path after the colon is where the program
reads the file inside the container. "ro" means read-only.

Create your private copy of the example and open it in Notepad:

  Set-Location C:\epd-farm-monitor
  Copy-Item .\config\printers.example.json .\config\printers.json
  notepad .\config\printers.json

Only run Copy-Item the first time. It copies dummy data into the
new private file. Running it again will replace your real entries
with dummy entries.

The example has 29 printer records. For this intended fleet, fill
in the 29 printers from the approved inventory and exclude Freddie
Printz Jr. Do not edit printers.example.json. Edit only
printers.json.

Each record has this shape. This example line is copied from the
canary file and contains dummy values:

  {"id": 1, "name": "Mock-P1S-01", "model": "P1S", "ip": "192.0.2.101", "serial": "DUMMY_SER_000001", "access_code": "DUMMY001"}

Replace the values as follows:

  id           A unique number for this entry. Use 1 through 29,
               one different number per printer. Do not put quotes
               around the number.
  name         A short name that helps identify the printer.
  model        The printer model, such as P1S or X1E.
  ip           The printer's actual LAN IP address. Do not use the
               example address.
  serial       The printer's exact serial number.
  access_code  The access code for that printer.

Keep the field names, double quotes, braces, and colons. Replace
the value after each colon, not the field name. Names, models, IP
addresses, serials, and access codes are text, so keep them inside
double quotes. Only id is a number.

The file is a JSON list. It must start with an opening square
bracket [ and end with a closing square bracket ]. Keep one printer
record inside braces { } for each printer. Put a comma between
records, but not after the last record. Do not add comments or
Markdown code fences to the file. They make it invalid JSON.

All values beginning with Mock-, 192.0.2., DUMMY_SER_, or DUMMY in
the example are placeholders. They will not connect to real
printers. Replace every placeholder before starting the dashboard.
Save the file in Notepad and close Notepad when finished.

5. CHECK THE FILE AND PROTECT IT
--------------------------------

In the same PowerShell window, check that the file is valid JSON:

  Get-Content .\config\printers.json -Raw | ConvertFrom-Json | Out-Null
  if ($?) { Write-Host "JSON syntax is valid." }

If PowerShell reports an error, the file has a typing or
punctuation problem. Open it again with:

  notepad .\config\printers.json

Correct the problem, save the file, close Notepad, and repeat the
JSON check. Do not continue until the check finishes without an
error. This check verifies JSON formatting; it does not verify that
the printer details are correct.

Restrict access to the private file:

  .\scripts\lock_config_acl.ps1 -ConfigPath "C:\epd-farm-monitor\config\printers.json"

The script is intended for the dedicated epd-dashboard account.
If it reports an error, stop and ask the administrator for help.
Do not weaken the file permissions to get past the error.

The real config file is excluded by Git, but that is not a
replacement for keeping it private. Do not commit, email, chat,
or upload real printer serials or access codes.

6. BUILD AND START THE DASHBOARD
--------------------------------

Make sure PowerShell is in the project folder:

  Set-Location C:\epd-farm-monitor

Build the Docker image and start the dashboard:

  docker compose up -d --build

The first build may take several minutes and needs an internet
connection to download software components. Wait for the command
to finish. This command also rebuilds the image whenever you change
the application files or Dockerfile. Use it again after updating
the project if you want the running container to use those changes.
Then check the container:

  docker compose ps

The bambu-farm-monitor service should show as running. If it is
not running, see the Troubleshooting section.

Changing only printers.json does not require rebuilding the image.
Use the restart steps in section 8 after a config-only change.
Do not use "docker compose down -v" to rebuild; the "-v" option
deletes Docker volumes and is not needed for this project.

7. OPEN AND VERIFY THE DASHBOARD
--------------------------------

On the Beelink, open the dashboard in your web browser:

  http://localhost:8080

Or open it from another computer on the trusted local network by
replacing <beelink-ip> with the Beelink's reserved network address:

  http://<beelink-ip>:8080

The status page should display a card for each configured printer.
An offline card can mean the printer is powered off, unreachable,
or has incorrect network/config information.

From PowerShell on the Beelink, check that the dashboard port is
responding:

  Test-NetConnection 127.0.0.1 -Port 8080

The result should show TcpTestSucceeded as True. You can also view
the sanitized status response in a browser:

  http://localhost:8080/api/status/printers

From another computer on the trusted LAN, verify that the
unpublished go2rtc port is not reachable. Replace <beelink-ip> with
the Beelink address:

  Test-NetConnection <beelink-ip> -Port 1984

TcpTestSucceeded should be False. Port 1984 must not be opened or
published. Keep TCP port 990 closed as well.

The dashboard is read-only. Do not try to enable settings pages,
configuration APIs, camera streams, or printer-control features.

8. CHANGE PRINTER DETAILS LATER
-------------------------------

When a printer's details change, edit the existing private file.
Do not copy the example over it:

  Set-Location C:\epd-farm-monitor
  notepad .\config\printers.json

Make the change, save the file, and close Notepad. Run the JSON
check again:

  Get-Content .\config\printers.json -Raw | ConvertFrom-Json | Out-Null
  if ($?) { Write-Host "JSON syntax is valid." }

If the check reports an error, correct the file before continuing.
Then reapply the file permissions and restart the service:

  .\scripts\lock_config_acl.ps1 -ConfigPath "C:\epd-farm-monitor\config\printers.json"
  docker compose restart bambu-farm-monitor
  docker compose ps

The container reads the config when it starts. Restarting makes it
load the updated host file. Editing the host file does not rebuild
or change the Docker image.

9. STOP, RESTART, AND TROUBLESHOOT
----------------------------------

To stop the dashboard without deleting its configuration:

  Set-Location C:\epd-farm-monitor
  docker compose down

To start it again later:

  Set-Location C:\epd-farm-monitor
  docker compose up -d

To restart a running service:

  docker compose restart bambu-farm-monitor

To see whether the container is running:

  docker compose ps

To read recent service messages:

  docker compose logs --tail=100 bambu-farm-monitor

Keep logs private. Do not copy them into chat or email, even though
the application is designed to redact sensitive values.

If the page does not load:

  1. Confirm Docker Desktop is open and running.
  2. Run "docker compose ps" from C:\epd-farm-monitor.
  3. If the service is stopped, check the recent logs above.
  4. Check that the host port test for 8080 succeeds.
  5. Ask the network administrator to confirm the Beelink firewall
     permits port 8080 only on the trusted local network.

If printer cards are offline:

  1. Check that each printer is powered on and connected to its LAN.
  2. Check that its IP, serial, model, and access code in
     printers.json match the approved inventory.
  3. Check network access to the printer using:

       Test-NetConnection <printer-ip> -Port 8883

     Replace <printer-ip> with the printer's actual LAN address.
     The test should succeed. Ask the network administrator if it
     does not.
  4. After correcting the config, validate it, reapply the ACL, and
     restart the service as described above.

Never open TCP port 990. Never publish port 1984. Do not expose the
dashboard to the public internet or put real printer details in
source control.

10. RASPBERRY PI INSTALLATION
-----------------------------

The application is a small, headless web dashboard and MQTT status
collector. It does not stream or transcode video. It can therefore
run on a modest 64-bit Raspberry Pi, but it still needs enough
memory and a reliable network connection for the full 29-printer
fleet.

IMAGE ARCHITECTURES AND PI COMPATIBILITY
----------------------------------------

The release image contains three variants:

  linux/arm64    Recommended 64-bit Linux variant.
  linux/arm/v7   Compatibility variant for 32-bit ARMv7 devices.
  linux/amd64    Standard 64-bit Intel/AMD computers.

Docker automatically chooses the matching variant when it pulls
the image. The pinned Debian and go2rtc base images provide ARM64
and ARMv7 variants. ARMv6 is not built.

Recommended Raspberry Pi models for a full 29-printer deployment:

  - Raspberry Pi 4 Model B with 4 GB or 8 GB RAM.
  - Raspberry Pi 400 with 4 GB RAM.
  - Raspberry Pi Compute Module 4 with 4 GB or 8 GB RAM and a
    carrier board that provides Ethernet and storage.
  - Raspberry Pi 5 with 4 GB RAM or more.
  - Raspberry Pi 500.
  - Raspberry Pi Compute Module 5 with 4 GB RAM or more and a
    carrier board that provides Ethernet and storage.

Two GB RAM is the practical minimum for a headless installation;
four GB or more is recommended for comfortable headroom. The
Pi 4 Model B, Pi 5, Compute Module 4, and Compute Module 5 have
lower-memory variants that may run the software, but choose the
4 GB or larger option for the full farm. Do not buy a 1 GB or
512 MB version for this 29-printer installation. If buying a used
board, check the exact memory size; several models were sold with
different amounts of RAM.

Older Raspberry Pi 3 Model B and B+, Raspberry Pi 2, Compute
Module 3, Pi 3A+, and Pi Zero 2 W have less memory or less
performance. They may boot an ARM image, but are not recommended
for a full 29-printer deployment without performance testing.
The original Raspberry Pi, Pi 1, original Pi Zero, and Pi Zero W
use ARMv6 and are not supported by these images. Raspberry Pi Pico
boards are microcontrollers and cannot run Docker.

These are recommendations, not benchmark results for every
revision. For the least strain, choose a Pi 4 or Pi 5 with at
least 4 GB RAM. This fork's CI verifies ARM image builds; it does
not replace an on-device test with the actual printer network.

HARDWARE AND SOFTWARE TO PREPARE
-------------------------------

You will need:

  - One of the recommended Raspberry Pi models above.
  - Its correct official power supply. Use active cooling or a
    ventilated case, especially for Raspberry Pi 5.
  - A reliable 32 GB or larger microSD card, preferably a quality
    A2 card, or a supported SSD.
  - A wired Ethernet connection to the same trusted network as
    the printers. Wi-Fi can work, but wired Ethernet is preferred.
  - A DHCP reservation or other fixed address arranged with the
    network administrator.
  - A Windows computer with an SD card reader for the initial OS
    installation.
  - Git, Docker Engine, and Docker Compose on the Pi.
  - Access to this public source repository and to the private
    GHCR package if the release image is private.

Use Raspberry Pi OS Lite (64-bit). It has no desktop interface,
which leaves more memory for the service. A monitor and keyboard
are only needed for initial setup if you do not use SSH.

INSTALL RASPBERRY PI OS
-----------------------

1. On the Windows computer, download and install Raspberry Pi
   Imager from:

     https://www.raspberrypi.com/software/

2. Put the microSD card in the Windows computer. Open Raspberry
   Pi Imager. Choose the correct Raspberry Pi model, choose
   Raspberry Pi OS Lite (64-bit), and choose the microSD card.
   Double-check the storage selection: writing the image erases
   that card.

3. Before writing, open the Imager customization settings. Set a
   hostname such as farm-monitor-pi, create a Linux username and
   strong password, and enable SSH. If Ethernet is unavailable,
   configure Wi-Fi for the trusted network. Do not reuse the
   printer access codes as the Pi password.

4. Choose Write and wait until Imager says it is complete. Safely
   eject the card, put it in the Pi, connect Ethernet, and connect
   the correct power supply. Give it a few minutes to start.

5. Find the Pi's address in the network router or ask the network
   administrator. From Windows PowerShell, connect to it. Replace
   the example username and address with the ones you set:

     ssh <linux-user>@<pi-ip-address>

   The first time, Windows may ask whether to trust the host key.
   Confirm only if the address belongs to your Pi. Enter the Linux
   password when prompted. Password characters are not displayed
   while you type; that is normal.

6. Update Raspberry Pi OS, then let it restart:

     sudo apt update
     sudo apt full-upgrade -y
     sudo reboot

   Wait a minute, then reconnect using the same SSH command.

CHECK THE PI ARCHITECTURE
-------------------------

Run these commands after reconnecting:

  uname -m
  getconf LONG_BIT
  free -h
  df -h /

For the recommended setup, uname should show aarch64 and
getconf should show 64. Confirm the Pi has at least 2 GB of RAM
(4 GB or more is preferred) and enough free storage. If you see
armv7l, the 32-bit ARMv7 image may work, but use a 64-bit OS on a
recommended Pi for the full farm.

INSTALL DOCKER ENGINE AND COMPOSE
---------------------------------

These commands use Docker's official Debian package repository.
Raspberry Pi OS 64-bit is Debian-based. Enter the commands in the
Pi's SSH terminal, not Windows PowerShell:

  sudo apt update
  sudo apt install -y ca-certificates curl
  sudo install -m 0755 -d /etc/apt/keyrings
  sudo curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
  sudo chmod a+r /etc/apt/keyrings/docker.asc

Find the operating-system codename and CPU architecture:

  . /etc/os-release
  echo "$VERSION_CODENAME"
  dpkg --print-architecture

Open the Docker repository file:

  sudo nano /etc/apt/sources.list.d/docker.sources

Type these six lines into the file. Replace <codename> with the
value printed by the echo command. Replace <architecture> with
the value printed by dpkg; it should be arm64 for the recommended
64-bit setup.

  Types: deb
  URIs: https://download.docker.com/linux/debian
  Suites: <codename>
  Components: stable
  Architectures: <architecture>
  Signed-By: /etc/apt/keyrings/docker.asc

Save in nano by pressing Ctrl+O, Enter, then Ctrl+X. If the
repository reports that it does not support your OS codename, stop
and follow Docker's official Debian installation guide linked at
the end of this manual. Do not substitute a different distribution
name at random.

Then install Docker and its Compose plugin:

  sudo apt update
  sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  sudo systemctl enable --now docker
  sudo docker run hello-world

The final command should print a hello message. Use sudo before
Docker commands in the rest of this manual. Do not add your
account to the docker group unless the administrator approves;
membership in that group grants powerful administrator-level
access.

GET THE PROJECT AND PRINTER CONFIG
----------------------------------

Install Git and download the project:

  sudo apt install -y git
  git clone https://github.com/jasontruby/clue-print.git ~/clue-print
  cd ~/clue-print

The repository is public, so cloning it does not require a GitHub
token. The container image may be private and can require separate
GHCR access.

Create the private printer config and edit it in the terminal:

  cp config/printers.example.json config/printers.json
  nano config/printers.json

Fill in the 29 printer records using the field-by-field guidance
in section 4. Replace every canary value with information from
the approved inventory; exclude Freddie Printz Jr. In nano, save
with Ctrl+O, press Enter to confirm the filename, then exit with
Ctrl+X. Do not copy this example file over your real config later.

Check the JSON and make the file private to your Linux account:

  python3 -m json.tool config/printers.json > /dev/null && echo "JSON syntax is valid."
  chmod 600 config/printers.json

If the JSON command reports an error, edit the file again with
"nano config/printers.json", correct it, and repeat the check.
Never put real serials or access codes into Git, chat, or email.

PULL THE PREBUILT ARM IMAGE AND START
------------------------------------

The release workflow publishes a multi-architecture image when a
version tag is released. The compose file points to:

  ghcr.io/jasontruby/clue-print:latest

If the package is private, ask the project administrator for
permission and a GitHub personal access token with read:packages
access. Sign in without putting the token into the command line:

  sudo docker login ghcr.io --username <github-username>

When Docker asks for a password, paste the approved token and press
Enter. The token will not appear as you type. Never use a command
that includes the token text itself.

Pull the release, then start the service:

  sudo docker compose pull
  sudo docker compose up -d
  sudo docker compose ps

Docker reads the image's multi-architecture manifest and selects
linux/arm64 on a 64-bit Pi or linux/arm/v7 on a compatible
32-bit Pi. You do not need to type a platform override.

HOW THE ARM IMAGE IS PUBLISHED
------------------------------

The application code is Python, so it does not need a separate
ARM-only source-code compilation. The Docker release builds
architecture-specific layers and includes the matching go2rtc
binary for each target. On every pull request, CI builds ARM64
and ARMv7 images without publishing them. When a maintainer pushes
a new version tag beginning with "v", the release workflow builds
and publishes AMD64, ARM64, and ARMv7 variants to GHCR.

Maintainer release commands (use only after the change is merged
and an approved new version number has been selected):

  git fetch origin --tags
  git checkout main
  git pull origin main
  git tag --list "v*"
  git tag -a vX.Y.Z -m "Multi-architecture release"
  git push origin vX.Y.Z

Replace vX.Y.Z with the approved version, and do not reuse an
existing tag. GitHub Actions must finish successfully before the
new image can be pulled. The image is published under both the
version tag and "latest".

If no tagged image has been published yet, or you intentionally
want to build from source on the Pi, run this instead:

  sudo docker compose up -d --build

Building on the Pi takes longer and uses more CPU while the build
runs. Use a recommended 4 GB or larger Pi. For regular use, prefer
the prebuilt image so the Pi only downloads and runs its native
ARM image.

VERIFY THE PI INSTALLATION
--------------------------

Check that the container is running:

  sudo docker compose ps

Check that the local dashboard responds:

  curl -fsS http://127.0.0.1:8080/api/status/printers

From a browser on the Pi or another trusted LAN computer, open:

  http://<pi-ip-address>:8080

Replace <pi-ip-address> with the Pi's reserved network address.
Each configured printer should have a card. Actual online/offline
status depends on the printers and network.

The network administrator must restrict port 8080 to the trusted
LAN. Docker-published ports can bypass some Linux firewall rules;
do not assume that a host firewall alone blocks access. Never
expose this dashboard to the public internet. Port 1984 must not
be reachable from the LAN, and TCP port 990 must remain closed.
Allow the Pi to reach printer networks on TCP port 8883.

UPDATING THE PI
---------------

To update the source checkout and pull the latest released image:

  cd ~/clue-print
  git pull origin main
  sudo docker compose pull
  sudo docker compose up -d
  sudo docker compose ps

The image only changes when a multi-architecture release is
published. If only printers.json changed, do not rebuild or pull
an image. Recheck permissions and restart instead:

  chmod 600 config/printers.json
  sudo docker compose restart bambu-farm-monitor
  sudo docker compose ps

To stop the service without deleting its config:

  sudo docker compose down

To rebuild from source after application code or the Dockerfile
changes:

  sudo docker compose up -d --build
  sudo docker compose ps

Do not use "docker compose down -v"; it is not needed to rebuild
and can remove Docker-managed data.

RASPBERRY PI TROUBLESHOOTING
----------------------------

If Docker says "no matching manifest":

  - Check "uname -m" and "getconf LONG_BIT".
  - Use Raspberry Pi OS Lite (64-bit) on a recommended model.
  - Run "sudo docker compose pull" again after confirming the
    multi-architecture release has been published.
  - Ask the project administrator to check the release workflow.

If the dashboard does not open:

  - Run "sudo docker compose ps".
  - Read recent service messages with:

      sudo docker compose logs --tail=100 bambu-farm-monitor

  - Check that Docker is running with "sudo systemctl status
    docker".
  - Check the Pi's reserved IP address and the network rules for
    TCP ports 8080 and 8883.

Keep logs private. Do not copy them into chat or email, even
though the application is designed to redact sensitive values.

OFFICIAL REFERENCES
-------------------

Raspberry Pi Imager:
  https://www.raspberrypi.com/software/

Raspberry Pi 4:
  https://www.raspberrypi.com/products/raspberry-pi-4-model-b/

Raspberry Pi 5:
  https://www.raspberrypi.com/products/raspberry-pi-5/

Raspberry Pi 400:
  https://www.raspberrypi.com/products/raspberry-pi-400/

Raspberry Pi 500:
  https://www.raspberrypi.com/products/raspberry-pi-500/

Compute Module 4:
  https://www.raspberrypi.com/products/compute-module-4/

Compute Module 5:
  https://www.raspberrypi.com/products/compute-module-5/

Raspberry Pi processor and architecture information:
  https://www.raspberrypi.com/documentation/computers/processors.html

Docker Engine on Debian:
  https://docs.docker.com/engine/install/debian/

Docker multi-platform images:
  https://docs.docker.com/build/building/multi-platform/

11. HISTORICAL PRINT HISTORY
----------------------------

The History view saves printer events and print runs in a local
SQLite database. The database is on the computer running Docker,
not inside the replaceable container image. Rebuilding the image
does not delete it.

History collection uses the existing read-only MQTT reports. It
does not send printer commands. It records online/offline and
print-state changes, and samples telemetry about once per minute
while printing and once every five minutes while idle. Sampling
can only happen when the service receives a printer report.

The database contains printer display names, model, job names,
print status, progress, temperatures, and approved AMS display
data. It does not store printer access codes, serial numbers, IP
addresses, RTSP URLs, or raw MQTT payloads. Treat job names and
production history as private business information.

CREATE AND CHECK THE HISTORY DATABASE
-------------------------------------

On the Windows Beelink:

1. Open PowerShell and go to the folder containing
   docker-compose.yml:

     Set-Location C:\epd-farm-monitor

   If your project is in a different folder, use that folder
   instead.

2. The Compose file creates a persistent Docker-managed volume
   named `history-data` automatically. The actual Docker volume
   name includes the Compose project name. Do not remove the
   volume when updating the source code.

3. Rebuild and start the service so the database is initialized:

     docker compose up -d --build
     docker compose ps

4. Check whether history storage is ready:

     Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/status/history/health"

   A working service reports `available` as `True`. The database
   is `/app/data/history.sqlite3` inside the container and is
   stored in the Compose-managed volume. Do not create, edit, or
   delete the database manually.

On a Raspberry Pi, run the matching commands in its SSH terminal:

     cd ~/clue-print
     sudo docker compose up -d --build
     sudo docker compose ps
     curl -fsS http://127.0.0.1:8080/api/status/history/health

Docker creates the persistent volume automatically. It is stored
on the Pi's Docker data disk. An SSD or quality high-endurance
card is preferable for long-term history writes.

OPEN AND SEARCH HISTORY
-----------------------

1. Open the dashboard at `http://<dashboard-address>:8080` from
   the trusted farm network. Replace the example address with the
   Beelink or Pi's reserved IP address.

2. Select the History tab. Choose a printer, outcome, date range,
   or part of a job name, then select Search. Dates are interpreted
   as UTC. Leave a filter blank to include all values for it.

3. Use Previous and Next below the print-run table to move through
   result pages. The dashboard shows recent printer events below
   the runs.

4. History begins when this version is installed. It cannot
   recreate prints from before installation. If the History view
   is empty, confirm that a configured printer is online and
   reporting:

     Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/status/printers"

   A printer that is offline or has never sent a status report
   cannot provide historical telemetry.

For a quick command-line check in Windows PowerShell:

     $history = Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/status/history/runs?page=1&page_size=20"
     $history.items | Select-Object printer_name, model, job_name, outcome, last_progress_pct | Format-Table

You can also read a filtered result directly from the API. This
example searches printer 1 for a job name containing "sample"
between two UTC dates:

     Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/status/history/runs?printer_id=1&from=2026-12-01&to=2026-12-31&q=sample&page=1&page_size=50"

The read-only API paths are:

  /api/status/history/health
  /api/status/history/runs
  /api/status/history/events
  /api/status/history/runs/<run-id>/samples

The runs and events endpoints accept `printer_id`, `from`, `to`,
`q`, `page`, and `page_size`. Runs also accept `outcome`.
Use an ISO date such as `2026-12-01` for date filters. Pages
contain at most 100 records; each run's sample endpoint returns
at most 500 samples. Keep port 8080 restricted to the trusted
LAN. These endpoints do not require a login and must not be
exposed to the public internet.

SAMPLE RATE AND RETENTION
-------------------------

The supplied docker-compose.yml sets these defaults:

  HISTORY_ACTIVE_SAMPLE_SECONDS=60
  HISTORY_IDLE_SAMPLE_SECONDS=300
  HISTORY_SAMPLE_RETENTION_DAYS=90
  HISTORY_EVENT_RETENTION_DAYS=365

State changes are saved immediately. Routine telemetry samples
are rate-limited to the interval shown. Old detailed samples are
removed after 90 days; events and completed print-run summaries
are kept for up to 365 days. Cleanup runs automatically. Changing
these settings later cannot restore records that were already
removed.

To change a value, edit the corresponding environment entry in
docker-compose.yml, save the file, and recreate the container:

  Windows:
    docker compose up -d

  Raspberry Pi:
    sudo docker compose up -d

Do not delete the `history-data` Docker volume to change sample
rate or retention. Do not put the database in Git, the Docker
image, or the printer configuration file.

MAKE A CONSISTENT BACKUP
------------------------

Use the built-in SQLite backup command while the dashboard is
running. It includes pending SQLite write-ahead-log data and
checks the backup's integrity.

On Windows PowerShell:

     Set-Location C:\epd-farm-monitor
     New-Item -ItemType Directory -Force .\history-backups
     $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
     docker compose exec -T bambu-farm-monitor python3 -m app.history_store backup "/app/data/backups/history-$stamp.sqlite3"
     docker compose cp "bambu-farm-monitor:/app/data/backups/history-$stamp.sqlite3" ".\history-backups\"
     Get-ChildItem .\history-backups

On a Raspberry Pi:

     cd ~/clue-print
     mkdir -p history-backups
     STAMP=$(date -u +%Y%m%d-%H%M%S)
     sudo docker compose exec -T bambu-farm-monitor python3 -m app.history_store backup "/app/data/backups/history-$STAMP.sqlite3"
     sudo docker compose cp "bambu-farm-monitor:/app/data/backups/history-$STAMP.sqlite3" ./history-backups/
     ls -lh ./history-backups

Copy a completed backup to a separate, approved storage location
so it is still available if the Docker host's disk fails. A
restricted Google Workspace folder can be a secondary destination
only if the project administrator approves its access. Do not
upload printer configuration, credentials, serials, IP addresses,
or raw MQTT data. The application does not currently upload to
Google Workspace automatically.

RESTORE A HISTORY BACKUP
------------------------

Restore only a backup created by the built-in command. Replace
the example backup filename below with the exact file you want.
Stop the service before replacing the live database.

On Windows PowerShell:

     Set-Location C:\epd-farm-monitor
     docker compose cp ".\history-backups\history-YYYYMMDD-HHMMSS.sqlite3" "bambu-farm-monitor:/app/data/restore.sqlite3"
     docker compose stop bambu-farm-monitor
     docker compose run --rm --no-deps bambu-farm-monitor python3 -m app.history_store restore /app/data/restore.sqlite3
     docker compose up -d
     docker compose exec -T bambu-farm-monitor rm -f /app/data/restore.sqlite3
     Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/status/history/health"

On a Raspberry Pi:

     cd ~/clue-print
     sudo docker compose cp ./history-backups/history-YYYYMMDD-HHMMSS.sqlite3 bambu-farm-monitor:/app/data/restore.sqlite3
     sudo docker compose stop bambu-farm-monitor
     sudo docker compose run --rm --no-deps bambu-farm-monitor python3 -m app.history_store restore /app/data/restore.sqlite3
     sudo docker compose up -d
     sudo docker compose exec -T bambu-farm-monitor rm -f /app/data/restore.sqlite3
     curl -fsS http://127.0.0.1:8080/api/status/history/health

If the health check does not report `available: true`, check the
service logs and confirm the Docker-managed volume has free disk
space. Keep the backup file until you have confirmed the History
view opens and shows the expected records.

HISTORY TROUBLESHOOTING
-----------------------

If the health check fails:

  - Check service state:

      Windows: docker compose ps
      Raspberry Pi: sudo docker compose ps

  - Read recent service logs:

      Windows: docker compose logs --tail=100 bambu-farm-monitor
      Raspberry Pi: sudo docker compose logs --tail=100 bambu-farm-monitor

  - Check that the Docker-managed history volume is present and
    the Docker host has free disk space.
  - Do not delete the database. Make a backup before attempting
    repair or restore.

If health is ready but no jobs appear:

  - Confirm `/api/status/printers` shows the expected printers.
  - Confirm the printer is online and has sent a status report.
  - Clear the date, printer, outcome, and job-name filters and
    select Search again.
  - Remember that history is not backfilled from before the
    feature was installed.

Keep the database and backups private. They are operational
records even though the application redacts configured secrets.

12. PROJECT CREDIT
------------------

This is a hardened fork of neospektra's Bambu Farm Monitor by
jasontruby. The project also credits Anthony Buonfiglio, Lydia
Tuttle, Grok bot, and Gemini 4 Neon.