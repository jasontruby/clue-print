Clue-Print Windows and Raspberry Pi Installation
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

Screenshots
-----------

Live status, shown with simulated printer data:

![Live printer status](docs/screenshots/live-printers.png)

Print history, read from the history database:

![Print history](docs/screenshots/history-database.png)

The nine color schemes, chosen at the bottom of the page:

![Color schemes](docs/screenshots/color-schemes.png)

The read-only MCP connector tools for AI agents:

![MCP connector tools](docs/screenshots/mcp-controls.png)

1. WHAT YOU NEED BEFORE STARTING
-------------------------------

Ask the system administrator to confirm these items before you
begin:

  - You are signed in to the Beelink using the dedicated Windows
    account named clue-print-dashboard.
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

Sign in to Windows as clue-print-dashboard. Open the Start menu, type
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

The standard installation folder is C:\clue-print. If that
folder does not already contain the project, clone it once:

  Set-Location C:\
  git clone https://github.com/jasontruby/clue-print.git C:\clue-print

If GitHub asks you to sign in, use the approved Git Credential
Manager sign-in. Never put a password or access token in a command.
If the folder already contains the project, do not clone it again.

Move into the project folder:

  Set-Location C:\clue-print

On the 8 GB Beelink MINI S12, copy the included WSL 2 memory-cap
template before starting Docker workloads so WSL 2 leaves enough
RAM for Windows and the local 1080p shop-TV browser:

  Copy-Item .\config\beelink-mini-s12.wslconfig.example "$env:USERPROFILE\.wslconfig"
  wsl --shutdown

Then restart Docker Desktop and run the read-only host pre-flight
check (it makes no changes and never prints printer credentials):

  .\scripts\check_beelink_preflight.ps1

The Docker Compose file can build the image from the project files
or pull the published multi-architecture image from GitHub
Container Registry. The Windows steps below build locally. For a
Raspberry Pi, use the prebuilt ARM image when a release is
available; this avoids doing the build work on the Pi.

4. CREATE THE PRINTER CONFIGURATION FILE
----------------------------------------

The real printer information must stay in a private file on the
Beelink. The file path is:

  C:\clue-print\config\printers.json

It is not built into the Docker image. Docker Compose passes this
host file into the container as /app/config/printers.json, and the
container receives it as read-only. In docker-compose.yml the mount
is written:

  ./config/printers.json:/app/config/printers.json:ro

The path before the colon is the file on the Beelink, relative to
docker-compose.yml. The path after the colon is where the program
reads the file inside the container. "ro" means read-only.

Create your private copy of the example and open it in Notepad:

  Set-Location C:\clue-print
  Copy-Item .\config\printers.example.json .\config\printers.json
  notepad .\config\printers.json

Only run Copy-Item the first time. It copies dummy data into the
new private file. Running it again will replace your real entries
with dummy entries.

The example contains sample printer records. Replace them with
every printer from the approved inventory and exclude Freddie
Printz Jr. There is no limit on how many printers you add. Do not edit printers.example.json. Edit only
printers.json.

Each record has this shape. This example line is copied from the
canary file and contains dummy values:

  {"id": 1, "name": "Bedslam", "model": "P1S", "ip": "192.0.2.101", "serial": "DUMMY_SER_000001", "access_code": "DUMMY001"}

Replace the values as follows:

  id           A unique number for this entry. Count up from 1,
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

For record-level checks and model guidance, use the local
`app.printer_diagnostics check` command in section 12. It reads
the private file without changing it or contacting printers.

Restrict access to the private file:

  .\scripts\lock_config_acl.ps1 -ConfigPath "C:\clue-print\config\printers.json"

The script is intended for the dedicated clue-print-dashboard account.
If it reports an error, stop and ask the administrator for help.
Do not weaken the file permissions to get past the error.

The real config file is excluded by Git, but that is not a
replacement for keeping it private. Do not commit, email, chat,
or upload real printer serials or access codes.

6. BUILD AND START THE DASHBOARD
--------------------------------

Make sure PowerShell is in the project folder:

  Set-Location C:\clue-print

Build the Docker image and start the dashboard:

  docker compose up -d --build

The first build may take several minutes and needs an internet
connection to download software components. Wait for the command
to finish. This command also rebuilds the image whenever you change
the application files or Dockerfile. Use it again after updating
the project if you want the running container to use those changes.
Then check the container:

  docker compose ps

The clue-print service should show as running. If it is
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
retired streaming-service port is not reachable. Replace <beelink-ip> with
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

  Set-Location C:\clue-print
  notepad .\config\printers.json

Make the change, save the file, and close Notepad. Run the JSON
check again:

  Get-Content .\config\printers.json -Raw | ConvertFrom-Json | Out-Null
  if ($?) { Write-Host "JSON syntax is valid." }

If the check reports an error, correct the file before continuing.
Then reapply the file permissions and restart the service:

  .\scripts\lock_config_acl.ps1 -ConfigPath "C:\clue-print\config\printers.json"
  docker compose restart clue-print
  docker compose ps

The container reads the config when it starts. Restarting makes it
load the updated host file. Editing the host file does not rebuild
or change the Docker image.

9. STOP, RESTART, AND TROUBLESHOOT
----------------------------------

To stop the dashboard without deleting its configuration:

  Set-Location C:\clue-print
  docker compose down

To start it again later:

  Set-Location C:\clue-print
  docker compose up -d

To restart a running service:

  docker compose restart clue-print

To see whether the container is running:

  docker compose ps

To read recent service messages:

  docker compose logs --tail=100 clue-print

Keep logs private. Do not copy them into chat or email, even though
the application is designed to redact sensitive values.

If the page does not load:

  1. Confirm Docker Desktop is open and running.
  2. Run "docker compose ps" from C:\clue-print.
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

Moving an older installation to C:\clue-print

Installations made before the clue-print rename live in
C:\epd-farm-monitor and keep their history in a Docker volume
named epd-farm-monitor_history-data. The project now always uses
C:\clue-print, the clue-print container, and the
clue-print_history-data volume. Move once, in this order, so no
history is lost:

  Set-Location C:\epd-farm-monitor
  docker compose down
  Set-Location C:\
  Move-Item C:\epd-farm-monitor C:\clue-print
  Set-Location C:\clue-print
  git pull
  docker volume create clue-print_history-data
  docker run --rm --entrypoint sh -v epd-farm-monitor_history-data:/from:ro -v clue-print_history-data:/to ghcr.io/jasontruby/clue-print:latest -c "cp -a /from/. /to/"
  docker compose up -d --build

Run "docker compose down" before "git pull"; the old Compose
file is needed to stop the old container. Then confirm history
is present (section 11, OPEN AND SEARCH HISTORY) and reapply the
config ACL with the new path. If the dedicated Windows account
still has its old name, pass it with -ServiceAccount:

  .\scripts\lock_config_acl.ps1 -ConfigPath "C:\clue-print\config\printers.json" -ServiceAccount "<existing account>"

After history is confirmed, the old volume can be removed:

  docker volume rm epd-farm-monitor_history-data

A Raspberry Pi installed in ~/clue-print already uses the
clue-print_history-data volume and needs no move.
10. RASPBERRY PI INSTALLATION
-----------------------------

The application is a small, headless web dashboard and MQTT status
collector. It does not stream or transcode video. It can therefore
run on a modest 64-bit Raspberry Pi, but it still needs enough
memory and a reliable network connection for the full printer
fleet.

