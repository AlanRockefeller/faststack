# Installing FastStack on Windows

FastStack for Windows comes as an installer and as a portable zip file. Neither
is signed with a Microsoft-recognized publisher certificate, so Windows may show
a security warning the first time you open it. Only continue if you got the file
from the official FastStack release page or directly from someone you trust.

Official releases:
https://github.com/AlanRockefeller/faststack/releases

## What to Download

- **`FastStack-windows-x64-setup.exe`** is the installer, the right choice for
  most people. It adds FastStack to the Start menu and to Installed apps, and
  a newer installer upgrades it in place.
- **`FastStack-windows-x64.zip`** is the portable version. Nothing is installed:
  unzip it anywhere, a USB drive for example, and run `FastStack.exe`.

Both are the same program, for 64-bit Windows 10 (version 1809) and newer, and
both keep their settings in `%APPDATA%\faststack`, so you can switch from one to
the other without setting anything up again.

## Install with the Installer

1. Download `FastStack-windows-x64-setup.exe` and double-click it.
2. Choose whether you want a desktop shortcut, and click `Install`.
3. Leave `Launch FastStack` ticked to start it right away.

It installs for your user account only, in
`%LOCALAPPDATA%\Programs\FastStack`, and needs no administrator rights.

## If Windows Shows "Windows Protected Your PC"

Windows Defender SmartScreen may appear because this build is not signed.

1. Read the warning carefully.
2. If you trust where the file came from, click `More info`.
3. Click `Run anyway`.

FastStack should open after that.

## If Windows Shows a Smart App Control Block

Some Windows 11 computers have Smart App Control enabled. Smart App Control may
block unsigned apps and may not offer a `Run anyway` button.

If this happens:

1. Confirm that you downloaded FastStack from the official FastStack release
   page.
2. Open the Start menu.
3. Type `Windows Security`.
4. Open `Windows Security`.
5. Click `App & browser control`.
6. Click `Smart App Control settings`.
7. If Smart App Control is blocking FastStack and you choose to continue, turn
   Smart App Control off.
8. Open FastStack again.

Recent Windows versions allow Smart App Control to be turned back on after
installation, but this depends on your Windows version and organization policy.
If this is a work, school, or managed computer, you may need help from your IT
administrator.

Do not turn off Windows security features for software you do not trust.

## Start Using FastStack

When FastStack opens, choose the folder that contains the photos you want to
review. FastStack is designed for folders containing JPG files, and it can pair
matching RAW files automatically when they are in the same folder.

## Updating FastStack

Quit FastStack, download the newer `FastStack-windows-x64-setup.exe` and run it.
It replaces the installed version and keeps your settings and shortcuts. If
FastStack is still open, it asks you to close it first, so that no unsaved edit
is lost.

## Uninstalling FastStack

Open Windows `Settings` > `Apps` > `Installed apps`, find FastStack, and choose
`Uninstall`.

That removes the program and its shortcuts and nothing else: your photos, any
file of your own in the FastStack folder, and your settings all stay. To remove
the settings too, delete the folder `%APPDATA%\faststack`.

## Using the Portable Version

1. Download `FastStack-windows-x64.zip`.
2. Right-click it, click `Extract All`, then `Extract`.
3. Open the extracted folder and double-click `FastStack.exe`.

Keep `FastStack.exe` inside the extracted folder: it needs the other files
there. For a shortcut, right-click `FastStack.exe` and choose
`Show more options` > `Send to` > `Desktop (create shortcut)`.

To update, extract the newer zip file to a new folder and delete the old one. To
remove it, delete the folder.

## Building the Installer and the Portable Version

On Windows with Python 3.11 through 3.14, from a checkout of the source, with
[libjpeg-turbo](https://github.com/libjpeg-turbo/libjpeg-turbo/releases) (the
`vc-x64` installer) and [Inno Setup 6.6](https://jrsoftware.org/isdl.php) or newer:

```powershell
python -m pip install -e ".[bundle]"
python -m PyInstaller packaging/faststack.spec --noconfirm --clean
python packaging/build_installer.py
```

`dist\FastStack` is then the portable version, ready to be zipped, and
`artifacts\FastStack-windows-x64-setup.exe` the installer. Release builds of both
come from the `Build Executables` workflow on GitHub.
