# Installing FastStack on Linux

FastStack for Linux is a `.tar.gz` file with the program and everything it
needs, for 64-bit Intel and AMD computers.

Official releases:
https://github.com/AlanRockefeller/faststack/releases

It needs glibc 2.39 or newer: Ubuntu 24.04, Linux Mint 22, Debian 13, Fedora 40,
or a current Arch. To check, run `ldd --version`. On an older distribution,
install from source as described in the README.

## Install FastStack

```bash
mkdir -p ~/.local/opt ~/.local/bin
tar -xzf ~/Downloads/FastStack-linux-x64.tar.gz -C ~/.local/opt
ln -sf ~/.local/opt/FastStack/FastStack ~/.local/bin/faststack
```

Then run `faststack`, or `faststack /path/to/photos`. If the command is not
found, `~/.local/bin` is not on your `PATH`; run
`~/.local/opt/FastStack/FastStack` instead.

## Add It to the Application Menu

```bash
mkdir -p ~/.local/share/applications
for size in 16 24 32 48 64 128 256 512; do
  install -Dm644 ~/.local/opt/FastStack/_internal/faststack/icons/faststack-$size.png \
    ~/.local/share/icons/hicolor/${size}x$size/apps/faststack.png
done
cat > ~/.local/share/applications/faststack.desktop <<EOF
[Desktop Entry]
Type=Application
Name=FastStack
Comment=Fast photo viewer and editor
Exec="$HOME/.local/opt/FastStack/FastStack" %f
Icon=faststack
StartupWMClass=FastStack
Categories=Graphics;Photography;
MimeType=inode/directory;
EOF
```

Keep the file name `faststack.desktop`: Wayland desktops find the window's icon
through it. When you run FastStack from source, the icons are in
`faststack/icons/` of the checkout.

## If It Does Not Start

Run it from a terminal to see the message. On X11, Qt may ask for
`libxcb-cursor`: `sudo apt install libxcb-cursor0` on Debian and Ubuntu,
`sudo dnf install xcb-util-cursor` on Fedora, `sudo pacman -S xcb-util-cursor`
on Arch.

## Updating FastStack

Quit FastStack, delete `~/.local/opt/FastStack`, and extract the newer file in
its place.

## Uninstalling FastStack

```bash
rm -r ~/.local/opt/FastStack
rm -f ~/.local/bin/faststack ~/.local/share/applications/faststack.desktop
rm -f ~/.local/share/icons/hicolor/*/apps/faststack.png
```

Settings stay in `~/.faststack`.