IMAGE ARCHITECTURES AND PI COMPATIBILITY
----------------------------------------

The release image contains three variants:

  linux/arm64    Recommended 64-bit Linux variant.
  linux/arm/v7   Compatibility variant for 32-bit ARMv7 devices.
  linux/amd64    Standard 64-bit Intel/AMD computers.

Docker automatically chooses the matching variant when it pulls
the image. The Debian base image provides ARM64 and ARMv7 variants.
ARMv6 is not built. Unused go2rtc packaging has been removed.

Recommended Raspberry Pi models for a full-farm deployment:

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
512 MB version for a full-farm installation. If buying a used
board, check the exact memory size; several models were sold with
different amounts of RAM.

Older Raspberry Pi 3 Model B and B+, Raspberry Pi 2, Compute
Module 3, Pi 3A+, and Pi Zero 2 W have less memory or less
performance. They may boot an ARM image, but are not recommended
for a full-farm deployment without performance testing.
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

Fill in one record per printer using the field-by-field guidance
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
architecture-specific layers and installs ffmpeg for optional
direct RTSPS snapshots; no go2rtc binary is bundled. On every pull
request, CI builds ARM64 and ARMv7 images without publishing them.
When a maintainer pushes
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
  sudo docker compose restart clue-print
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

      sudo docker compose logs --tail=100 clue-print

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

     Set-Location C:\clue-print

   If your project is in a different folder, use that folder
   instead.

2. The Compose file creates a persistent Docker-managed volume
   named `clue-print_history-data` automatically. The name is
   fixed, so it stays the same even if the project folder moves.
   Do not remove the volume when updating the source code.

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

2. Select the History tab. Review the recent events at the top.
   Then choose a printer, outcome, date range, or part of a job
   name, and select Search. Dates are interpreted
   as UTC. Leave a filter blank to include all values for it. If
   you change a filter, the dashboard shows "Filters changed" until
   you select Search again. Select Clear filters to return to all
   history.

3. Use Previous and Next below the print-run table to move through
   result pages. Recent events appear above the search filters and
   show the latest matching activity.

4. The line under "Print history" shows whether history is
   being saved. Green means recording. Amber means history is
   falling behind or nothing has been saved for 10 minutes;
   check that printers are reporting. A red, bold line and a
   "History not recording" chip in the header mean the database
   is unavailable. Live status keeps working; restart the
   container and check free disk space on the host. The line
   also states how long samples and runs are kept.

5. Select View timeline on a print run to see its progress over
   time. Shaded periods mark when the printer was paused (amber),
   in error (red outline), or offline (dashed outline). The
   summary lists samples, recorded span, progress, interruptions,
   and peak nozzle temperature. Select Show recorded samples to
   read every value as a table. The timeline shows at most 500
   samples. Samples older than the sample retention period are
   deleted, so older runs show a message instead of a chart.
   Close the window with Close, Esc, or by clicking outside it.

6. History begins when this version is installed. It cannot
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
  /api/status/history/export.csv?kind=runs
  /api/status/history/export.csv?kind=events

The runs and events endpoints accept `printer_id`, `from`, `to`,
`q`, `page`, and `page_size`. Runs also accept `outcome`.
Events also accept `state` and `type`. CSV exports use the same
printer, date, and job-name filters; run exports also accept
`outcome`, and event exports accept `state` and `type`. Use an
ISO date such as `2026-12-01` for date filters. Pages contain at
most 100 records; each run's sample endpoint returns at most 500
samples. CSV files are UTF-8 with a spreadsheet-compatible BOM,
have one header row, and neutralize formula-like text cells.
Each download is limited to 10,000 rows; narrow the filters if
the server rejects a larger export. On the History screen, the
export buttons stay disabled while results load, after a failed
search, and when more than 10,000 rows match. Keep port 8080 restricted to
the trusted LAN. These endpoints do not require a login and must
not be exposed to the public internet.

LIVE STATUS SCREEN
------------------

The header shows how many printers are online and lists any
printers with errors, paused jobs, or no reports. Error cards have
a solid red outline, paused cards a dashed amber outline, and
offline cards a dark dashed outline with "Not reporting".

Use Card size to choose Fit to screen (30 tiles fill one TV
screen; any printers beyond 30 scroll below), 4 per row, or
2 per row. The dashboard remembers the choice in that
browser.

If status updates stop, an amber banner shows the time of the last
good report and the reason. The cards are dimmed because they may
be out of date. The dashboard retries every 5 seconds; select
Retry now to try immediately.

EXPORT HISTORY TO A SPREADSHEET
-------------------------------
The History view can download print runs and events as separate
CSV files. Each file contains all records matching the selected
filters, not just the rows visible on the current dashboard page.

1. Open the dashboard and select **History**.
2. Choose any printer, outcome/state, date range, or job-name
   filters. Select **Search** to review the matching history.
   The export buttons always match the results last shown by
   Search. If you change a filter without selecting Search, the
   exports still use the previous results.
3. Select **Export print runs CSV** for one row per print run, or
   **Export events CSV** for lifecycle events.
4. The browser downloads the CSV file. Open it with Excel or
   another spreadsheet program. The first row contains column
   names; timestamps are UTC. The UTF-8 BOM helps spreadsheet
   programs display names correctly.
5. Each export can contain up to 10,000 rows. If it is larger,
   select a printer or narrower date range and try again.

On Windows PowerShell, you can also save a filtered export
directly to your Downloads folder. This example exports print
runs for printer 1 during December 2026:

     $url = "http://127.0.0.1:8080/api/status/history/export.csv?kind=runs&printer_id=1&from=2026-12-01&to=2026-12-31"
     Invoke-WebRequest -Uri $url -OutFile "$HOME\Downloads\printer-history-runs.csv"

The export contains the same sanitized history shown by the
dashboard. Job names and production history are private
operational data; store downloaded spreadsheets accordingly.

OPTIONAL GOOGLE WORKSPACE DRIVE UPLOAD
--------------------------------------

The host-side uploader can send a filtered CSV directly to a
pre-existing Google Workspace Shared Drive folder. It is an
operator-run command; it does not run in the background. The
dashboard container never receives Google credentials.

Ask the Google Workspace administrator to prepare the destination:

  1. Create or choose a restricted Shared Drive folder for printer
     history exports. Do not use a public folder or enable
     "Anyone with the link".
  2. In Google Cloud, enable the Google Drive API and create a
     service account for this uploader. Download its JSON key
     securely. If organization policy does not allow service
     accounts or keys, stop and ask the administrator for an
     approved authentication method; do not put credentials in
     this repository or in chat.
  3. Manually add the service account's email to the chosen Shared
     Drive with only the role required to create/update files.
     The uploader does not add members or change sharing access.
  4. Copy the folder ID from the Shared Drive folder URL. The
     uploader rejects targets that are not active Shared Drive
     folders.

