# FastStack

# Version 1.7.3 - December 28, 2026

# By Alan Rockefeller

Ultra-fast, caching JPG viewer designed for culling and selecting RAW or JPG files for focus stacking and website upload.

This tool is optimized for speed, using `libjpeg-turbo` for decoding, aggressive prefetching, and byte-aware LRU caches to provide a fluid experience when reviewing thousands of images.

## What's New in 1.7.3

- **Slow network drives:** opening a folder, moving between photos and launching a stack no longer freeze the window on drives such as sshfs, and thumbnails of OM System and Olympus photos load with far less data.
- **Faster editing:** previews are drawn on up to 10 processor cores instead of one. On a 20-core computer, quick auto adjust on a 20 MP photo redraws almost four times faster; edits that were already quick gain less.
- **Saved edits keep more:** ratings, keywords and captions from Lightroom, and the photo's full color resolution.
- **Better undo:** `Ctrl+Z` brings the photo back sharp, takes it out of the batch if editing put it there, and stops a permanent delete that is still running.
- **Safer batches and deletes:** Auto-Level Batch keeps your unsaved edits and touches only the photos in the batch, and permanent delete works when the disk is full (except on FAT, exFAT and some network drives).

Highlights of earlier versions are in [WhatsNew.md](WhatsNew.md), and every change is in the [full changelog](ChangeLog.md).

## Features

