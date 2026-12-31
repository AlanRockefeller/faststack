# What's New

<!--
The short version of ChangeLog.md. FastStack shows it when an update is
available: every version newer than the one installed.

For each version: at most 9 lines, about 100 characters each, most interesting
first, in plain words, without Markdown. Only what someone would update for;
everything else goes in ChangeLog.md alone. Rename "Unreleased" to the version
number at release time (build-release.sh checks for it).
-->

The highlights of each version. Every change is listed in the
[full changelog](ChangeLog.md).

## Unreleased

- Shift+Enter stacks your marked photos with OpenFocus and opens the result in your image editor.
- Picking a grey spot for white balance now gives the right color in the whole photo, not only there.
- Photographed a ColorChecker? The new Chart button sets white balance from it, for a whole batch too.
- Rebuild Batch From RAW: new JPGs from the RAWs, using the color chart if you applied one.
- Restack Current Stack (Actions menu): send a stack you already ran to the focus stacker again.
- RAW editing: raising Exposure keeps detail in bright areas instead of blowing them out too early.
- Folders with ratings from older FastStack versions open much faster on a network drive.

## 1.7.3 (2026-12-28)

- Folders on a network drive open without freezing, and OM System / Olympus thumbnails load faster there.
- Moving between photos and launching stacks no longer freezes on slow network drives.
- Editing feels quicker on computers with many cores: sliders and auto adjust redraw much faster.
- Ctrl+Z brings the photo back sharp, and out of the batch if editing put it there.
- Saving an edit keeps ratings, keywords and captions from Lightroom, and the photo's full color detail.
- Auto-Level Batch no longer loses unsaved edits or touches photos outside the batch.
- Ctrl+Z stops a permanent delete that is still running.
- Permanent delete works when the disk is full (except on FAT, exFAT and some network drives).

## 1.7.2 (2026-12-26)

- Holding Shift+arrow now shows the photos flying past instead of a frozen picture.
- Windows: a proper installer, with Start menu entry, easy upgrades and clean uninstall.
- iNaturalist upload: name plants, animals and other life too, not only fungi.
- FastStack has an icon.

## 1.7.1 (2026-12-23)

- Improve Stack: redo an in-camera focus stack several ways and pick the best result.
- RAW editing now starts out looking like the camera's JPG, and rescues much more highlight detail.
- Darken or calm just the background: the new Bkgd button selects it for you.
- White balance: Pick a grey spot in the photo, or press W to redo a badly off photo from its RAW.
- Ctrl+Shift+C copies the photo itself, ready to paste into a chat, email or editor.
- iNaturalist upload: identify with Codex, fill in missing locations, leave photos out.
- Saving from Photoshop or another editor now keeps a backup of your original.
- Windows: photos load faster, with nothing extra to install.
- New: a Linux download, and a short tour of FastStack (Help > Take the Tour).

## 1.7.0 (2026-11-18)

- iNaturalist upload: turn a batch of photos into observations, with ID suggestions and a map.
- Dodge & burn brush (Shift+D): paint exposure, contrast or color onto part of a photo.
- Stack brush: paint a cleaner frame back into an in-camera focus stack.
- Halo brush: paint over the halos that focus stacking leaves, and the background is rebuilt.
- Much better Highlights slider: brings detail back instead of just dimming.
- Smoother zooming, faster browsing and faster saving.
- Swap Mouse Buttons setting, for panning with the other button.
- Linux: photos on NTFS drives no longer show up twice.

## 1.6.9 (2026-09-12)

- Brightness and Contrast are gentler on very bright and very dark detail.
- Photos you already edited keep their look.

## 1.6.8 (2026-08-10)

- Auto levels (L) no longer washes out photos with dark backgrounds.
- Edits look sharp right away instead of blurry for half a second.
- Smoother browsing while holding an arrow key, and a faster start.
- Windows: menus and text no longer turn tiny after the computer sleeps.
- Update notices are a small bar instead of a pop-up window.