On the Windows Beelink:

  1. Save the downloaded JSON key outside the repository and
     outside the Docker container. For example:

       %LOCALAPPDATA%\clue-print\google-drive-service-account.json

     Create the directory first if needed:

       New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\clue-print" | Out-Null

     Keep access limited to the dedicated dashboard Windows
     account and the administrator. Never upload this key to
     Google Drive.
  2. Open PowerShell and go to the repository folder:

       Set-Location C:\clue-print

  3. Create a separate Python environment for the optional
     uploader and install its Google Drive library:

       py -m venv "$env:LOCALAPPDATA\clue-print-drive-venv"
       $DrivePython = "$env:LOCALAPPDATA\clue-print-drive-venv\Scripts\python.exe"
       & $DrivePython -m pip install -r scripts\requirements-drive.txt

     Repeat the install step only when updating the uploader
     dependencies.
  4. Set the key and folder for this PowerShell window. Replace
     the example folder ID with the real ID from step 4 above:

       $env:GOOGLE_APPLICATION_CREDENTIALS = "$env:LOCALAPPDATA\clue-print\google-drive-service-account.json"
       $env:GOOGLE_DRIVE_FOLDER_ID = "REPLACE_WITH_SHARED_DRIVE_FOLDER_ID"

  5. Manually push a filtered CSV. This example uploads December
     print runs for printer 1:

       & $DrivePython scripts\upload_history_to_drive.py --kind runs --printer-id 1 --from 2026-12-01 --to 2026-12-31

     For lifecycle events, use `--kind events`; optionally add
     `--state printing` or `--type print_completed`. You can also
     filter runs with `--outcome completed` or search job names
     with `--q "part name"`. Omit optional filters to export the
     full retained range, up to 10,000 rows.
  6. The command reports whether it created, updated, or skipped
     the CSV snapshot. Open the configured Shared Drive folder
     in a browser and open the CSV with Google Sheets if desired.

On a Raspberry Pi, keep the service-account key in a private
file under the operator's home directory, not in the repository
or container. Create a private directory before copying the key
there, and restrict it to the operator:

     mkdir -p "$HOME/.config/clue-print"
     chmod 700 "$HOME/.config/clue-print"

After securely copying the downloaded key to the path below, set
its file permissions:

     chmod 600 "$HOME/.config/clue-print/google-drive-service-account.json"

Install the optional dependency in a separate virtual
environment and run the same uploader:

     cd ~/clue-print
     python3 -m venv "$HOME/.local/share/clue-print-drive-venv"
     "$HOME/.local/share/clue-print-drive-venv/bin/python" -m pip install -r scripts/requirements-drive.txt
     export GOOGLE_APPLICATION_CREDENTIALS="$HOME/.config/clue-print/google-drive-service-account.json"
     export GOOGLE_DRIVE_FOLDER_ID="REPLACE_WITH_SHARED_DRIVE_FOLDER_ID"
     "$HOME/.local/share/clue-print-drive-venv/bin/python" scripts/upload_history_to_drive.py --kind events --from 2026-12-01 --to 2026-12-31

DUPLICATE-PUSH PROTECTION
-------------------------

The uploader makes a snapshot for each export type and exact
filter set. Re-running the same export does not append another
copy of its rows: an unchanged CSV is skipped, and changed data
updates the matching file. A local lock prevents two uploads from
running at once on the same host. Only one host/operator should
push to a destination folder at a time. If Drive search is
incomplete or finds multiple matching files, the uploader stops
instead of creating another file. Resolve an existing duplicate
manually with the Workspace administrator before retrying.

Use the same filters when refreshing a snapshot. Different
filters intentionally create different files and can overlap in
their rows; do not combine overlapping snapshots as if they were
disjoint incremental records. The uploader never changes folder
membership or sharing permissions, and it does not retry an
uncertain upload automatically. If a command reports failure,
check the Drive folder and then rerun the same command; the
snapshot key prevents a repeated file for the same export.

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

     Set-Location C:\clue-print
     New-Item -ItemType Directory -Force .\history-backups
     $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
     docker compose exec -T clue-print python3 -m app.history_store backup "/app/data/backups/history-$stamp.sqlite3"
     docker compose cp "clue-print:/app/data/backups/history-$stamp.sqlite3" ".\history-backups\"
     Get-ChildItem .\history-backups

On a Raspberry Pi:

     cd ~/clue-print
     mkdir -p history-backups
     STAMP=$(date -u +%Y%m%d-%H%M%S)
     sudo docker compose exec -T clue-print python3 -m app.history_store backup "/app/data/backups/history-$STAMP.sqlite3"
     sudo docker compose cp "clue-print:/app/data/backups/history-$STAMP.sqlite3" ./history-backups/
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

     Set-Location C:\clue-print
     docker compose cp ".\history-backups\history-YYYYMMDD-HHMMSS.sqlite3" "clue-print:/app/data/restore.sqlite3"
     docker compose stop clue-print
     docker compose run --rm --no-deps clue-print python3 -m app.history_store restore /app/data/restore.sqlite3
     docker compose up -d
     docker compose exec -T clue-print rm -f /app/data/restore.sqlite3
     Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/status/history/health"

On a Raspberry Pi:

     cd ~/clue-print
     sudo docker compose cp ./history-backups/history-YYYYMMDD-HHMMSS.sqlite3 clue-print:/app/data/restore.sqlite3
     sudo docker compose stop clue-print
     sudo docker compose run --rm --no-deps clue-print python3 -m app.history_store restore /app/data/restore.sqlite3
     sudo docker compose up -d
     sudo docker compose exec -T clue-print rm -f /app/data/restore.sqlite3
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

      Windows: docker compose logs --tail=100 clue-print
      Raspberry Pi: sudo docker compose logs --tail=100 clue-print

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

12. OPERATOR REFERENCE: COMMANDS, ADMIN CONTROLS, AND THE INTERFACE
-------------------------------------------------------------------

HOW THE INTERFACE WORKS
-----------------------

The dashboard opens to a read-only screen built for a TV or
kiosk browser. A footer note reminds viewers that the page
cannot start, pause, stop, or change any printer.

Header. The top bar shows the clue-print logo,
a live farm summary,
attention chips, the last update time, view tabs, and the card
size control.

- Farm summary: A colored dot and count report how many
  configured printers are online, such as `24 printers
  online`. Offline printers are counted in the offline chip. If zero printers are online or status fails to load,
  the dot switches to its error state.
- Attention chips: Badges summarize printers that need
  attention in three categories: errors (`1 error` or `<N>
  errors`), offline (`<N> offline`), and paused (`<N> paused`).
  If history recording fails, an extra `History not recording`
  chip appears. When no printers need attention and history is
  not down, the area shows `No printers need attention`.
- Updated time and stale behavior: Normally the header
  reads `Updated <HH:MM:SS>` in local time. If more than
  15 seconds pass without a good report (three missed 5-second
  refreshes), the text changes to `Last update <HH:MM:SS>` with
  the elapsed age, the summary dot switches to error, and the
  printer grid dims so viewers know the cards may be outdated.

Stale-data banner and Retry now. Whenever live updates stop
for more than 15 seconds, or if the first fetch fails, an amber
status banner appears below the header. It displays the time of
the last good report (if any), the reason updates failed, and a
note that the dashboard retries every 5 seconds. Select Retry
now to request a fresh update immediately; the button is
disabled while a request is already running.

Live status, Schedule, and History tabs. Select Live status to
view the printer grid, Schedule for a read-only estimate of plate
queues and farm capacity, or History to search past jobs and
events. Schedule loads the latest cached plate tasks when opened
and can be refreshed with its button. It shows daily capacity,
the total printer-hours available over the next seven days,
gate risk, assigned printer queues, and unassigned or unmatched
plates. Switching away from Live status hides the Card size
control. When focus is on the tabs, press `ArrowLeft`,
`ArrowRight`, `Home`, or `End` to move between Live status,
Schedule, and History.