- **Crop:** Added the ability to crop and rotate images via the cr(O)p hotkey (or right mouse click). It can be a freeform crop, or constrained to several popular aspect ratios.
- **Zoom & Pan:** Smooth zooming and panning. Each mouse-wheel step glides to the new size, keeping the point under the cursor in place.
- **Stack Selection:** Group images into stacks (`[`, `]`) and select them for processing (`S`).
- **Spark Line**: In grid view, a spark line is visible on each folder, so you can see how far you have gotten in uploading photos in each directory.
- **Helicon Focus Integration:** Launch Helicon Focus with your selected RAW files with a single keypress (`Enter`).
- **Instant Navigation:** Sub-10ms next/previous image switching, high performance decoding via `PyTurboJPEG`.
- **Drag & Drop:** Drag images to external applications. Press { and } to batch files to drag & drop multiple images.
- **Image Editor:** Built-in editor with exposure, contrast, white balance, sharpness, and more (E key)
- **RAW Editing:** Actions > Develop RAW opens the photo's RAW file in the same editor (needs RawTherapee). It starts out looking like the camera's JPG, but can bring back far more detail in highlights and shadows. The JPG is left alone: the result is saved next to it as `<name>-developed.jpg`.
- **Dodge & Burn:** Paint any compact-editor slider (exposure, contrast, shadows, white balance, vibrance, color mix…) onto part of the photo (Shift+D). Strokes fill a mask up to one coat, so you can touch up a mask's edge without strengthening it; tick "Build up" to make each stroke add another coat instead; strokes are kept as layers you can re-edit, hide, or delete.
- **Stack Paint:** For in-camera focus stacks (`... stacked.JPG`), paint any of the stack's input JPGs - or the stack output itself - back over the stacked photo, e.g. to restore a clean background or fix stacking halos. Each input is aligned to the stack automatically, the brush circle previews what a click will paint, and global edits and dodge & burn apply to the painted pixels too.
- **Halo Removal:** The compact editor's "Halo" brush removes the halo a focus stack leaves around a subject: paint loosely over it and FastStack rebuilds the background there with the LaMa inpainting model, leaving the in-focus subject alone. The model (about 230 MB) is downloaded only after you agree, the first time you press Halo, and runs offline.
- **Background Selection:** The compact editor's "Bkgd" button selects the background by estimated depth, as a dodge & burn layer: an Amount slider sets how much of the scene, back to front, is selected, the sliders then change only that part, and the brush adds to or removes from the selection. The depth model (Depth Anything V2 Small, about 100 MB) is downloaded only after you agree, the first time you press Bkgd, and runs offline.
- **Quick Auto Adjust:** Press `l` for quick auto-levels, `L` for auto white balance + auto-levels together, `A` for auto white balance, `-`/`_` to keep adjusting the highlight/white side in 14-point steps, and `=`/`+` to adjust the shadow/black side in 7-point steps. These update the live in-memory edit session immediately and save once when you navigate away, start a drag, or explicitly save. Auto-levels treats its clip threshold as a budget (a few already-clipped specular pixels won't disable the stretch), brightens underexposed midtones toward a configurable target, and rolls off stretched highlights smoothly instead of hard-clipping them. Auto white balance analyzes only the cropped area, fades its correction when the scene lacks reliable neutrals, and damps magenta/green corrections so foliage isn't mistaken for a color cast. The midtone target, channel clip budget, highlight rolloff, export dithering, and tint correction strength are all adjustable in Settings.
- **Improve Stack:** Actions > Improve Stack takes a focus stack your camera made ("... stacked.JPG") and stacks its input frames again with OpenFocus, several ways, in the background, on one photo or the whole batch. Flip between the versions with `V` and keep the best with `Ctrl+Enter`. The version made from the RAW frames can then be edited in 16-bit in RAW mode.
- **iNaturalist Upload:** Actions > iNaturalist upload groups the batched photos into observations by time and GPS, identifies each with MycoMap Vision (or with Codex, when the Codex CLI is installed and signed in), names plants, animals and other life that is not a fungus, lets you split, merge or drag photos between observation cards, leave photos out, place GPS-less finds on an OpenStreetMap map (many at once if you like), and uploads them to your iNaturalist account. It corrects for a camera clock set to the wrong time zone, and photos of a find you already put on iNaturalist (from your phone, say) can be added to that observation instead of making a duplicate.
- **Photoshop / GIMP Integration:** Edit the current image in Photoshop or GIMP (P key). Photoshop gets the RAW file when one exists; GIMP gets the JPG. If the editor saves over the JPG, the original is kept as a backup.
- **Image Filtering:** Filter images by filename
- **Theme Support:** Toggle between light and dark themes
- **Delete & Undo:** Move images to recycle bin (Delete/Backspace) with undo support (Ctrl+Z)
- **Has Memory:** Starts where you left off, tells you which images have been edited, stacked and uploaded.
- **RAW Pairing:** Automatically maps JPGs to their corresponding RAW files (`.CR3`, `.ARW`, `.NEF`, etc.).
- **Configurable:** Adjust cache sizes, prefetch behavior, and Helicon Focus / Photoshop paths via a settings dialog and a persistent `.ini` file.
- **Accurate Colors:** Uses monitor ICC profile to display colors correctly.
- **RGB Histogram:** Pressing H brings up a RGB histogram which is designed to show even a little bit of highlight clipping and updates as you zoom in.
- **Full Screen Mode:** Pressing F11 enters full screen mode - Esc/F11 exits.

## Installation

### Download a build (Recommended)

Most users should grab a prebuilt **Windows**, **macOS** or **Linux** build — no
Python setup required. Download the latest release for your platform from the
[GitHub Releases](https://github.com/AlanRockefeller/faststack/releases) page:

- **Windows:** Download `FastStack-windows-x64-setup.exe` and run it. It needs
  no administrator rights, adds FastStack to the Start menu, and upgrades an
  installed version in place. To run FastStack without installing it, download
  the portable `FastStack-windows-x64.zip` instead, unzip it, and run
  `FastStack.exe`. See
  [Installing FastStack on Windows](docs/install/INSTALL-Windows.md).
- **macOS:** Download the macOS ZIP archive, extract it, and move FastStack to
  your Applications folder. On first launch you need to right-click the app
  and choose **Open** to bypass Gatekeeper.
- **Linux (x64):** Download `FastStack-linux-x64.tar.gz`, extract it, and run
  `FastStack/FastStack`. It needs a distribution with glibc 2.39 or newer
  (Ubuntu 24.04, Debian 13, Fedora 40, current Arch); on older ones, install
  from source. See [Installing FastStack on Linux](docs/install/INSTALL-Linux.md).

FastStack checks GitHub Releases for newer versions when update checks are enabled in Settings.

### Install from source

Power users can install from source. FastStack supports Python
3.11 through 3.14; release builds are tested and packaged with Python 3.14.10.

#### macOS

1.  **Install Python 3.14 (via Homebrew):**

    ```bash
    brew install python@3.14
    ```

2.  **Create and Activate a Virtual Environment:**

    ```bash
    python3.14 -m venv venv
    source venv/bin/activate
    ```

3.  **Install FastStack:**

    ```bash
    # From source directory
    python -m pip install -U pip
    python -m pip install .
    ```

4.  **Run:**
    ```bash
    faststack
    faststack --loupe /path/to/photos  # start in loupe view, skip initial thumbnails
    ```

#### Windows / Linux

```bash
python -m venv venv
# Activate venv (Windows: venv\Scripts\activate, Linux: source venv/bin/activate)
pip install .
faststack
```

Start directly in single-image loupe view when you want faster startup on large
folders and do not need the thumbnail grid immediately:

```bash
faststack --loupe "C:\path\to\photos"
```

### Updating

FastStack checks GitHub Releases for newer versions when update checks are
enabled in Settings. For source or virtualenv installs, open the release page
from FastStack and update from the checkout:

```bash
git pull
venv/Scripts/python.exe -m pip install -e .
```

On Linux or macOS, use the Python executable from the active virtualenv:

```bash
git pull
python -m pip install -e .
```

Automatic installation is intentionally disabled for source/virtualenv installs
because a running Python app cannot reliably replace its own environment across
Windows, Linux, and macOS.

### Command Line Options

```text
faststack [options] [image_dir]
python -m faststack.app [options] [image_dir]
```

- `image_dir`: Optional directory of images to open. If omitted, FastStack uses
  the default directory set in Settings, else the last folder you had open,
  else prompts for one.
- `--loupe`: Start directly in single-image loupe view and skip the initial
  thumbnail grid refresh for faster startup on large folders.
- `--debug`: Enable verbose debug logging and timing information.
- `--debugcache`: Log one `[NAVTRACE]` line per image shown (cache hit or
  miss, decode timings, time from key press to the frame on screen) plus a
  summary after each burst of navigation, and show live cache stats in the
  footer.
- `--debugcache-trace`: Everything `--debugcache` logs, plus per-stage
  `[DBGCACHE]` timing lines from the decode, prefetch and image-provider
  code. Very verbose.
- `--debug-thumbtiming`: Enable thumbnail pipeline timing logs. Implies
  `--debug`.
- `--debug-thumbtrace`: Enable detailed thumbnail pipeline trace logs. Implies
  `--debug`.

### Windows Performance Note

The Windows download includes everything it needs. When FastStack is installed from source, `PyTurboJPEG` also needs the native `libjpeg-turbo` library (`turbojpeg.dll`).

- If `turbojpeg.dll` is installed, FastStack uses it automatically for faster JPEG decode and thumbnail generation.
- If it is missing, FastStack still runs, but falls back to Pillow and may feel slower on large folders.

Recommended install location:

- `C:\libjpeg-turbo64\bin\turbojpeg.dll`

FastStack also checks these optional environment variables if you installed it elsewhere:

- `FASTSTACK_TURBOJPEG_LIB`
- `TURBOJPEG_LIB`

Example:

```cmd
set FASTSTACK_TURBOJPEG_LIB=C:\path\to\turbojpeg.dll
faststack "C:\path\to\photos"
```

## Keyboard Shortcuts

- `Right Arrow`: Next Image
- `Left Arrow`: Previous Image
- `Shift+Right Arrow`: Jump forward 10 images in loupe view; hold to scroll quickly through the folder
- `Shift+Left Arrow`: Jump back 10 images in loupe view; hold to scroll quickly
- `Shift+D`: Dodge & burn brush in the compact editor. Sliders set the brush recipe; left-drag paints, right/Alt-drag erases, `[`/`]` brush size, Space+drag or middle-drag pans, Ctrl+Z undoes a stroke, `M` (or hold Ctrl) shows the mask, Esc leaves brush mode. The compact editor's "Stack" button (with its input dropdown) switches to stack paint, which uses the same brush keys; right/Alt-drag restores the stack there
- `G`: Jump to Image Number
- `Alt+U`: Jump to the last uploaded image
- `I`: Show EXIF Data
- `T`: Toggle between the thumbnail grid and single-image view
- `F11`: Toggle Fullscreen (Loupe View)
- `Space` (hold in loupe view): Show the original with the current crop, hiding other edits until released
- `S`: Toggle current image in/out of stack
- `V` / `Shift+V`: Compare the versions made by Actions > Improve Stack
- `Ctrl+Enter`: Keep the version shown (`Ctrl+Z` puts the old photo back)
- `X`: Remove current image from batch/stack
- `B`: Toggle current image in/out of batch
- `D`: Toggle todo flag - shows up red on the sparkline so you can see if you have flagged images to work on later
- `[`: Begin new stack group
- `]`: End current stack group
- `C`: Clear all stacks (Ctrl+Z restores them)
- `{`: Begin new drag & drop batch
- `}`: End current drag & drop batch
- Actions > Clear Batches: Clear drag & drop batch, after confirmation (Ctrl+Z restores it)
- `U`: Toggle uploaded flag. Photos you drag out are marked "Uploaded"; photos FastStack uploads to iNaturalist are marked "Uploaded to iNat"
- `F`: Toggle favorite flag
- `Ctrl+E`: Toggle edited flag
- `Ctrl+S`: Toggle stacked flag
- `Enter`: Launch Helicon Focus with selected RAWs
- `Shift+Enter`: Stack the marked stacks with OpenFocus (method B) in the background, save each result next to the photos, copy its path, open it in the image editor and show it. RAWs give a 16-bit TIFF plus a JPG of the same name for the photo list (`P` on that JPG opens the TIFF); photos without a RAW give a JPG. Needs OpenFocus as the Focus Stacker Path
- `P`: Edit in Photoshop or GIMP. Photoshop receives the paired RAW file when one exists (otherwise the JPG); GIMP always receives the JPG, since it cannot open RAW files directly. Asks first if FastStack edits are unsaved
- `R`: Open the paired RAW file in RawTherapee (uses the RawTherapee path from Settings, or `rawtherapee` on your PATH)
- `O` (or Right-Click): Toggle crop mode (Enter to apply crop to the live session, Esc to cancel)
- `Delete` / `Backspace`: Move image to recycle bin
- `Ctrl+Z`: Undo. If the current image has unsaved live edits (quick auto adjust, crop, editor sliders), the first press discards those; otherwise it undoes the last saved action (delete, saved edit, or clearing stacks/batches). A photo that was added to the batch because you edited it leaves the batch when its edits are undone, unless you also put it in the batch yourself
- `A`: Quick auto white balance (live session; saved on navigation, drag, or Ctrl+S)
- `Ctrl+Shift+B`: Quick auto white balance (alternate)
- `W`: RAW white balance. Develops the paired RAW with `rawtherapee-cli` using automatic white balance and saves it over the JPG (the camera JPG is kept as `-backup.jpg`; `Ctrl+Z` puts it back). On a photo that a color chart was applied to, it uses the chart's light instead. For casts too strong for `A`, such as flash shots. Unsaved edits are saved first; edits made while it runs are applied to the new JPG. Blown highlights get a second render with highlight compression. A green meter on the right of the status bar shows its progress
- `l`: Quick auto levels + vibrance (live session; saved on navigation, drag, or Ctrl+S)
- `L`: Quick auto white balance + auto levels + vibrance (live session; saved on navigation, drag, or Ctrl+S)
- `-`: Darken the current auto-adjust highlights/whites by 14 points in the live session
- `_`: Raise the current auto-adjust whites by 14 points in the live session
- `+`: Raise the current auto-adjust shadows/blacks by 7 points in the live session
- `=`: Deepen the current auto-adjust shadows/background by 7 points in the live session
- `E`: Toggle Image Editor
- `Esc`: Close active dialog, editor, cancel crop, or exit fullscreen
- `H`: Toggle histogram window
- `Ctrl+C`: Copy image path to clipboard
- `Ctrl+Shift+C`: Copy the image itself to the clipboard, to paste into other programs
- `Ctrl+0`: Reset zoom and pan to fit window
- `Ctrl+1`: Zoom to 100%
- `Ctrl+2`: Zoom to 200%
- `Ctrl+3`: Zoom to 300%
- `Ctrl+4`: Zoom to 400%

### Thumbnail grid

Press `T` (or use **Thumbnail View** in the Actions menu) to browse the folder
as a grid. Folders appear as tiles with a sparkline showing how far along you
are with uploads, edits, stacks, todos and batches in that folder.

- `Arrow keys`: Move the cursor
- `Enter` or click: Open the image in single-image view, or enter a folder
- `Space`, right-click, or `Ctrl+Click`: Toggle selection; `Shift+Click` selects a range
- `B`: Add the selected images to the batch
- `Delete` / `Backspace`: Move the selected images (or the cursor image) to the recycle bin
- `Esc`: Clear the selection, or return to single-image view
- Right-click a folder with no images to delete it. A completely empty folder is removed as soon as you choose **Delete empty folder**; a folder that still holds a few small leftover files (a `faststack.json`, for example) shows what is inside and asks before deleting. Folders that contain images show no menu

## Image Editor

Press `E` to toggle the image editor. It opens as a small floating panel (the
**compact editor**) docked to the right edge of the main window. Click the
expand button (⤢) in its header to switch to the **full editor**, a larger
dialog with the complete set of adjustments. Both edit the image currently
shown in the loupe.

### What it does

The editor applies a _live, non-destructive_ session on top of the current
image: nothing is written to disk until you save. The panel shows a live
histogram (overlay or per-channel R/G/B) and grouped adjustments:

- **Light** — Exposure, Brightness, Contrast, Highlights, Whites, Shadows,
  Blacks. Lowering Highlights darkens bright areas while keeping the detail
  inside them.
- **Color** — Temp (Blue/Yellow), Tint (Green/Magenta), and Vibrance (the full
  editor adds Saturation, Clarity, Texture, Sharpness, Vignette, and more).
- **Auto** buttons next to each group apply auto-levels or auto white balance.
- **Pick** (next to Color's Auto) sets white balance from a spot you choose:
  click it, then click something in the photo that should be white or grey (a
  grey card, a white wall, a colourless stone). The cursor shows a ring; `[` /
  `]` change its size, and the colour is averaged over the ring. Temp and Tint
  are set so that spot comes out neutral, replacing their previous values.
  Avoid blown-out highlights: a spot that is mostly clipped (or black) is
  refused and you can click again. `Esc` or a right click cancels.
- **Chart** (next to Pick) finds a 24-patch ColorChecker in the photo and sets
  Temp and Tint from its greys. See below.

Drag a slider to adjust it. **Double-click a slider** (or click its numeric
value) to reset that one control to 0. **Reset** clears every adjustment back
to the original.

### White balance from a color chart

Photograph a ColorChecker in the light you are working in, with all 24 patches
visible and in focus, then:

1. Open that photo and click **Chart** in the compact editor's Color section.
2. Put the photos taken in the same light in the batch and choose **Actions >
   Apply Color Chart to Batch**. It changes only their white balance.
3. Optional: **Actions > Rebuild Batch From RAW** makes new JPGs from the RAWs
   (needs RawTherapee), developed for the chart's light. This corrects strong
   casts better than editing the JPG. The new JPGs do not have the old ones'
   edits or crops. `W` does the same for one photo.

The chart is right only for the light it stood in. Photos taken in different
light, such as in the shade or with flash, need their own chart photo.

The chart's greys do not end up exactly neutral, on purpose. Taking all the blue
out of a photo made in the shade looks too warm, so Chart, the batch and `W`
take out all of a green or magenta cast but only 30% of the blue. To change
that, set `chart_strength` under `[awb]` in `faststack.ini` while FastStack is
closed: `1` makes the greys neutral, `0` leaves the blue as the camera had it.
**Pick** always makes the spot you click neutral.

FastStack also measures the camera's tone curve from the chart and keeps it for
that camera and picture mode (`camera_curves.json` in the app data folder).
Pick, Auto, Temp and Tint use it on photos edited later; without one they use a
typical camera curve.

`W` keeps using the chart on a photo it was applied to, and needs the chart
photo's RAW to still be there. For automatic white balance, undo with `Ctrl+Z`,
or press **Auto** in the COLOR section before `W`.

### Editing the RAW

If the photo has a RAW file and RawTherapee is installed, choose **Actions >
Develop RAW**. Developing takes a few seconds the first time; after that the
menu item reads **Edit RAW**. The photo looks like the camera's JPG to begin
with, and Highlights, Shadows, Exposure and white balance have much more to
work with.

The RAW and the JPG keep separate edits, and **Edit JPG** in the same menu goes
back. FastStack remembers which one you were editing when you return to the
photo. A RAW is only developed when you ask for it.

### Using the keyboard in the compact editor

While the compact editor has focus, the arrow keys are split so you can both
browse and adjust without reaching for the mouse:

- `Left` / `Right` — go to the previous / next image. (Any unsaved edits on the
  current image are committed first — see _Saving_ below.)
- `Shift+Left` / `Shift+Right` — jump backward / forward 10 images; hold to
  scroll quickly.
- `Up` / `Down` — raise / lower the **highlighted** slider. The highlighted row
  is tinted and outlined; Exposure is highlighted by default.
- **Click a slider's label** (or its value) to make it the highlighted slider
  that `Up`/`Down` will affect.
- `S` (or `Ctrl+S`) — save the current edits.
- `E` or `Esc` — close the editor (you'll be prompted if there are unsaved
  edits).
- `O` — toggle crop mode.

Other shortcuts work the same as they do in the main view even while the editor
is focused, including `B` (add to batch), `F` (favorite), `D` (todo), `I`
(EXIF), and `G` (jump to image). In short, the compact editor never traps the
keyboard — only the editor-specific keys above behave differently.

### Cropping

Press `O` (or right-click the image) to enter crop mode. Drag out a crop
rectangle, or drag the edges and corners of the existing one. The **Aspect
Ratio** panel in the top-left corner locks the box to Freeform, 1:1, 4:5,
1.91:1, 16:9, or 9:16, offers a **Grid** switch for alignment guides (the grid
defaults to on in rotate mode, but the switch can show or hide it at any time),
and a **Rotate** mode that straightens the image by dragging the handle below
the crop box. Press `Enter` to apply the crop to the live session or `Esc` to
cancel. You must apply or cancel a crop before you can save.

### Saving

Saving writes the edited result back to the JPG on disk. Before overwriting,
FastStack creates a `-backup` copy of the original file, so the unedited image
is never lost. You can save explicitly with `S`/`Ctrl+S` or the **Save**
button. When you are editing the RAW, the result goes to
`<name>-developed.jpg` instead, and neither the RAW nor the camera's JPG is
changed.

Edits are also committed automatically when you **navigate to another image**
or **drag the image out** of FastStack — so pressing `Left`/`Right` in the
editor saves the current image's pending edits before moving on. Closing the
editor with unsaved edits prompts you to discard or keep them.

### Undo and caveats

- `Ctrl+Z` first discards any unsaved live edits on the current image. Press it
  again to undo the most recent saved action: a saved edit (the image is
  restored from its `-backup` copy), a deletion (restored from the recycle
  bin), or a cleared stack or batch. The status bar says so when there is
  nothing left to undo.
- Saving RAW edits is not an undo step: reopen the photo to change its sliders
  and save again.
- The histogram, clip indicators, and live preview update as you adjust, which
  makes it easy to watch for blown highlights or crushed blacks (the clip
  counters turn hot when channels clip).

## Status Bar

The bar across the bottom of the window summarizes everything FastStack knows
about the current image. Items only appear when they are relevant, so you will
rarely see all of them at once.

### Left side — image identity

- **Image: N / M**: The position of the current image (N) within the folder, and
  the total number of images (M) after any active filter is applied.
- **Filename**: The file name of the image currently displayed.
- **EXIF brief**: A compact capture summary pulled from the image's EXIF data,
  shown as `ISO 800 | f/2.8 | 1/500s | 14:30:25` (ISO, aperture, shutter speed,
  and capture time). Any value the camera did not record is simply omitted.
- **Distance (`123 m`)**: When both the current and previous images contain GPS
  coordinates, this shows the straight-line distance, in meters, between where
  the two photos were taken. Hover over it for a reminder of what it means.
- **Directory path**: The folder currently being browsed (greyed out and
  shortened in the middle if long). Hover to see the full path.

### Center / right — status flags and badges

These appear only when the corresponding flag or condition is set on the image:

- **Stacked: \<date\>** (green): The image has been marked as stacked, with the date.
- **Uploaded on \<date\>** (green): The image has been flagged as uploaded. It
  reads **Uploaded to iNat** when FastStack uploaded it to iNaturalist.
- **Todo since \<date\>** (blue): The image is flagged as a todo for later work.
- **Edited on \<date\>** (green): The image has been flagged as edited.
- **Restacked on \<date\>** (cyan): The image has been flagged as restacked.
- **Favorite** (gold): The image is marked as a favorite.
- **Filter: "..."** (yellow): A search/filter string is active; only matching
  images are shown and counted.
- **Preloading bar**: A progress bar shown while images are being decoded and
  cached in the background.
- **Stack: ...** (orange badge): The stack group this image belongs to.
- **Batch: ...** (green badge): The drag-and-drop batch this image belongs to.
- **Variant badges**: When an image has multiple variants (e.g. JPG and a stacked
  result), clickable badges let you switch which variant is displayed. An italic
  hint describes what saving will do.

### Far right — modes, messages, and grid controls

- **Cache stats** (cyan, monospace): Live cache telemetry, shown only when started
  with `--debugcache`.
- **Saturation slider**: Adjusts display saturation; visible only in saturation
  color mode.
- **Status message**: Transient feedback such as save progress, crop prompts, and
  error notices. Turns green and bold while a save is in progress.
- **Grid controls** (grid view only): Shows the number of selected images and
  provides **Clear Selection**, **← Back**, **Refresh**, and **Single View**
  buttons.
- **Folder monitoring notice** (yellow): Shown when FastStack could not watch
  the folder for changes (for example on some network shares). Use **Refresh**
  in the grid to pick up files added or removed by other programs.

## Settings

Open **File > Settings...** The dialog has two tabs. **Save** applies every
change; **Cancel** (or `Esc`) discards them.

### General

- **Focus Stacker Path**: Helicon Focus executable, or OpenFocus's `main.py`
  (or its project folder). Used by `Enter` and the **Run Stacks** and
  **Restack Current Stack** menu items. `Shift+Enter` and **Improve Stack**
  need OpenFocus.
  On macOS you can pick the Helicon Focus app itself; it is found
  automatically when installed in Applications.
- **Image Editor Path**: Photoshop, GIMP or another editor for `P`. Recently
  used editors are offered in the dropdown.
- **RawTherapee Path**: `rawtherapee-cli` is used by **Develop RAW** (the
  RAW editing described above) and by `W`; `R` opens the GUI sibling.
  `W` uses your RawTherapee default RAW profile with white balance set to
  automatic. `awb_method` under `[rawtherapee]` in `faststack.ini` picks the
  method (`Auto`, or on RawTherapee 5.9+ `autold` for RGB grey and
  `autitcgreen` for temperature correlation), `awb_jpeg_quality` sets the
  JPEG quality (default 95), and `awb_highlights` controls the highlight pass
  (`auto` renders again with highlight compression when the first render
  clips; `off`; or a fixed strength 0-500).
- **Default Image Directory**: Opened at startup when no folder is given on
  the command line. Leave it empty to reopen the last folder you used.
- **Restack RAW Locations**: Where **Restack Source RAWs** looks for the input
  files of an in-camera stack: the root of your stacked photos plus one or
  more RAW source directories. Stack paint searches the same places.
- **Cache Size (GB)**: RAM budget for decoded images. More cache means fewer
  re-decodes when flipping back and forth. The dialog shows current usage. A
  new install gets an eighth of the computer's memory, from 1.5 to 6 GB.
- **Prefetch Radius**: How many images on either side of the current one are
  decoded ahead of time (default 20). Raise it for long held-key bursts.
- **Held-key Speed (FPS)** and **Held-key Image Quality**: How fast images flip
  while an arrow key is held, and the resolution used during the burst. The
  image you stop on is always upgraded to full display quality.
- **Editing Preview Resolution**: Size edits are rendered at while you drag a
  slider. *Match Window* is sharpest; a fixed size is faster on very large
  screens.
- **Optimize For**: *Speed* uses the fastest JPEG decode path; *Quality* uses
  the slower, exact one. Changing it re-decodes the images around you.
- **Theme**: Dark or light.
- **Swap Mouse Buttons**: Swaps what the left and right buttons do on the
  image (pan vs. crop, paint vs. erase), on thumbnails (open vs. select) and
  on the iNaturalist map. Buttons and menus are not affected. Off by default.
- **Check for Updates**: Lets FastStack tell you when a new release is on
  GitHub. Nothing is downloaded or installed automatically.

### Auto Adjustments

- **Auto Levels**: Clip Threshold %, Blacks Clip %, Whites Clip %, Strength (with an Auto
  option that backs off when clipping would be excessive), Auto Vibrance,
  Midtone Correction and its target, Channel Clip Budget, Highlight Soft
  Rolloff, and Export Dithering. These drive `l`, `L`, and the **Auto** button
  next to the Light sliders; every control has a tooltip explaining it.
- **Auto White Balance**: Algorithm (lab or rgb), Strength, Tint Correction,
  Warm Bias and Tint Bias, plus advanced luminance and RGB thresholds that
  decide which pixels count as neutral. These drive `A`, `L`, and the **Auto**
  button next to the Color sliders.

### Files FastStack writes

- `faststack.ini` holds the settings: `%APPDATA%\faststack\` on Windows,
  `~/.faststack/` on Linux and macOS. Logs go to a `logs` folder next to it
  when FastStack runs without a console. Whatever the programs FastStack
  launches print (OpenFocus or Helicon Focus, your image editor, RawTherapee,
  ExifTool) is included, each line prefixed with the program's name, such as
  `[OpenFocus] ...`.
- `faststack.json` in each image folder (the *sidecar*) records flags
  (uploaded, edited, favorite, todo...), stacks, batches, sort mode and the
  last viewed image. Several FastStack windows can share one folder safely.
- Deleted images move to an `image recycle bin` folder inside the folder you
  opened. FastStack offers to empty it when you quit.
- Saving an edit keeps the original as `<name>-backup.jpg` next to the image
  so `Ctrl+Z` can restore it.