Camera snapshots and completion photos. Every printer card
includes a 640x360 preview frame. When `ENABLE_CAMERA_SNAPSHOTS`
is `false` (default), or before a real capture exists, the card
shows the cursed Benchy placeholder (`www/assets/cursed-benchy.jpg`).
When enabled (`true`), the sequential worker captures one direct
TLS (P1S) or RTSPS/ffmpeg frame at a time with bounded timeouts
and RAM-only live caching. Finished tiles show only the first
successful capture for that recorded print run (persisted in
SQLite table `print_completion_snapshots`, retained 30 days /
latest 50 per printer) and never substitute a running image.

Card size control. Visible on the Live status tab,
Card size offers three layouts:

- Fit to screen (default): starts with 6 columns and 5 rows on
  a 1080p or 4K TV. Rows grow to keep images and status readable;
  previews or larger fleets can require scrolling. Narrow
  screens fall back to ordinary scrolling cards.
- 4 per row: shows four larger cards per row.
- 2 per row: shows two large cards per row.

The choice is saved in that browser's local storage on that
screen, so reloads keep the selected layout.

Color scheme. The footer on all dashboard tabs
holds a Color scheme menu. Default is the original dashboard
look and is always the starting scheme. The other choices copy
the agy terminal color schemes:

- Adaptive: follows the screen's light or dark system setting
  and switches automatically when that setting changes.
- Dark and Light.
- Tokyo Night.
- Colorblind-friendly dark and light: state colors avoid
  red/green pairs (printing blue, finished purple, paused
  yellow, error orange). States still differ by badge symbol
  and card outline, not color alone.
- Solarized dark and Solarized light.

The scheme choice is saved in that browser's local storage,
like Card size.

Sound alerts. Next to the Color scheme menu is a Sound alerts
checkbox. It is off by default. When it is checked, the
dashboard plays short sounds when printers change state:

- A ring bell (the default notification tone) when a printer
  goes into Error, Offline, or Paused.
- A cheering crowd when a print finishes (Printing or Paused
  to Finished).

Each sound is under two seconds and plays at most once per
refresh, even when several printers change. Nothing plays for
the states already shown when the page loads. Checking the box
plays the bell once as a test. The choice is saved in that
browser's local storage. Browsers only allow sound after the
page has been clicked once, so a kiosk screen should get one
click after each reload, or start the browser with
`--autoplay-policy=no-user-gesture-required`. The sound files
are `www/assets/sounds/bell.mp3` and `cheer.mp3`. Rebuild them
with `python scripts/generate_sounds.py`.

Antigravity cursor. Next to Sound alerts is an Antigravity cursor
checkbox that toggles the low-CPU 30 FPS particle ring background
(`www/antigravity-cursor.js`). The preference is stored locally in
the browser, pauses when the tab is hidden, and renders statically
when reduced motion is requested.

Admin sign-in and maintenance tracking. The footer Admin button
opens a password-only dialog. There is no user name field. Signing
in lets an operator track internal printer Down/Active maintenance
status (with optional short notes and an audit log) and change the
local admin password. While signed in, each printer card also shows
an inline Mark Down / Mark Active button. Marking a printer Down
dims its card, displays its maintenance note, and excludes it from
active farm counts and Schedule capacity estimates. This sign-in
cannot start, pause, stop, or change printer hardware, and it
cannot turn camera hardware on. If the password is still the
default, the dialog says so without showing the password. Change
it before leaving the screen unattended. See LOCAL ADMIN PASSWORD
below.

Printer cards and states. Each card displays the printer
name and a state badge that pairs a symbol with a text label.
The dashboard uses six states:

- Error (badge symbol `!`): solid red card outline.
- Offline: dark dashed card outline. The card body explains
  the connection stage and a suggested local check.
- Paused: dashed amber card outline.
- Printing, Finished, and Idle: identified by their
  state badges.

For online printers (all states except Offline), a card
shows:

- Job: current job name, when reported.
- Progress and Remaining: progress bar, rounded percentage,
  and remaining time (only for Printing and Paused).
- Nozzle and Bed: rounded temperatures in degrees C.
- Loaded materials: AMS slot chips showing material type,
  sub-brand name, or `Empty`, with a left color bar matching
  each spool's hex color when present.

Connection diagnostics. Cards distinguish connecting, missing/invalid
serial, connection failure, rejected login, rejected MQTT
subscription, waiting for reports, failed initial P1S refresh,
and disconnected states. These are passive observations of the
existing MQTT client, not browser-triggered network tests.
Before the first report, a connected card says `No report`
instead of `Idle` and hides unreported readings. If a connected
printer has not reported for more than 120 seconds, it shows
`Reports delayed` with the last report age; displayed readings
are last-known values. This is separate from the browser's
15-second dashboard-fetch freshness warning. A quiet printer
is not necessarily disconnected.

History view. Selecting History opens the print-history
screen:

- Recording-health line: At the top of the view, a status
  dot and message report whether history is recording, when the
  last update was saved, and how many days samples and events
  are kept. It warns if more than 1,000 updates are queued or
  if nothing has been saved for over 10 minutes. If recording
  stops, it reports the error, notes that live status still
  works, and recommends restarting the container or checking
  free disk space.
- Filters: Filter by Printer, Print run outcome
  (`In progress`, `Completed`, `Failed`, `Stopped`,
  `Interrupted`, `Replaced`), Event state (`Printing`,
  `Paused`, `Finished`, `Error`, `Idle`, `Offline`), From
  (UTC) and Through (UTC) dates, and Job name
  contains (up to 120 characters). Job search matches partial,
  case-insensitive filenames: `bracket` finds
  `Bracket_v2_PLA.3mf`. Use `*` for any run of characters
  (`brack*pla`, `*.gcode`) and `?` for exactly one character
  (`bracket_v?_`). `%` and `_` are matched literally. From must not be after
  Through.
- Search vs. pending-filter note: Changing any filter does
  not update the tables automatically. The line `Filters
  changed. Select Search to update the results and exports.`
  appears until you select Search.
- Clear filters: Resets all filter fields to blank and
  immediately runs a search across all retained history.
- Export buttons: Export print runs CSV and Export
  events CSV download all records matching the last searched
  filters, not just the current page, up to 10,000 rows per
  file. Both buttons are disabled while history is loading,
  after a failed search, or when more than 10,000 rows match
  (narrow the printer or date range and select Search).
- Print runs table and pagination: Lists up to 50 print
  runs per page with `Started (UTC)`, `Printer`, `Model`,
  `Job`, `Outcome`, `Progress`, and a View timeline button.
  Use Previous and Next to move between pages. If older
  records expire while paging, the view jumps to the last valid
  page.
- Recent events table: Appears at the top of the History view,
  above the search filters, and shows the 20 most recent matching
  lifecycle events with `Time (UTC)`, `Printer`, `Event`, `State`,
  `Job`, and `Progress`.
- CSV export controls: Appear between Recent events and the search
  filters. Links remain disabled until a search completes and
  reflect the last searched filters.

Per-run "View timeline" window. Select View timeline on
any print run row to open a modal dialog showing that job's
recorded progress:

- Summary: Shows sample count, recorded span, start-to-end
  progress percentage, interruption counts (paused, error, and
  offline periods, or `None recorded`), and peak nozzle
  temperature.
- Progress chart: Plots progress from 0% to 100% over UTC
  time, with shaded background bands marking Paused,
  Error, and Offline periods. Point dots appear when a
  run has 80 or fewer samples.
- Show recorded samples: Expands a table of every plotted
  sample with `Time (UTC)`, `State`, `Progress`, `Remaining`,
  `Nozzle`, and `Bed`.
- Closing: Select Close, press `Esc`, or click outside
  the window on the backdrop. Focus returns to the View
  timeline button that opened it.
- Limits and expiration: Each timeline loads at most 500
  samples; if a run reaches 500 samples, a notice states that
  only the first 500 are charted. Detailed samples expire
  sooner than print-run summaries (90 days vs. 365 days by
  default). For an older run whose samples have expired, the
  window explains that no progress samples remain.

LOCAL PRINTER SETUP AND DIAGNOSTICS
-----------------------------------

Setup remains file-only. There is no web setup wizard, config
editor, reconnect button, or browser-triggered scan. Run these
standard-library Python commands from the repository folder.
On Raspberry Pi use `python3` instead of `py -3` for offline
checks. No extra Python packages are needed.

Validate the private inventory without network traffic:

     py -3 -m app.printer_diagnostics check --config .\config\printers.json

Checks cover positive unique IDs, required fields, missing or
invalid serials, duplicate IPs/serials, example credentials,
access-code whitespace, retired hardware, and approved target
subnets. Errors identify record positions, not credentials.
An empty inventory fails the check. Unknown models produce a
warning and use conservative passive-MQTT guidance. The
example inventory intentionally fails: replace its reserved
addresses and dummy credentials in your private file.

Profiles describe application behavior, not hardware detection:
P1S gets the existing approved info-only full-status request
on connection; X1C, X1E, H2D, H2C and X2D are passive
subscribers. Unknown models never enable refresh commands.
All profiles leave cameras disabled and never open other ports.
The loader normalizes recognized model whitespace/case; profiles do not
rewrite configuration or guess serials/access codes.

Optional TCP/TLS check, only on the approved dashboard host:

     py -3 -m app.printer_diagnostics check --probe --source-ip "<approved-host-main-ip>"

Replace the placeholder with the dashboard host's reserved
192.168.2.x address. The command binds to that local source
address; it does not choose another interface if binding fails.
This cannot verify that a DHCP reservation or firewall rule is
approved: the administrator must confirm both first. Do not
run network checks from another workstation or Pi without
approval under CONSTRAINTS.md. Targets must be host addresses
in 192.168.1.0/24 or 192.168.6.0/24; DNS names, other networks,
and network/broadcast addresses are rejected before probing.

Add `--printer-id 7` to test one configured printer, or
`--timeout 1` to set the per-stage timeout in seconds (default
2, allowed 0.2-5). At most eight probes run concurrently;
there is no inventory-size cap. Configuration errors prevent
all probing until fixed. A failed printer does not stop the
remaining probes.

A successful TLS check does not prove MQTT authentication,
subscription, printer identity, or telemetry. Like the existing
LAN service, it accepts self-signed certificates without
identity verification. No MQTT login, subscription, publish,
or credential transmission occurs in the diagnostic command.
Use the passive card diagnostics to distinguish login,
subscription and report failures. Edit secrets locally, protect
the file again, then restart the service when changes are ready.

Optional discovery, only when explicitly invoked by an operator:

     py -3 -m app.printer_diagnostics discover --subnet 192.168.6.0/24 --source-ip "<approved-host-main-ip>"

The only other accepted subnet is `192.168.1.0/24`. Discovery
checks 254 host addresses in one chosen subnet on TCP 8883
only, using the same source binding, timeout and eight-worker
limit. It sends no application payloads. There is no broadcast,
multicast, UDP, DNS discovery, scheduled scan or port override.
It never opens TCP 990, TCP 322, or a new firewall rule.
Results are local IP candidates, not confirmed printers or
detected models. No response does not prove absence. Review
candidates against the private inventory before manually
adding a record; discovery never writes a file.

Exit codes: 0 means offline checks passed, all selected TLS
probes passed, or discovery completed (possibly no candidates);
1 means configuration/probe failures or incomplete discovery
due to network errors; 2 means invalid options or unreadable
configuration. Run `--help`, `check --help`, or
`discover --help` for all options.

Useful next admin features (recommendations, not enabled):
sanitized support-bundle export, sustained-offline/stale-report
alerts with maintenance-window suppression, and a read-only
inventory reconciliation report. Keep these separate from
printer control, automatic configuration writes and network
policy changes.

COMMANDS
--------

Run host commands from the project folder containing
`docker-compose.yml` (`C:\clue-print` on Windows or
`~/clue-print` on Raspberry Pi). On Raspberry Pi, prefix
`docker compose` commands with `sudo` unless configured
otherwise. On Windows, run the Python commands below with `py`
in place of `python3`.

Build and start from local source (dashboard host). Builds
the image and starts or recreates the container in the
background:

     docker compose up -d --build

Pull prebuilt multi-architecture image (dashboard host).
Downloads the latest published image from GHCR (preferred on
Raspberry Pi):

     docker compose pull

Start or apply environment changes (dashboard host). Starts
the service using the current image and recreates the container
if `docker-compose.yml` environment variables changed:

     docker compose up -d

Restart the running service (dashboard host). Reloads
`./config/printers.json` without rebuilding the image:

     docker compose restart clue-print

Stop the service (dashboard host). Stops the container
without removing it or its volumes (required before a history
restore):

     docker compose stop clue-print

Stop and remove the container (dashboard host). Preserves
the host config and `history-data` Docker volume. Never pass
`-v`, which deletes Docker volumes including history data:

     docker compose down

Check container status and logs (dashboard host). Shows
service state or the last 100 log lines (keep logs private):

     docker compose ps
     docker compose logs --tail=100 clue-print

Lock printer config NTFS permissions (dashboard host,
Windows PowerShell). Removes inherited ACLs on `printers.json`
and grants read-only access to the service account plus full
control to `NT AUTHORITY\SYSTEM` (CONSTRAINTS SEC-05). Both
parameters default to the values shown:

     .\scripts\lock_config_acl.ps1 -ConfigPath "C:\clue-print\config\printers.json" -ServiceAccount "clue-print-dashboard"

Run read-only Beelink MINI S12 host pre-flight check (dashboard
host, Windows PowerShell). Inspects OS, CPU/RAM/disk headroom,
WSL 2 `.wslconfig` memory cap, Docker engine, AC sleep/hibernate
settings (OPS-04), network interfaces (NET-02), and `printers.json`
JSON/NTFS ACL status (SEC-05) without changing anything or printing
credentials:

     .\scripts\check_beelink_preflight.ps1

Validate printer config JSON (dashboard host). Checks
syntax without verifying printer credentials.

Windows PowerShell:

     Get-Content .\config\printers.json -Raw | ConvertFrom-Json | Out-Null

Raspberry Pi / Linux (plus setting private file permissions):

     python3 -m json.tool config/printers.json > /dev/null
     chmod 600 config/printers.json

Back up the history database (runs `app.history_store`
inside the running container, invoked from the dashboard host).
Creates a WAL-consistent SQLite backup, verifies schema version
and `PRAGMA integrity_check`, and copies it to the host:

     docker compose exec -T clue-print python3 -m app.history_store backup /app/data/backups/history-<stamp>.sqlite3
     docker compose cp clue-print:/app/data/backups/history-<stamp>.sqlite3 ./history-backups/

Restore a history backup (runs `app.history_store` in a
one-off container while the service is stopped, invoked from
the dashboard host). Validates the backup before atomically
replacing the live database and removing old WAL/SHM sidecars:

     docker compose cp ./history-backups/history-<stamp>.sqlite3 clue-print:/app/data/restore.sqlite3
     docker compose stop clue-print
     docker compose run --rm --no-deps clue-print python3 -m app.history_store restore /app/data/restore.sqlite3
     docker compose up -d
     docker compose exec -T clue-print rm -f /app/data/restore.sqlite3

Reset the local admin password (runs `app.admin_auth` inside
the running container, invoked from the dashboard host). There
is no user name. This restores the default password `password`.
It does not change printers, camera hardware, or
`printers.json`. Use it when the current admin password is
lost. On Raspberry Pi, prefix `docker compose` with `sudo`:

     docker compose exec -T clue-print python3 -m app.admin_auth reset-password

Change the local admin password from the console. The command
asks for the previous password and the new password and does
not display them. It refuses the change when the previous
password is wrong. Prefer the prompts. `--previous` and `--new`
work when a prompt is not possible, but they can be saved in
shell history:

     docker compose exec -it clue-print python3 -m app.admin_auth change-password

The same change is available from the Admin button after
signing in. That form also requires the previous password.

Track printer Down/Active maintenance status from the console
(runs `app.maintenance_store` inside the running container,
invoked from the dashboard host). Changes are saved to the
internal SQLite maintenance database and appear on the dashboard
and Schedule view immediately without restarting the container:

     docker compose exec -T clue-print python3 -m app.maintenance_store list
     docker compose exec -T clue-print python3 -m app.maintenance_store set-down 1 --reason "Nozzle clog"
     docker compose exec -T clue-print python3 -m app.maintenance_store set-active 1 --reason "Replaced nozzle"
     docker compose exec -T clue-print python3 -m app.maintenance_store log --limit 20

Manually upload a history CSV to Google Drive (dashboard
host only, using a separate host Python virtual environment
with `scripts/requirements-drive.txt` installed). Per
CONSTRAINTS OPS-05, this command is manual only, never
scheduled, and never run inside the container. It locks local
runs, validates the CSV, verifies the target is an active
Shared Drive folder, and creates, updates, or skips the
matching snapshot without changing sharing permissions:

     & $DrivePython scripts\upload_history_to_drive.py --kind runs --printer-id 1 --from 2026-12-01 --to 2026-12-31

Set up `$DrivePython`, the key path, and the folder ID first
as described in OPTIONAL GOOGLE WORKSPACE DRIVE UPLOAD. On a
Raspberry Pi, use the virtual environment's `python` path
shown in that section.

Supported flags from `scripts/upload_history_to_drive.py`:

- `--kind {runs,events}` (required).
- `--folder-id` (defaults to `GOOGLE_DRIVE_FOLDER_ID`).
- `--credentials` (defaults to
  `GOOGLE_APPLICATION_CREDENTIALS`).
- `--api-url` (defaults to `http://127.0.0.1:8080`).
- `--printer-id` (positive integer).
- `--outcome` (`in_progress`, `completed`, `failed`, `stopped`,
  `interrupted`, `replaced`; `--kind runs` only).
- `--state` (`printing`, `paused`, `finished`, `error`, `idle`,
  `offline`; `--kind events` only).
- `--type` (`online`, `offline`, `print_started`, `paused`,
  `resumed`, `print_completed`, `print_failed`,
  `print_stopped`, `print_interrupted`, `state_changed`;
  `--kind events` only).
- `--from` and `--to` (UTC ISO date or timestamp).
- `--q` (job name substring, up to 120 characters).

Check read-only MQTT invariant (developer machine or CI,
repo root). Scans all Python files via AST to verify SEC-01
(at most one `.publish()` call, only in `app/mqtt_pushall.py`
with `# APPROVED:P1S_PUSHALL`):

     python3 scripts/check_readonly_mqtt.py

Run runtime security audit (dashboard host or developer
machine against a local running `clue-print` container
on `http://127.0.0.1:8080`). Verifies SEC-02, SEC-03,
SEC-04, and non-root execution: blocked routes return
403/404/405, host port 1984 is closed, the container runs
as a non-root UID, and canary secrets from
`config/printers.example.json` do not appear in
status/history responses, `docker logs`, or container
supervisor/nginx child logs:

     python3 scripts/security_audit.py

Fetch pinned upstream overlay (developer machine, bash).
Clones `neospektra/bambu-farm-monitor` at pinned commit
`255880c` into `.upstream_tmp` and deletes forbidden upstream
files (`scripts/install-windows.ps1`, `web/settings.html`,
`web/setup.html`) per SEC-03 for maintainer review:

     bash scripts/init_upstream_overlay.sh

Run automated tests (developer machine or CI, repo root).
Runs the pytest suite covering `test_admin_auth.py`,
`test_drive_uploader.py`, `test_farm_scale.py`,
`test_history_store.py`, `test_printer_diagnostics.py`,
`test_security_units.py`, `test_status_api.py`, and
`test_ui_kiosk.py`:

     python3 -m pytest

Run a single test module by path, for example:

     python3 -m pytest tests/test_status_api.py

ADMINISTRATOR CONTROLS
----------------------

All configuration, retention, and service changes are made on
the dashboard host, never through the web interface. No web
settings pages or configuration write APIs exist (CONSTRAINTS
SEC-03 and SEC-05).

Printer configuration file. Printer definitions live on the
host at `./config/printers.json` (`C:\clue-print\config\
printers.json` on Windows; `~/clue-print/config/printers.json`
on Raspberry Pi). Docker Compose mounts this file read-only
into the container at `/app/config/printers.json:ro`.

Only authorized administrators or operators using the dedicated
host account may edit `printers.json`. On Windows, NTFS ACLs
restrict the file to `clue-print-dashboard` (read-only) and
`NT AUTHORITY\SYSTEM` (full control) via
`scripts/lock_config_acl.ps1`. On Raspberry Pi, keep permissions
at `chmod 600`.

Each JSON object requires a unique integer `id` plus text
fields `name`, `model`, `ip` (`<printer-ip>`), `serial`
(`<printer-serial>`), and `access_code` (`<access-code>`) taken
from the approved inventory. Exclude retired printer *Freddie
Printz Jr.* (OPS-02). Never commit `printers.json` to Git or
edit `config/printers.example.json` with real data.

LOCAL ADMIN PASSWORD
--------------------

The dashboard has a password-only local admin sign-in. There is
no user name. Until it is changed, the password is `password`.
Change it from the Admin button, or with the console
`change-password` command. Both require the previous password.
The `reset-password` command is the recovery path back to
`password`. It must be run by someone who can already run
Docker commands on the dashboard host.

The password is stored as a salted hash on the `history-data`
volume at `/app/data/admin_password.json`. It is not written to
Git, API responses, or container logs. Recreating the container
does not reset it. Restoring a history backup does not change
it. Deleting the `history-data` volume removes the hash and
returns the password to the default; use the reset command
instead of deleting history.

Signing in does not allow printer control. A request to enable
camera hardware is still checked for admin permission and for a
true or false requested state. The API then refuses the
hardware operation while runtime compliance checks fail
(CONSTRAINTS SEC-04; cameras are not approved). A valid admin
sign-in does not remove those checks.

Admin routes. These are the only write routes. Mutating
requests must send the header `X-Admin-Request: 1`. The sign-in
cookie is `HttpOnly`, `SameSite=Strict`, and limited to
`/api/admin`. None of these routes return the password or its
hash.

- `GET /api/admin/session`: reports whether this browser is
  signed in.
- `POST /api/admin/session`: signs in with JSON `password`.
- `DELETE /api/admin/session`: signs out.
- `POST /api/admin/password`: changes the password. Requires a
  current sign-in plus JSON `previous_password` and
  `new_password`.
- `GET /api/admin/printers/maintenance`: returns configured
  printers with internal Down/Active status, reason, and recent
  maintenance log entries (requires admin sign-in).
- `POST /api/admin/printers/<printer_id>/maintenance`: marks a
  printer Down or Active in the local SQLite maintenance database
  with JSON `is_down` (true/false) and optional `reason` (max 160
  chars). Requires admin sign-in and `X-Admin-Request: 1`.
- `GET /api/admin/printers/maintenance/log`: returns recent
  maintenance audit log entries (requires admin sign-in).
- `POST /api/admin/services/camera`: checks admin permission
  and that `enabled` is true or false, then refuses to start
  camera hardware.

Five wrong sign-in attempts lock the web form for 60 seconds.
The console reset and change commands are not affected by that
lock. Changing or resetting the password ends existing admin
sign-in sessions.

Environment variables. Container settings are defined under
`environment` in `docker-compose.yml`. Variables read directly
by the Python code and their defaults:

- `MAX_PRINTERS` (default unlimited): optional cap on configured
  printers loaded by `api/status_api.py`. Leave it `unlimited`
  (OPS-01); `0` also means no cap, and a positive number refuses
  to start with more printers than that.
- `HISTORY_DB_PATH` (default `/app/data/history.sqlite3`):
  SQLite database path inside the container for print runs,
  events, and telemetry samples, backed by the `history-data`
  Docker volume.
- `MAINTENANCE_DB_PATH` (default `/app/data/maintenance.sqlite3`):
  SQLite database storing internal printer Down/Active status and
  maintenance audit log (sole source of truth for Down tracking).
- `STAGE2_DB_PATH` (default `/app/data/stage2_cache.sqlite3`):
  SQLite cache for read-only Drive Print DB and Asana plate tasks.
- `PHOTO_DB_PATH` (default `/app/data/completion_photos.sqlite3`):
  SQLite database storing bounded 640x360 completion photos when
  `ENABLE_CAMERA_SNAPSHOTS=true`, keeping `history.sqlite3`
  backups small and lock-free.
- `ADMIN_AUTH_PATH` (default `/app/data/admin_password.json`):
  salted admin password hash on the same volume. Leave it unset
  in normal operation. Do not point it at a Git-tracked file.
- `HISTORY_ACTIVE_SAMPLE_SECONDS` (default `60`): seconds
  between routine telemetry samples while printing or paused
  (minimum `1`).
- `HISTORY_IDLE_SAMPLE_SECONDS` (default `300`): seconds
  between routine telemetry samples while not active
  (minimum `1`).
- `HISTORY_SAMPLE_RETENTION_DAYS` (default `90`): days to keep
  detailed telemetry samples before automatic cleanup
  (minimum `1`).
- `DRIVE_PRINT_DB_SHEET_ID` (default unset): read-only Google
  Sheet spreadsheet ID for the Drive Print DB cache.
- `DRIVE_PRINT_DB_RANGE` (default `Print DB!A:Z`): sheet tab and
  range used for the Drive Print DB cache.
- `ASANA_PROJECT_GID` (default unset): Asana project containing
  plate tasks. Used only for read-only ingestion.
- `ASANA_READ_PAT` (default unset): read-only Asana personal
  access token. Keep it separate from any future write token.
- `GOOGLE_APPLICATION_CREDENTIALS` (default unset): host-provided
  service-account JSON path for read-only Google Sheet access.
- `ASANA_WRITE_PAT` (default unset): write-capable token kept
  separate from `ASANA_READ_PAT`; no write route is enabled unless
  explicitly implemented and approved.
- `ENABLE_ASANA_WRITES` (default `false`): must remain false unless
  a human-approved completion write flow is enabled.
- `ENABLE_CAMERA_SNAPSHOTS` (default `false`): starts the sequential
  camera worker only when `true`; other values fail startup.
  Completion photos persist once per recorded run in the history DB;
  live snapshots remain RAM-only.
- `HISTORY_EVENT_RETENTION_DAYS` (default `365`): days to keep
  lifecycle events and finished print-run summaries before
  automatic cleanup (minimum `1`).

Additional container variables set in `docker-compose.yml`:

- `FLASK_DEBUG` (`0`): keeps Flask debug mode disabled.
- `PYTHONDONTWRITEBYTECODE` (`1`): suppresses `.pyc` files.
- `TZ` (`America/New_York`): container time zone.

Host-only environment variables read by
`scripts/upload_history_to_drive.py` (never passed into the
container):

- `GOOGLE_APPLICATION_CREDENTIALS` (no default): path to the
  Google service-account JSON key file on the host.
- `GOOGLE_DRIVE_FOLDER_ID` (no default): destination Google
  Workspace Shared Drive folder ID.

Changing retention or sampling rates. Edit the
`HISTORY_*` entries in `docker-compose.yml` on the host, save
the file, and recreate the container so the new environment
values take effect:

     docker compose up -d

Do not remove the `history-data` volume. Increasing retention
later cannot restore records already removed by automatic
cleanup.

Restarting after changes.

- After editing `config/printers.json`: validate JSON syntax,
  reapply permissions (`lock_config_acl.ps1` or `chmod 600`),
  and run `docker compose restart clue-print`.
- After editing `docker-compose.yml` environment variables: run
  `docker compose up -d`.
- After pulling or changing application code or `Dockerfile`:
  run `docker compose up -d --build` (or `docker compose pull`
  then `docker compose up -d` for a published release).

HIDDEN COMMANDS AND UNDOCUMENTED BEHAVIOR
-----------------------------------------

This dashboard has no hidden commands and no printer-control
routes. The footer Admin button is a password-only sign-in for
the local admin password. It is not a printer settings page.
`settings.html` and `setup.html` remain disabled. CONSTRAINTS
rules enforce this design:

- SEC-01: MQTT is read-only. At most one `.publish()` call
  exists (`app/mqtt_pushall.py`), limited to the info-only P1S
  `pushall` request.
- SEC-03: All `/api/config/*` routes, `settings.html`,
  `setup.html`, `POST /api/status/reconnect`, and
  `/api/status/mqtt-test/<id>` are removed or disabled.
- SEC-04: unused `go2rtc` binary and configuration are removed.
  Port `1984` remains unpublished and retired streaming API paths
  remain blocked. Optional camera snapshots use direct TLS/ffmpeg.
- SEC-05: Printer definitions come only from the mounted
  read-only host file.

Non-obvious behaviors that do exist:

Read-only GET API endpoints. The status and history routes
below are GET-only on `http://<dashboard-ip>:8080` and can be
opened directly in a browser or fetched with `curl` or
`Invoke-RestMethod`. The admin write routes are listed under
LOCAL ADMIN PASSWORD and cannot change printers:

- `GET /api/status/printers`: returns the sanitized live status
  JSON list for all configured printers (no query parameters).
  The `connection` object contains `code`, `label`, `detail`
  and `last_report_age_seconds` (null before the first report).
  These are passive diagnostics; no probe or scan is triggered.
- `GET /api/status/printers/<printer_id>`: returns sanitized
  live status JSON for one integer printer ID, or HTTP 404 (no
  query parameters).
- `GET /api/printers?group_by=model|location`: returns printer
  tiles grouped and stably sorted by model or location.
- `GET /api/printers/<printer_id>/snapshot.jpg`: cached
  640x360 JPEG with ETag/304, age, and stale response headers.
  Disabled, unknown, or missing captures return HTTP 404.
- `GET /api/farm/summary`: returns Down-excluded printing, idle,
  offline, and error counts plus a sorted list of prints expected
  to finish within the next hour.
- `GET /api/schedule`: returns a read-only estimate from cached
  Asana tasks, the Drive print catalog, configured printers, and
  live MQTT state (`days` 1–14, default 7), excluding printers
  marked Down in the internal maintenance database and including
  `sync_health` for Drive/Asana ingestion.
- `GET /api/status/sync/health`: returns Drive Print DB and Asana
  read-only sync timestamps, counts, and last error codes.
- `GET /api/status/history/health`: returns history writer
  availability, queue size, last recorded/cleanup times, and
  retention days; returns HTTP 503 when unavailable (no query
  parameters).
- `GET /api/status/history/runs`: returns paginated print runs.
  Query parameters: `printer_id`, `outcome`, `from`, `to`, `q`
  (max 120 chars), `page` (`1`–`100000`, default `1`),
  `page_size` (`1`–`100`, default `50`).
- `GET /api/status/history/runs/<run_id>/samples`: returns up
  to 500 chronological telemetry samples for one integer print
  run ID (no query parameters).
- `GET /api/status/history/events`: returns paginated lifecycle
  events. Query parameters: `printer_id`, `type`, `state`,
  `from`, `to`, `q` (max 120 chars), `page` (`1`–`100000`,
  default `1`), `page_size` (`1`–`100`, default `50`).
- `GET /api/status/history/export.csv`: downloads a UTF-8 CSV
  (with BOM and formula-safe cells) of up to 10,000 matching
  rows (HTTP 413 if exceeded). Query parameters: `kind` (`runs`
  default, or `events`), `printer_id`, `from`, `to`, `q`;
  `outcome` for `runs`; `state` and `type` for `events`.

For `from` and `to`, date-only values (`YYYY-MM-DD`) are
treated as UTC, and `to` includes the entire end date.

Keyboard shortcuts.

- Tab bar (Live status / History): `ArrowLeft` or
  `Home` selects Live status; `ArrowRight` or `End` selects
  History.
- View timeline dialog: `Esc` closes the window and returns
  focus to its opening button.
- History filters: pressing `Enter` in a filter input submits
  the search.

Saved browser preferences. The browser stores only one
setting, `localStorage` key `preferred-layout`, holding `auto`,
`4`, or `2`. Older saved values map automatically (`1x1`,
`2x1`, and `2x2` become `2`; `3x1` and `4x1` become `4`; other
values fall back to `auto`). If browser storage is blocked, the
chosen layout still works until reload.

Automatic refresh intervals and timeouts.

- Live status refreshes every 5 seconds with a 4-second request
  timeout.
- Freshness updates every 1 second; cards and header become
  stale 15 seconds after the last good report.
- History recording health refreshes every 60 seconds with a
  4-second timeout. It warns if more than 1,000 updates are
  queued or if no update has been saved for over 10 minutes.
- History search and timeline sample requests use a 12-second
  timeout.
- Server-side MQTT clients reconnect automatically with a
  1-to-60-second backoff.
- Printer report diagnostics warn after 120 seconds without
  telemetry; successful API fetches do not clear this warning.
- History retention cleanup runs on startup and at most once
  per hour when new updates are recorded.

Automatic refresh on reconnect and tab visibility. When a
background browser tab becomes visible again
(`visibilitychange`) or the device regains network connectivity
(`online`), the dashboard immediately refreshes both live
status and history health without waiting for the next timer
interval.

AGENT CONNECTOR (MCP)
---------------------

The image includes a read-only Model Context Protocol (MCP)
server so AI agents (GitHub Copilot, Claude, VS Code, and other
MCP clients) can read printer alert states and query the
history database. It uses only the Python standard library.

What it can and cannot do:
- It reads alert states from the same sanitized status API the
  dashboard uses, so no access codes, serials, IP addresses, or
  stream URLs are exposed (SEC-02).
- It opens the history database read-only. Writes, PRAGMA
  changes, ATTACH, and extension loading are rejected, and only
  one SELECT runs per call.
- It cannot control printers, publish MQTT, or change config.
- It opens no network port. The agent starts it through
  `docker exec` and talks to it over stdin/stdout, so only
  someone who can already run Docker commands on the host can
  use it.

Tools:
- `get_alert_states`: counts of online, offline, error, and
  paused printers, plus the printers that need attention
  (error, offline, or paused, the same states as the
  dashboard's attention chips). `include_all: true` also lists
  healthy printers.
- `recent_alert_events`: offline, paused, failed, stopped, and
  interrupted events from history. Options: `hours` (1-8760,
  default 24), `printer_id`, `limit` (1-500, default 100).
- `get_database_schema`: tables, columns, and indexes.
- `query_history_database`: one read-only SQL SELECT with `?`
  placeholders in `params`. At most 500 rows (`max_rows`,
  default 100) and 5 seconds per query.

Check it by hand. This should print one line of JSON naming
the clue-print server:

     '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}' | docker exec -i clue-print python3 -m api.mcp_server

Add it to an agent. Most MCP clients accept this entry (VS Code
uses a top-level `servers` key instead of `mcpServers`):

     {
       "mcpServers": {
         "clue-print": {
           "command": "docker",
           "args": ["exec", "-i", "clue-print",
                    "python3", "-m", "api.mcp_server"]
         }
       }
     }

For an agent on another computer, run the same command over
SSH: use `ssh` as the command and put `pi@<pi-address>` before
`docker` in the arguments. The container must be running; if
the dashboard is still starting, `get_alert_states` reports
that the status API is unreachable.

Agent setup and example tasks. docs/AGENT_TASKS.md has setup
commands for Grok Build, Gemini CLI, Claude, and Codex, plus
14 tested example prompts and queries: shift handoffs, failure
rates, flaky connections, utilization, temperature anomalies,
and job lookups. Cloud-hosted bots (the xAI API's remote MCP
tools and ChatGPT web connectors) can only reach servers on the
internet. Do not publish this connector to make them work.

Environment variables (already set inside the container):
- `CLUE_PRINT_STATUS_URL`: status API base URL. Default
  `http://127.0.0.1:5001`.
- `HISTORY_DB_PATH`: history database path. Default
  `/app/data/history.sqlite3`.
KEEPING THIS REFERENCE CURRENT
------------------------------

Update this section in the same change whenever a command,
flag, environment variable, configuration path, API route,
query parameter, or screen behavior is added, removed, or
changed. Do not merge code or operational script changes that
leave this operator reference out of date.

13. PROJECT CREDIT
------------------

This is a hardened fork of neospektra's Bambu Farm Monitor by
jasontruby. The project also credits Anthony Buonfiglio, Lydia
Tuttle, Grok bot, and Gemini 4 Neon.