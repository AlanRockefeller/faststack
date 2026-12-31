# ChangeLog

Todo: More testing Linux / Mac. Create Windows .exe. Write better documentation / help. Add splash screen / icon. Fix raw image support.

## Unreleased

- Shift+Enter (Actions > Stack and Edit) stacks the marked stacks with OpenFocus's method B in the background, one after another, without opening its window. Each result is saved next to the photos, its path is copied to the clipboard, it opens in the image editor, and FastStack shows it, listed right after the stack's last photo. A stack of RAWs is saved as a 16-bit TIFF, named like `PC276241_OpenFocusB_R8_S4.tif`, with a JPG of the same name for FastStack to show; P on that JPG opens the TIFF. Photos without a RAW give a JPG. As after P, the result counts as edited, and when the editor saves over its JPG, the original is kept as a backup and Ctrl+Z brings it back. The status bar shows the progress, with a ✕ to stop. A stack that fails, is stopped, or is cut short by quitting is marked again. FastStack stays on your photo if you have unsaved edits, a crop, the brush or a dialog open when a stack is done. It needs OpenFocus as the Focus Stacker Path in Settings. Shift+Enter used to do the same as Enter; in the grid it opened the photo.
- Actions > Restack Current Stack sends the stack that the photo on screen was part of to the focus stacker again: the same files, in the same order. It is greyed out in the thumbnail grid and on photos that were not stacked. FastStack now records in faststack.json which files each launch sent. For stacks sent by an earlier version it takes the neighboring photos that were stacked on the same day, so two such stacks with no photo between them are sent as one.
- Opening a folder on a network drive (such as sshfs) is much faster when its faststack.json has many old-style entries, written before entries included the file extension. FastStack looked up six possible file names for each entry, one after another, even in a folder without photos: over 10 seconds for 700 entries, on a connection with nothing else to do. It now lists the folder once.
- Setting white balance on a camera JPG (Pick, Auto, and the Temp and Tint sliders, brushes included) now allows for the camera's tone curve. Picking a grey spot corrected that spot but left a cast in darker and lighter areas, and the darker the grey, the more it overcorrected. In two photos of a ColorChecker, picking a grey now leaves between a quarter and a half of the cast it did. Edits saved by earlier versions keep the look they were saved with. On newly edited photos, the same Temp or Tint value looks somewhat different than before.
- New "Chart" button in the compact editor's COLOR section: finds a 24-patch ColorChecker in the photo and sets white balance from its greys. It takes out a green or magenta cast completely but only 30% of the blue, because a shade photo without any blue looks too warm; `chart_strength` under `[awb]` in faststack.ini changes that (1 for neutral greys). It also measures the camera's tone curve and remembers it for that camera and picture mode, for later white balance edits on photos without a chart. The whole chart must be visible and in focus.
- Actions > Apply Color Chart to Batch gives the photos in the batch the white balance of the chart you read last, and keeps their other edits. Use it for photos taken in the same light. On OM System and Olympus cameras it allows for frames that the camera balanced differently, such as with auto white balance; for other cameras it tells you how many to check.
- W uses the color chart on a photo that the chart was applied to: the RAW is developed for the light measured in the chart photo's RAW, with tones matched to the camera's JPG. On other photos W is automatic, as before.
- Actions > Rebuild Batch From RAW runs W on every photo of the batch that has a RAW, two at a time. It asks first, and says how many photos have edits or crops, which the new JPGs will not have. The old JPGs are kept as backups. The same menu item stops it.
- RAW mode: raising Exposure no longer blows out bright areas too early. FastStack copies the tone curve of the camera's JPG, but a photo without bright parts says nothing about the top of that curve, and the guess reached white up to about 1.5 stops too soon on an OM-1. Above the photo's own tones the curve now follows the camera's usual roll-off and reaches white where the sensor clips. On a dark frame raised by 3.9 stops, 5% of the photo is blown out instead of 19% (3% in the camera's own brighter JPG of the same scene). With the sliders at zero photos look the same as before. The roll-off was measured on OM-1 photos. Photos already developed keep their old curve; Actions > Re-develop RAW gives them the new one and keeps your edits.
- RAW mode no longer copies the brightness of a JPG that is not the camera's own, such as a stacking result saved under a frame's name. Such a photo could start out about a stop too bright. The look is then matched to RawTherapee's rendering of the RAW, as for a RAW without a JPG.
- Improve Stack: Exposure and white balance now act correctly on the RAW version in RAW mode. FastStack read OpenFocus's file with the wrong tone curve. With the sliders at zero that did not show, but raising Exposure brightened too much, the dark areas most of all, and Temp and Tint were about a quarter too strong. In a test stack raised by 2 stops, 32% of the photo is blown out instead of 41%. RAW versions made earlier keep the fault: run Improve Stack again. The RAW version now needs OpenFocus 2.1.3 or later; with an older one the other versions are still made.

## 1.7.3 (2026-12-28)

- Opening a folder on a slow network drive (such as sshfs) no longer freezes FastStack until the system says it is not responding. The window waited while the folder was read, and on a busy connection that could take minutes. The folder is now read in the background: the current one stays usable until the new one is ready, the status bar says "Opening ..." if it takes a moment, and clicking another folder meanwhile opens that one instead. A folder that cannot be opened now says why.
- Grid thumbnails on a network drive (Linux and Windows) load with far less data for JPGs from OM System and Olympus cameras: about 0.4 MB instead of the whole photo, using the 1600x1200 preview the camera stores in the file. For all photos there, two are read at a time, so that they do not hold up everything else on the connection.
- P (edit in image editor) with PhotoCraft as the editor: Olympus / OM System ORF RAWs open in PhotoCraft directly again, instead of as a TIFF developed by RawTherapee. PhotoCraft 0.24.6 and later decode them at full size in 16 bits, faster, with colours closer to the camera's JPG, and no 120 MB `-working.tif` is written. PhotoCraft does not correct lens distortion in ORFs yet, so wide-angle shots stay slightly bent there. Older versions of PhotoCraft open only the small embedded preview: update it. Canon CR3 still goes over as a developed TIFF.
- W (RAW white balance) on an Olympus / OM System ORF now uses the lens correction stored in the RAW, as the camera's JPG and RAW mode do. RawTherapee's lens database does not recognise some OM lenses (the 8-25mm for one), so wide-angle photos came out bent compared with the JPG they replaced. The render RAW mode takes its starting look from when there is no camera JPG to match uses it too.
- Moving between photos, marking a stack and pressing Enter on it no longer freeze FastStack on a slow network drive (such as sshfs) until the system says it is not responding. Each photo cost about 8 file lookups that the window waited for, and Enter opened the stack's files one after another. The lookups now happen in the background or are not needed, the files are checked all at once, and stacks are saved in the background.
- Enter on a stack says so when the focus stacker closes with an error right after starting, and shows its last message, such as a missing Python module. FastStack only said the stack was launched, and nothing appeared.
- Opening a folder with many subfolders on a network drive (such as sshfs) no longer freezes FastStack until the system says it is not responding. The grid read the photo counts of every subfolder, one after another, before showing anything. The folders now appear first and their counts fill in as they arrive, read 16 at a time.
- Linux: the file and folder pickers no longer read the files in the folder they show. Qt read the start of every file whose name does not tell its type, hidden ones such as ~/.git-credentials included, to choose an icon, which could set off security software. Such files may now show a generic icon and the type "Unknown". The folder picker shown at startup is now the same one as in Settings.
- Ctrl+Z on unsaved edits brings the photo back sharp. It came back as the small, soft picture used while browsing, and stayed that way until you moved to another photo. The same happened after discarding unsaved edits to open the photo in the image editor (P), after changing the color mode, the saturation or the decoder preference, and after batch auto levels.
- Ctrl+Z takes a photo back out of the batch when it was only there because you edited it. A photo you put in the batch yourself stays, and so does one that still has a saved edit.
- Editing previews are drawn faster on computers with many cores: most of the work now runs on up to 10 cores instead of one. Quick auto adjust on a 20 MP photo filling a 3800-pixel-wide window took about 490 ms to draw on a 20-core machine and now takes about 130. Edits that were already quick gain less. The pictures are identical.
- Holding an arrow key shows up to 30 photos per second on new installs (was 15), and still slows down by itself when photos cannot be decoded that fast. An existing install keeps its own setting: Held-key Speed (FPS) in Settings.
- Auto-Level Batch no longer throws away unsaved edits to the photo you are on: they are saved first, and the batch does not start if that fails. It also keeps to the photos that were in the batch when it started. Files that appeared or disappeared while it ran could make it change a photo outside the batch and skip one in it.
- Ctrl+Z during a permanent delete stops it. It said the delete was undone while the files went on being deleted. Photos already gone stay gone; the rest stay, and the ones that had gone to the recycle bin come back.
- Permanent delete works on a full disk. It copied every file in full first, so that a JPG is not lost when its RAW cannot be deleted; it now keeps that protection without using space, except on drives that cannot do so (FAT, exFAT and some network drives).
- Saving an edit keeps the JPG's XMP: ratings, keywords and captions from Lightroom and other programs were lost. If an older version already dropped it, changing the edit brings it back, as long as the -backup file is still there.
- Saving an edit keeps the JPG's color resolution. A 4:4:4 or 4:2:2 photo was saved as 4:2:0. Files saved from such photos are larger than before.
- EXIF put back after an external edit, and the capture time and location in an iNaturalist upload, no longer come from another photo of the same day. That happened to photos without EXIF whose names start with a date, such as "2024-08-12 14.33.05.jpg".
- The iNaturalist and MycoMap access tokens are no longer sent on when the server redirects to a different one.
- A faststack.json or faststack.ini with a damaged character in it no longer stops the folder from opening or FastStack from starting. As with other damage, the file is kept as a .bak and FastStack goes on without it.
- A faststack.ini saved by an editor that adds a byte-order mark keeps your settings. It was treated as damaged and replaced by the defaults.
- faststack.json keeps information this version does not know, such as what a newer FastStack stored. Saving used to remove it.
- The Actions menu scrolls when the window is too low for it. Improve Stack and Thumbnail View were cut off at the default window size.
- Settings: on macOS, a cache size, prefetch radius, held-key speed or white balance limit typed just before clicking Save was ignored.
- Shutter speeds longer than 30 seconds and shorter than 1/8000 are shown as they are. They read 30s and 1/8000s.
- Dragging the Saturation slider is lighter: it no longer writes the settings file and drops all decoded photos at every step.
- macOS: favorites, uploaded marks and other flags saved by an old FastStack version show again. One JPG was counted as two of the same name, so its old entry was set aside. Folders already opened on a Mac keep the old entry set aside.
- Lightroom catalog import: photos with capital letters in their names are marked now. The marks were written under names FastStack does not look up on Linux and macOS; if you imported there before, run the import again.
- Quitting with Ctrl+C in the terminal no longer hangs or crashes now and then. It closed the window in the middle of whatever FastStack was doing at that moment: if a frame was just being drawn, the two waited for each other forever, and during a resize it crashed. It now closes the window the way clicking X does.
- Actions > Duplicate Image on a photo that is already a duplicate numbers the copy: `photo_duplicate-2.jpg`, `photo_duplicate-3.jpg` and so on, instead of `photo_duplicate_duplicate.jpg`. Further copies of the original are numbered the same way (they were `photo_duplicate2.jpg`). A copy no longer gets a name that a RAW or JPG next to it already has: the two were taken for one photo, so deleting the copy could delete that RAW as well.
- Quitting from the grid no longer prints "Property 'onDisplaySizeChanged' of object ... is not a function" in the terminal now and then. Nothing was lost: the window was still being taken down after the part of FastStack it talks to.

## 1.7.2 (2026-12-26)

- Holding Shift+Left or Shift+Right shows photos all the way. The picture used to stand still while the keys were held, and only the last photo appeared: every step asked for a photo 10 further on, 30 times per second, and replaced the request before it was decoded, so none ever got to the screen. FastStack still moves at the same speed, but now decodes only as many photos as the computer can keep up with, a little ahead of where you are, and shows each one that is ready. Letting go stops on the photo you see, which then sharpens to full quality first. This also works in the compact editor and the histogram window.
- New: a Windows installer, `FastStack-windows-x64-setup.exe`. It installs for your user account without administrator rights, adds FastStack to the Start menu (and to the desktop if you like) and to Installed apps, upgrades an older installed version in place, and uninstalls without touching your settings, your photos or any file of your own. The portable `FastStack-windows-x64.zip` is still there.
- New: FastStack has an icon, on its windows, the taskbar, Alt+Tab, the shortcuts, the installer and the macOS app. For Linux, `docs/install/INSTALL-Linux.md` shows how to add it to the menu entry. The drawings are in `faststack/icons`; to change the icon, replace them and run `python packaging/make_icons.py`.
- The tour has a step about cropping, which acts out the right-button drag on the photo.
- iNaturalist upload: identify things that are not fungi. Each card has an "ID other life" button next to "ID with Codex", and the toolbar an "Identify all other life" button, which name plants, animals and other living things through MycoMap Vision's general life service, with the same Vision key. The name is filled in at the finest rank the photos support, and the likely genus and closest species are listed to pick from, without percentages, because the service gives none. "Identify all other life" asks about cards that have no answer yet and those Vision said are not fungi, unless you gave them a name of your own. iNaturalist's computer vision gives a second opinion: the card says whether it agrees, and names it is confident of that the answer lacks are listed to pick from, marked "iNat". For that, MycoMap sends up to 3 of the photos to iNaturalist using the iNaturalist account linked to your MycoMap account. Up to 5 photos per card are sent, with the location: FastStack asks iNaturalist which state or province it is in, because the service weighs the names by that (in MycoMap's tests the first name was right for 77% of insects with the state, 68% without). The list covers species recorded in the United States and Canada.
- iNaturalist upload: Codex gets the exact coordinates of a card, to help it tell species apart. They used to be rounded to about 10 km. For a card whose location is obscured or private on iNaturalist, Codex is told to keep the place out of the comment it writes.
- Saving an edit says "Image saved" again. It showed a yellow "Image saved; metadata is retained for retry." after nearly every save, although nothing was wrong: the photo's flags and slider settings were still being written in the background. The warning now appears only when writing them failed, and also when you open another folder and the last changes in the one you left could not be written.

## 1.7.1 (2026-12-23)

- New: Actions > Improve Stack stacks an in-camera focus stack ("... stacked.JPG") again from its input frames, several ways, so you can pick the best. It runs on the current photo, or on every in-camera stack in the batch, in the background, one at a time (about a minute and a half for 15 frames of 20 MP); the status bar shows the progress, with a ✕ to stop. It needs OpenFocus as the Focus Stacker Path in Settings, and the input frames where Restack looks for them. When a photo is ready, a bar appears under it: V and Shift+V (or the buttons) flip between the photo, the camera's stack, OpenFocus's methods B, C and DTCWT, and a stack of the RAW frames. The camera crops its stacks by about 13% each way and enlarges them again; the new versions show the whole frame, and the camera's version is drawn in its place in that frame so the picture does not jump. Ctrl+Enter keeps the version shown: it becomes the photo, the old JPG is kept as `-backup`, and Ctrl+Z puts it back and brings the versions back. Keeping "Camera", or "Discard all", leaves the photo as it is. Edits saved on the old JPG are not carried over, since the frame is different; they are in the backup. Actions > Next Improved Stack goes to the next photo waiting for a choice. Until you keep one, nothing in the photo's folder changes: versions are kept in FastStack's own data folder (`stack_versions`, about 160 MB per photo with the RAW version) and removed after 30 days if you never choose. FastStack notes which version you kept in `stack_picks.jsonl` in the same data folder, on your computer only. `methods` under `[stack_versions]` in faststack.ini chooses which versions are made.
- New: "Uploaded to iNat" is separate from "Uploaded". A photo FastStack uploaded to iNaturalist and saw arrive is marked "Uploaded to iNat" in the status bar, with an "iNat" badge in the grid, and View > Show Only and the filter dialog can list just those. "Uploaded" (U) also covers photos dragged out of FastStack or marked by hand, which were probably uploaded; everything marked before this version stays "Uploaded", since the two could not be told apart. A photo uploaded to iNaturalist counts as both, so existing filters and folder counts work as before. Clearing the flag with U clears both; pressing U again brings both back.
- New: a Linux download, `FastStack-linux-x64.tar.gz`, for distributions with glibc 2.39 or newer (Ubuntu 24.04, Debian 13, Fedora 40, current Arch), from the next release on. Installing it is described in `docs/install/INSTALL-Linux.md`. Programs started from a packaged FastStack (OpenFocus, RawTherapee, Codex) no longer inherit its library and Qt paths, which could make them load the wrong libraries.
- The Windows download now includes the TurboJPEG library, so photos decode at full speed without installing libjpeg-turbo separately. It was missing before, and FastStack used the slower Pillow decoder unless you had installed it yourself.
- Packaged macOS and Linux builds bring their own list of trusted certificates for computers where the system's is not found. Without one, everything that uses the internet failed with a certificate error: update checks, the iNaturalist upload, map tiles, and the halo-removal download.
- The update notice shows what is new since the version you have: a few plain lines per version, for every version in between, instead of the first lines of the release page. Its "Full Changelog" button opens the new version's changelog; it used to open the installed version's own, which did not list the new changes. The highlights are in `WhatsNew.md`, and release pages on GitHub show them too.
- The test suite runs on Linux for every pull request and every push to `main` and `test`.
- New: a tour for new users, a card in the corner of the window that goes through viewing, picking, editing, stacking and uploading in seven steps. The keys it describes work while it is open. It appears by itself on a new install only; Help > Take the Tour opens it at any time.
- New installs start with better-tested settings: gentler auto levels (clip threshold 0.005% instead of 0.1%, blacks 0.01%, automatic strength on), full-strength auto white balance (1.0 instead of 0.7), tighter grouping for iNaturalist (5 minutes and 22 m instead of 10 minutes and 100 m, location warning at 50 m), and an image cache sized from the computer's memory (an eighth of it, 1.5 to 6 GB, instead of always 1.5). Settings you already have are not changed.
- Improved stacks can be edited in 16-bit. The RAW version is stacked from the RAW frames at 16 bits per channel and given the camera stack's own tones and colours; keeping it also puts a `<stem>-linear.tif` next to the photo, and the photo then opens in RAW mode, with the RAW's range for Highlights, Shadows, Exposure and white balance. Edits are saved to `<stem>-developed.jpg`, as for any photo in RAW mode; Actions > Edit JPG goes back to the 8-bit JPG. Undoing the choice removes the `-linear.tif` and keeps a `-developed.jpg` you made from it: keeping the RAW version again opens it with those edits. Improving the same photo again and keeping another version sets an earlier `-linear.tif` aside as `-linear-backup.tif` (about 120 MB), next to the JPG's own backup, and Ctrl+Z puts both back.
- RAW mode (Develop RAW, Load RAW, and RAW-only photos) now edits a linear, wide-range develop of the RAW that starts out looking like the camera JPG, so Highlights, Shadows, Exposure and white balance have the RAW's full range to work with. RawTherapee develops the RAW once, flat and linear, as a 32-bit float file with nothing clipped: highlights above white and colours outside sRGB are kept. FastStack stores it as `<stem>-linear.tif` (16-bit float, about 146 MB for 24 MP, 122 MB for 20 MP). It also measures the camera JPG's tone curve, colour balance and saturation against the develop and saves them with it as the photo's starting "look", so with all sliders at zero the RAW looks like the JPG (about 6 to 7 levels mean difference on the test photos, against 7 to 10 for RawTherapee's Auto-Matched Curve). White balance and Exposure are applied before that look, in linear light, so they act like a RAW converter's sliders and do not shift the curve; highlights pushed above white by the look stay recoverable with Highlights; colours outside sRGB are pulled in towards grey at the same hue instead of being clipped. In RAW mode, Shadows is twice as strong as on a JPG, since the RAW has the shadow detail to lift. For a RAW without a JPG, or a JPG that is cropped, the look is measured against RawTherapee's Auto-Matched Curve render instead. A develop takes about 10 seconds for a 24 MP NEF (12 s for a RAW-only ORF, which needs a second render). Stack paint and halo removal stay JPG-only and say so in RAW mode. RAW-mode edits made with earlier versions (on `-working.tif`) are not carried over: the old `-working.tif` and `-developed.jpg` stay as they are, and saving new RAW edits replaces that `-developed.jpg`.
- RAW mode's starting point is closer to the camera JPG. In a blind test on 14 well-lit photos the camera's JPG was preferred in 39 of 55 comparisons (the RAW in 11), for two reasons that are now measured in each photo and matched. Crispness: the camera strengthens detail about 2 to 8 pixels wide, which left the RAW looking soft; the develop now gets the same strengthening, held back in smooth areas so noise is not sharpened, and its finest grain is quietened there. Colours: white balance and saturation were matched but hues were not, so greens looked brownish; a colour matrix fitted to the JPG now corrects them, counting every colour rather than every pixel (the remaining colour difference is about a quarter smaller on the less common colours; muted blue-greens are still a little weaker than the camera's). Wide-angle Olympus and OM RAWs now use the lens correction the camera stored in the file and are scaled to the JPG's frame: they used to be bent by up to 100 pixels against it. Developing takes about 4 seconds longer (20 MP). Photos already developed keep their old develop; Actions > Re-develop RAW makes a new one and keeps your edits. The RAW version of an improved stack gets the new colours, not the new crispness.
- RAW mode: switching to the RAW no longer throws away unsaved edits made to the JPG. They are saved to the JPG first, and the editor stays on the JPG until the develop is ready (also when you move to another photo while it develops: the develop finishes but the editor does not jump).
- RAW mode: the JPG's edits and the RAW's edits are kept apart. Saving in RAW mode writes `<stem>-developed.jpg` and keeps the RAW's sliders separately from the JPG's (under the developed JPG's own entry in faststack.json; for a RAW without a JPG, under the RAW's), so going back to the JPG reopens the JPG's own sliders, and going back to the RAW reopens the RAW's, also after restarting. The develop itself is never written to, so RAW saves no longer pile up a 120 MB `-working-backupN.tif` per save. RAW-mode saves make no backup and are not on the Ctrl+Z list, so Ctrl+Z after one undoes whatever came before it (often the save of the JPG's edits made when you switched to the RAW). Reopening the RAW shows its sliders, to change and save again. Deleting or replacing `-developed.jpg` outside FastStack keeps the RAW's sliders (the next RAW save writes it again).
- Actions > Re-develop RAW develops the RAW again (it used to just reload the old develop) and replays the RAW-mode edits on the new one, including slider changes made while it ran. The developed JPG is written again from the new develop when you leave the photo or save (when the develop finishes after you have left the photo: the next time you leave it after opening it in RAW mode).
- RAW development: RawTherapee may run for up to 5 minutes (was 60 seconds, too short for large RAWs on slow machines).
- RAW mode stays with the photo: coming back to a photo you edited in RAW mode reopens the RAW with its edits (dodge & burn included) instead of the JPG. Moving to another photo used to put the editor back on the JPG every time, so RAW edits looked lost although they were saved (in `-developed.jpg`). A photo opens in the mode you last chose for it in this session, otherwise in the mode of its newer saved edits (the RAW's or the JPG's), also after restarting. It opens in RAW mode only when its develop is already there: arriving at a photo never starts RawTherapee, also not on a RAW without a JPG while the editor is open: a RAW is only developed when you ask for it (Actions > Develop RAW, or opening the editor on a RAW without a JPG). A develop left behind by a deleted photo is no longer used for a new photo with the same file name when their RAWs differ in size. Drag-and-drop and the iNaturalist upload hand over each photo's own output by the same rule, whichever photo is on screen: the developed JPG for a photo edited as RAW, the JPG for one edited as JPG (each file once).
- Actions > Develop RAW reads "Edit RAW" once the RAW has been developed and switches to it (it used to read "Re-develop RAW" and develop it all over again), and "Edit JPG" in RAW mode, which goes back to the JPG and its own edits (the RAW's are saved first). The button in the editor's Source section does the same. Re-develop RAW is now an item of its own: the same RAW always gives the same develop, so it is only worth running after changing RawTherapee or its settings.
- Developing the RAW of a cropped JPG keeps the crop. When the RAW has no edits of its own yet, RAW mode starts from the JPG's crop, turn and straighten, and saves them to the developed JPG when you leave the photo. This needs the camera's own JPG: the `-backup` copy FastStack keeps when it first saves an edit to the JPG (without it, the RAW starts uncropped). To make that line up, the develop now always shows the camera JPG's whole frame, trimmed to it exactly, also when the JPG was cropped or turned in FastStack (it used to take the edited JPG's frame). A RAW that already has edits of its own keeps them.
- RAW mode shows the RAW in the loupe: arriving at a photo in RAW mode shows the RAW's render (also with the editor closed, or after restarting on the photo; the status bar says the RAW is being edited; a RAW-only photo shows its develop once it has one), it stays after closing the editor or saving, and zooming in shows the RAW at full resolution. Zoomed in, the loupe used to show the camera JPG instead, so highlights brought back in RAW mode could not be seen up close. Zoomed in, a change shows once its full-size render is ready (about half a second for 20 MP here), without a soft frame first.
- RAW mode: the editor's "Clipped" warning stays off (light above display white is what the RAW kept, for Highlights to bring back), saving a RAW-only photo stays on it instead of moving to its developed JPG, and the develop ignores any crop or resize in the RawTherapee profile or arguments set in Settings, so it always has the whole frame at full size. A camera JPG with an embedded colour profile other than sRGB (Adobe RGB) is converted to sRGB before the look is fitted to it, so the RAW matches the colours it shows.
- Highlights in RAW mode brings back blown-out parts better. In the camera's JPG everything in the last stop below white is squeezed into about 25 of 255 brightness levels, so detail fades out well before it clips; the RAW usually still has it. Turning Highlights down now goes back to the RAW's own light for the texture instead of stretching what the camera's tone curve left of it: the fibres of a mushroom stem, clouds, or a moth's white legs that are plain white in the JPG come back with their real contrast. Recovered parts keep the colour the photo shows with the slider at zero, instead of turning pink, cream, cyan or violet where the sensor clipped one or two colours, and there is less of a bright outline where they meet something dark. The dodge & burn brush does the same. Highlights on JPGs works as before. Parts where the sensor itself was full have nothing to bring back and turn light grey.
- RAW mode: very strong blues and violets no longer turn black. Violet and UV lamps, and things glowing blue under UV light, could show up as black holes. Bright yellow and orange petals no longer turn lemon yellow where they are over white, and a photo with hardly any bright areas no longer gets blotches of false colour in the few it has. The black holes and the lemon yellow are fixed in photos you have already developed; for the blotches, and the best match on lamps, use Actions > Re-develop RAW.
- Editor: the last step of every edit, converting linear light back to display values, now keeps full 16-bit precision in the shadows (all 655 of the darkest 1% of levels survive a round trip, where 49 did; the largest error is 1 level in 65535, was 7). JPGs look the same to within a level.
- Developed JPGs from RAW mode are saved at JPEG quality 95 (was 90).
- Batch auto levels no longer skips photos while the editor is in RAW mode; batch photos are always levelled as JPGs. RAW-only photos are skipped: their edits go to the developed JPG from the editor, and a batch save would have written over the RAW develop.
- Pick (white balance) in RAW mode: highlights the RAW kept above white are no longer taken for clipped, and a single specular glint in the ring no longer skews the result.
- A RAW without a JPG that is the photo shown at startup can be edited (it used to fail with "cannot identify image file" until you moved to another photo and back).
- Going back to a 16-bit photo (a RAW develop or a TIFF) while its save is still running no longer gives the editor an 8-bit preview of it.
- iNaturalist upload: fill in missing GPS for many observations at once. When some cards have no location (the camera's GPS was off for a few hours, or lost its fix), a "Fill in GPS (N)" button appears in the toolbar, and a "Fill in GPS…" button in the warning shown before uploading. It lists every card without a location, each with a guess of where its photos were taken, from the nearest fixes before and after it in time on the same day: photos with GPS in the batch, other photos with GPS in the batch's folders (read in the background the first time, then remembered), and your own iNaturalist observations from those days. Between two fixes the spot is interpolated by time; with a fix on one side only, that fix is used. Each guess shows its accuracy, which grows with the time to the nearest fix, and which photos or observations it came from. Fixes more than 6 hours away or on another day are not used, and when the two fixes are too far apart to have walked between them (you drove), no point in between is guessed: only the nearer fix is offered, unticked. Guesses within about 1 km start ticked. "Use N guesses" places the ticked cards; "Pick one spot for N…" opens the map to put all the ticked cards at one point. A guessed location shows "(guessed from GPS that day, ±N m)" on the card, with the reasoning on hover, and "Clear guess" takes it back. A camera whose clock looks off but was not confirmed gets a warning and no tick. Only the observations' locations are set: the photo files are not changed.
- iNaturalist upload: each card has a ✕ at the right of its header that removes it from the upload, after asking. Its photos are also taken out of the batch (their batch flag is turned off), and they are not brought back by "Put back" or the grouping sliders. Closing and reopening the window picks up the rest of the batch where you left off. The files are not touched. Cards already on iNaturalist cannot be removed. The ✕ on a single photo still only leaves that photo out of the upload.
- iNaturalist upload: identify with Codex. When the Codex CLI is installed and signed in (`codex login`), each card gets an "ID with Codex" button and the toolbar an "Identify all with Codex" button. Codex is sent up to four of the card's photos, its date, its location rounded to about 10 km (marked as a rough clue only when the card's geoprivacy is obscured or private), its notes, and the name and MycoMap Vision suggestions it has so far. Up to two cards run at a time. The photos go as fresh JPEGs of the pixels only, turned upright, with no EXIF, so no GPS fix or camera serial number. When Codex answers, its name goes into the card's name field, with no other text added, and the button turns into "Open Codex". That opens a chat window for the card. There you can ask follow-up questions or add details (spore print, smell, size), pick the model and reasoning effort, see the exact prompts sent, and press Refine ID. Refine ID checks how many iNaturalist records of Codex's candidates and their look-alikes there are within 100 km, lists the most-recorded species of the genus there, attaches the close-up crops Codex asked for (cut from the full-size photo), and asks Codex to revise its ID. Follow-up questions and Refine ID send the card's date, location and notes as they are at that moment, so a location or notes corrected after the first answer reach Codex. Names from later answers go on the card only when you press "Apply <name>". "Add reasoning to notes" appends Codex's suggested ID comment to the card's notes, marked "(Suggested by Codex.)", and never replaces what is there. A Codex answer stays with its photos through regrouping, splits and merges, and closing and reopening the window, as Vision's does. Closing the window stops any Codex requests still running. The buttons do not appear when the `codex` command is not on your PATH.
- P (edit in image editor): when the image editor saves over the JPG, the original is kept as `-backup.jpg` and Ctrl+Z puts it back. The backup only appears once the editor has saved: until then the copy is in FastStack's data folder (`editor_originals`), so looking at a photo in the editor leaves nothing next to it. If the editor saves after FastStack was closed, the backup is made the next time the folder is opened; Ctrl+Z does not know about that save, so go back to the original by hand from the backup. Copies that were never needed are removed after 30 days.
- P (edit in image editor): JPGs the editor saves without EXIF get it back. PhotoCraft saves its JPGs with no EXIF at all, so the capture time, GPS position, camera and exposure settings were lost. When the photo is handed to the editor, FastStack notes its EXIF; when the editor then saves that JPG, or a new JPG of the same camera frame (`PB237900 stacked-openfocus.jpg` from `PB237900 stacked.JPG`), with no EXIF, FastStack writes it back from the photo as it was handed over, or from its RAW, `-working.tif` or source JPG. Only the file's EXIF block is rewritten: the image data and colour profile stay byte for byte the same. The orientation is the saved JPG's own (the editor already turned the pixels upright). A JPG the editor saved with its own camera or capture time is left alone. The status bar names the file and where its EXIF came from. Applies for 24 hours after the hand-over, while the folder is open. `restore_exif = false` under `[photoshop]` in faststack.ini turns it off.
- iNaturalist upload: photos saved from PhotoCraft (or any editor that drops EXIF) are back in their place by capture time. PhotoCraft saves its JPGs with no EXIF at all, so the uploader fell back to the file's modification time: the photo sorted after everything else and could end up in an observation of its own. It now takes the capture time from another file of the same camera frame in the folder: the RAW (`PB237932.ORF`), the developed `-working.tif`, or the JPG it was made from (`PB237900 stacked.JPG` for `PB237900 stacked-openfocus.jpg`). The GPS position and camera come along when the edited file lost those too, so these photos no longer go up without a location. Files are only read, never changed. The modification time is still used when no such file is found.
- iNaturalist upload: photos can be left out of the upload. Hover over a thumbnail and click its ✕, or select several (Ctrl+click, Shift+click) and click "Leave them out" in the toolbar. The files are not touched. A card whose last photo is left out goes away, and the card's Vision answer is dropped, as when photos are dragged out of it. Left-out photos stay out when the grouping sliders regroup and when the window is closed and reopened; "Put back" next to the "N photos left out" count returns them as new cards, without undoing your splits and merges. Photos of a card already on iNaturalist cannot be left out.
- P (edit in image editor) with PhotoCraft as the editor: Olympus ORF and Canon CR3 RAWs now open in PhotoCraft as a full-size 16-bit TIFF developed by RawTherapee, instead of the RAW itself. PhotoCraft cannot decode compressed ORF or CR3 yet and opened only the camera's small 8-bit embedded preview. The TIFF is a `-working.tif` (about 120 MB for 20 MP) made for the hand-over, separate from RAW mode's own develop (`-linear.tif`): an existing one is opened straight away (delete it to have it developed again; Re-develop RAW does not touch it), otherwise FastStack develops it first (about 3.5 seconds for a 20 MP ORF) and opens PhotoCraft when it is ready. Moving to another photo while it develops cancels the hand-over; pressing P while Develop RAW is still running asks you to press it again when it is done. Photoshop, and other RAW formats in PhotoCraft, still get the RAW file.
- RAW development (Develop RAW, and P with PhotoCraft) now uses RawTherapee's bundled "Auto-Matched Curve" profile, picked by the photo's ISO, instead of RawTherapee's neutral profile, which came out flat and dark next to the camera JPG. Below ISO 800 it uses "ISO Low" (capture sharpening, no noise reduction), from 800 "ISO Medium" and from 3200 "ISO High" (noise reduction). The ISO is read from the RAW, or from its JPG for RAWs that are not TIFF-based. `iso_medium_from` and `iso_high_from` under `[rawtherapee]` in faststack.ini move the thresholds, and `auto_profile = false` goes back to the neutral profile. A profile chosen in the RawTherapee arguments setting (`-p`, `-d`, `-s` or `-S`) is used instead. RawTherapee's profiles are looked for next to `rawtherapee-cli` (Windows), in `../share/rawtherapee/profiles` (Linux) and in the app bundle's Resources (macOS); only Linux has been tried.
- New key: Ctrl+Shift+C copies the photo itself to the clipboard, so you can paste it straight into a chat, an email, a browser upload or an image editor. Ctrl+C still copies the path. It copies the file as it is on disk (unsaved edits are saved first, as for drag-and-drop; in RAW mode the developed JPG, and a backup if you picked one with the variant badges), the right way up, at full size, keeping the JPG's colour profile (Adobe RGB stays Adobe RGB). A 20 MP photo takes about 3 seconds to get ready; the status bar says "Copied image" when it can be pasted. Programs get it as PNG (about 20 MB for 20 MP), or as the original JPG if they take JPGs. A RAW file without a developed JPG cannot be copied this way. On Linux the copy is available until FastStack quits (Omarchy's clipboard history keeps its own copy). Windows and macOS have not been tried yet.
- New "Pick" button in the compact editor, next to COLOR's Auto: targeted white balance. Click it, then click something in the photo that should be white or grey, such as a grey card, a white wall or a colourless stone. The cursor shows a ring like the brushes' ring, and `[` / `]` change its size (it keeps its own size, separate from the brushes). Temp and Tint are set so the spot under the ring comes out neutral: its colour is averaged over the ring from the unedited photo, so the result does not depend on where the sliders were and clicking the same spot again gives the same answer. One click sets it and ends the picker; press Pick again to try another spot. A spot that is mostly blown out (or black) has lost its colour, so it is refused with a message and you can click again; a few clipped pixels in the ring are just left out. If the colour cast is stronger than the sliders reach, they stop at their end and the message says the spot is only nearly neutral. Esc or a right click cancels; Space+drag and middle-drag pan, as in the brushes.
- Brushes: `[` and `]` change the brush size on keyboard layouts that type them with AltGr (German, for example) too; there they could start or end a stack instead.
- A status message too long for the bottom bar now ends in "…" instead of running off the side of the window; hover over it to read the whole message.
- New "Bkgd" button in the compact editor: select the background by depth. FastStack estimates how far away each part of the photo is and adds a dodge & burn layer that covers the far parts, so the sliders change only the background: Exposure −40 to darken it, Vibrance down to calm it, and so on. Amount sets how much of the scene is selected, from just the farthest background up towards the camera, and Softness how gradually the selection fades in. Keep sharp (on by default) keeps anything in focus out of the selection whatever its depth, which catches thin stems and hairs the depth estimate sees as half background: in a focus stack the subject is sharp and the background is not. The mask shows while you drag these sliders. The selection follows the subject's outline right to the edge, so the rim of a cap is not darkened with the background. Painting adds to the selection and right-drag (or Alt-drag) removes from it, for the parts it still gets wrong, like the ground a mushroom stands on (it is as near as the mushroom). "Brush dodge & burn on top" in the Background panel (or clicking "New strokes") goes back to ordinary dodge & burn, painted on its own layers over the background change; click the Background layer to change it again. Pressing Bkgd again selects the photo's background layer; pressed while that layer is selected, it adds a second one. The layer is saved with the edit, and the depth is estimated again (a few seconds, on the CPU, in the background) each time the photo is opened. The depth model is not part of FastStack: the first time you press Bkgd, a prompt explains what would be downloaded (Depth Anything V2 Small from Hugging Face, about 100 MB, plus ONNX Runtime from PyPI unless halo removal already fetched it) and nothing is fetched unless you agree. The download is checked against a published checksum, runs offline afterwards and never uploads your photos.
- Dodge & burn layers that use Vibrance save about twice as fast on large photos.
- Bkgd: Keep sharp no longer speckles in-focus ground at high Amount. Smooth spots in sharp bark or soil measured as half sharp, so the selection showed through them as dozens of dots; small soft patches surrounded by sharp ones now count as sharp as their surroundings.
- Saving a large photo with dodge & burn layers (Bkgd or brushed) is about 2.5 times as fast (4.4 s to 1.7 s for a 20 MP photo here), so quitting right after an edit no longer stalls: the layers' colour step now runs on several cores, and the highlight safety curve no longer copies the whole image.
- New key: W (RAW white balance). For photos whose colour is too far off for A, typically flash shots: FastStack develops the photo's RAW (e.g. the .ORF) with RawTherapee's automatic white balance and saves it over the JPG, as an ordinary 8-bit JPG you then edit as usual. The camera JPG is kept as `-backup.jpg` and Ctrl+Z puts it back. It uses `rawtherapee-cli` (the RawTherapee Path in Settings, or on your PATH) with your RawTherapee default RAW profile, so the tone matches what RawTherapee normally gives. When the JPG is the camera's whole frame, RawTherapee's slightly larger frame is trimmed to the camera JPG's exact size and position (measured, not just centred), so the new JPG lines up with the old one. The new JPG keeps the photo the way the JPG showed it, even when the camera's rotation was wrong and you turned it in FastStack: RawTherapee's version is compared with the JPG and turned to match, also when the JPG was cropped: W looks for the crop inside RawTherapee's full frame. A crop that was also straightened is not always found; W then keeps RawTherapee's turn, or says it could not match the photo's orientation. A narrow crop that cannot be found keeps RawTherapee's turn rather than guessing from the crop's shape. Edits saved into the old JPG (crop, sliders) are not carried over: the new JPG is the whole frame. Unsaved edits are saved first and W starts once they are on disk, so they end up in the backup (Ctrl+Z twice gets back to them) rather than being applied twice. Blown highlights: W measures RawTherapee's render, and when more than 0.5% of it is clipped it renders again with RawTherapee's highlight compression (stronger above 5%) to bring detail back; the photo comes out a little darker overall, which Brightness or L puts right. A clean photo is rendered once, as before. Edits made while RawTherapee is working are applied to the new JPG: with the editor still open on the photo, its sliders stay as they are and the new pixels go in underneath; if you save or move on to another photo, the save waits and is then made from the new pixels. A meter on the right of the status bar shows how far W has got (RawTherapee does not report progress, so it is an estimate from how long earlier runs took, and reaches 100% only when done); "+ED" on it means edits are waiting for the new JPG. Crop mode cannot be started while W runs on the photo. A result that arrives after you opened another folder, or while a crop is in progress, is not used. `awb_method`, `awb_jpeg_quality` and `awb_highlights` (`auto`, `off` or a strength 0-500) under `[rawtherapee]` in faststack.ini pick the white balance method, JPEG quality and highlight handling.
- Editors: the Whites slider now goes to +300 and Blacks to −300 (other sliders are unchanged). Auto levels (L) often sets Whites well past +100, but the slider stopped there: the readout said +100 and nudging the slider off and back threw most of the edit away. The slider now reaches what L sets, and the readout always shows the real value. 0 stays in the middle: the slider moves exactly as before out to ±50, then speeds up towards the end, so +100 sits three-quarters of the way along and the end is +300 (−300 for Blacks). Saved edits are not affected.
- Editors: clicking a slider's handle without dragging leaves the value alone. It used to move the value to wherever the click landed on the handle, and a value past the slider's end (Blacks below −300 after L on a bright photo) was cut back to the end. Dragging, and clicking elsewhere on the slider, work as before.
- Image editor: holding an arrow key on a slider and letting go while another window or control had the focus no longer leaves the slider stuck on the old value; the next arrow press used to put that old value back over changes made since (for example by L).
- New setting: File > Settings > Auto Levels > Whites Clip %. Sets how many pixels auto levels may clip at the bright end, separately from the dark end (Blacks Clip %). 0 (the default) follows Clip Threshold, so nothing changes until you set it. Lower it (try 0.01%) when L blows out highlights. Setting it also stops L's midtone brightening from pushing the brightest pixels toward white. A dark photo with no bright pixels is still brightened all the way.
- iNaturalist upload: closing the window and opening it again brings back the cards as you left them (names, notes, locations, splits, merges, Vision answers), also after opening it for another batch in between. The last 8 batches are kept until FastStack exits. A name or note still being typed when you close is kept too. Before, one photo that could not be read made every reopen start the grouping over, and opening another batch dropped the first one's cards.
- iNaturalist upload: Settings open by themselves only when there is no iNaturalist token or it has expired (or iNaturalist turns it down), not each time the window opens without a MycoMap Vision key.
- iNaturalist upload: the scroll bar sits to the right of the cards instead of over them.
- Trackpad scrolling in the thumbnail grid and in the iNaturalist upload card list moves about five times as far per swipe; it used to crawl on Linux. The mouse wheel is unchanged (one row per notch in the grid), and so is macOS, which already speeds trackpad scrolling up itself.
- Compact editor: can be made about half as wide as before (down to 170 pixels; it used to stop at about 350). When it is narrower than usual, the Burn / Stack / Halo / Bkgd buttons wrap below the rotate and close buttons, slider names shorten with "…", and the footer buttons share the width. Its usual width is unchanged.
- Compact editor: the LIGHT and COLOR "Auto" buttons respond across their whole width. When the panel had nothing to scroll, the hidden scroll bar still covered the right part of them (and the slider values) and took the clicks. The Auto buttons are also drawn as full-height boxes now (they showed as a thin bar), and the Reset button now shows its label.
- Startup no longer offers to reopen folders in the system temp folder (`/tmp`) left by FastStack runs that were killed instead of closed, and never resumes or remembers one as the last folder. Opening such a folder from the command line still works.
- Dated folders now match between the Main Photo Directory and the stack input folders when only one of them keeps them under a year folder (`2026-11-05` in one, `2026/2026-11-05` in the other, either way round). Restack, finding the input JPGs of an in-camera stacked JPG, and Actions > Switch to Stack Input Directory / Switch to Main Photo Directory try the same relative folder first, then the other layout. Subfolders of a dated folder (`2026-11-05/sub`) work too; other folders (`2026/2026-archive`) are matched only as they are.
- P (edit in image editor): Ctrl+Z puts back the right picture in two cases where it lost it. A photo whose own name ends in "-backup" could be taken for its own backup, and undo then deleted it. And after several saves from the editor, two undo steps could share one backup: the first used it up, and the original could not be brought back.
- Improve Stack: keeping a second RAW version of a photo no longer loses the edits made on the first. The first version's `-developed.jpg` is kept as `-developed-backup.jpg` when the second replaces it, and Ctrl+Z puts it back together with its sliders; edits made on the second stay in a backup of their own.
- When saving an edited `-developed.jpg` or `-backup.jpg` fails while you compare stack versions, FastStack goes back to that file with its edits still unsaved. Ctrl+S used to answer "No unsaved edits to save", and the edits were not written until you quit.

## 1.7.0 (2026-11-18)

- macOS: Helicon Focus is found wherever it is usually installed: `HeliconFocus.app`, `Helicon Focus.app` or `Helicon Focus 8.app` in Applications (the system's or your own), inside a `Helicon Software` or `Helicon Focus` folder, or in Setapp, with Spotlight as a last resort. The program inside the app is read from the app itself rather than guessed from its name. Picking the app itself as the Focus Stacker Path in Settings now works too; it used to be refused because it is a folder. Existing settings that never found Helicon look again once.
- New setting: File > Settings > General > Mouse > Swap Mouse Buttons. It swaps what the left and right buttons do in the image view (pan vs. crop, paint vs. erase in the brushes), in the thumbnail grid (open vs. select) and on the iNaturalist location map. Buttons, menus and other standard controls are not affected. Off by default.
- iNaturalist upload: a confirmed camera clock offset is now used for grouping too. Photos are grouped, sorted and split by their corrected time, so in a batch mixing cameras (phone photos with camera photos of the same finds) the photos of one find come together instead of landing in cards hours apart. Confirming an offset regroups such a batch, keeping any card whose photos did not change, and photos meant for an existing observation stay with it. If you have split, merged or dragged photos yourself, the cards stay as they are and a note says a grouping slider will regroup. An offset saved on an earlier batch from the same trip shapes the first grouping. Thumbnails show the corrected time; the card header still shows the camera's own.
- iNaturalist upload: fixed every upload failing with "iNaturalist rejected the API token" (however fresh the token) whenever a card was adding photos to an existing observation. The code that puts the new photos in order among the observation's own reused the variable holding the token, so the photo path of the last photo was sent in its place.
- iNaturalist upload: a pasted token is now found even when the copied text includes the token page's address. Before, the address (www.inaturalist.org) was taken for the token, and iNaturalist refused it however fresh the real one was. Text with no token in it, and a token that has already expired (an old copy), are no longer saved; Settings says which it was. When iNaturalist refuses a token, the message now says whether it expired (and when) or was still valid. iNaturalist itself only answers "Unauthorized".
- iNaturalist upload: the header shows how long the token has left ("token good for 5 h 12 min"), in orange for its last 15 minutes, with a one-time warning when it gets there. In that window, Upload first offers to get a fresh token, since an upload that outlives the token stops partway. With an expired token, Upload opens Settings instead of failing every card, and saving a fresh one starts the upload.
- iNaturalist upload: observations without a location are outlined in orange. Upload lists them by number with a Show button for each (and "Show the first") that scrolls to the card, so it can be placed on the map, or "Upload anyway".
- iNaturalist upload: photos of a find that is already on iNaturalist (made on the phone, or uploaded earlier from the camera) can go to that observation instead of a duplicate. When the dialog opens, FastStack asks iNaturalist for your observations from the batch's dates (a day either side). A card whose photos sit next to one of them in time (within 30 minutes) and place (about 250 m plus the observation's accuracy) gets a blue box showing it, with its photo, name, time and how far apart they are. Press "Add these photos to it" and Upload attaches the photos to that observation, after the photos it already has, without creating one or changing its name, place or notes. "Make a new observation instead" undoes the choice. "Check again" re-asks iNaturalist, for when you have just made one on the phone. The box closes with its ✕ (none of these), and with several suggestions each has "Not this one". A closed suggestion is not offered again for those photos, even after a split or regroup, and no longer counts as evidence for the camera clock offset. "Show N dismissed" brings them back. Once a card adds to an observation, its box shows the observation's photos and the new ones in one row, in the order they will have on iNaturalist. Drag a photo to put the new ones before, between or after the existing ones; the card's own photo row follows the same order. Upload sends each new photo to its place and moves the existing photos whose place changed.
- iNaturalist upload: FastStack works out when the camera clock is on the wrong time zone. It looks for the whole-hour offset (a half or quarter hour only when it lines up more cards than any whole hour) at which the most cards line up with your phone observations, counting each observation for one card only, and matches with that offset. A banner names the camera and the offset ("clock looks 3 h behind local time") with "Use it" and "Ignore". Using it, or adding a card's photos to a phone observation, confirms the offset. From then on, new observations from that camera get the corrected time (cards show "12:00 (camera clock 09:00)"), and the offset is remembered per camera (make, model and serial number) for 30 days either side of the photos' date, so the next batch from the same trip starts from it. "Camera clock was right" takes it back for those dates. An earlier FastStack upload sent with the camera's own time is matched on the camera's clock too.

- iNaturalist upload: opening the dialog now checks the saved API token with iNaturalist. If it has expired (they last 24 hours), Settings opens right away with the reason, so you find out before uploading instead of after every card fails. A network problem during the check is only noted in Settings.
- iNaturalist upload: when an upload stops because the API token expired, saving a fresh token in Settings now carries on by itself. Once iNaturalist accepts the new token the cards that failed go up again (nothing is uploaded twice); if the new token is refused too, a message says so.
- iNaturalist upload: the mouse wheel scrolls the card list much faster (about half a card per notch, eased). Touchpad scrolling is unchanged.
- iNaturalist upload: dragging with the right mouse button pans the location map, as the hand cursor suggested. A right-click without moving still copies the coordinates of the photo under it.
- iNaturalist upload: select several photos and move them together. Ctrl+click a photo to add it to the selection (or take it out), Shift+click to select everything from the last one you clicked to this one, across cards too. Dragging any selected photo takes the whole selection; the dragged thumbnail shows how many are coming along. A plain click still opens the photo full screen.
- iNaturalist upload: with photos of a card selected, its Split button becomes "Split off N selected" and gives exactly those photos an observation of their own, right below the card. With nothing selected it splits by time and GPS as before.
- iNaturalist upload: dropping a photo no longer makes the list jump. When the drop empties a card (or a split adds one), the card you dropped on stays where it is under the mouse; if the list has to close up because its top or bottom is in view, it glides there over a quarter of a second instead of snapping. The other cards are no longer rebuilt on every drop either.
- iNaturalist upload: a dragged photo now lands where you let go of it. Release it between two photos of another card (a bar shows where) and it goes there; release it anywhere else on the card and it goes last. It used to be slotted in by capture time. Dropping onto the strip at the bottom still makes a new observation.
- iNaturalist upload: the location map shows where the other observations in the upload are, each as a small photo pinned to its spot, so you can place one relative to the rest ("this was near the yellow flower"). Hover a photo for a larger view with its name. A card with no GPS now opens the map at the observation next to it instead of the middle of the continent.
- Opening a folder with no images in it no longer leaves a `faststack.json` and `faststack.json.lock` behind. FastStack used to write its position there on every visit; it now writes nothing until the folder has an image (or something worth keeping, such as a flag or stack). Files already left in such folders by older versions are not removed.
- iNaturalist upload: "Show my iNaturalist observations here" on the map adds the observations you already have on iNaturalist inside the area the map is showing (green frames; up to the newest 200 per press), including your own obscured ones at their true position while your token is valid. Zoom out or move the map and press again to bring in more; they stay for the other cards until you hide them.
- iNaturalist upload: a Copy button beside each card's coordinates puts the latitude and longitude on the clipboard, ready to paste into the "lat, lon" box of another observation's map. Right-clicking a photo on the map copies that observation's coordinates.
- iNaturalist upload: the map popup no longer spills out past its right edge when the window is narrower than its controls want; the accuracy buttons have a row of their own.
- New halo removal brush (the "Halo" button in the compact editor). Paint over the halo a focus stack leaves around a subject (the dark ring at the edge, the ghost outline beside it, the glow further out) and FastStack rebuilds the background there: the ring and ghost are filled in by the LaMa inpainting model from the surrounding background, the glow is subtracted, and a stem the stroke crosses is continued. What the stroke goes around is taken as the subject and left alone, including the corners of a cap a wide brush does not reach into, and so is any part of the subject the brush strays onto: the subject is in focus and the halo is not, so the brush can be painted loosely over the edge without blending the subject into the background, even for a many-coloured subject like a patterned snake. Each stroke is worked on in the background (roughly 10–30 seconds on the CPU) and the photo updates when it is done; the layer is saved with the edit, and saving the photo finishes any stroke still being worked on. The model is not part of FastStack: the first time you press Halo, a prompt explains what it does and what would be downloaded (ONNX Runtime from PyPI and the LaMa model from Hugging Face, about 230 MB, kept in the FastStack data folder), and nothing is fetched unless you agree. Both downloads are checked against published checksums, run offline afterwards, and never upload your photos.
- iNaturalist upload: a variety, subspecies or form from Vision is entered the way iNaturalist names it, without the rank word ("Lactarius deliciosus var. areolatus" becomes "Lactarius deliciosus areolatus"), so it now finds the taxon. The same goes for a name typed with "var.", "subsp.", "f." and the like.
- Compact editor: the right-hand edge is no longer cut off (a slider at +100 showed only "+1"). The window is now never narrower than its widest row, which depends on your fonts, so the slider values always have room. The margins are even on both sides again: room for the scrollbar is kept only while there is something to scroll.
- Zooming with the mouse wheel is smooth. Each step glides to the new size over about a fifth of a second instead of jumping, the picture stays filtered while it moves (it used to turn blocky until you stopped), and the point under the cursor stays put. One notch is a little bigger than before (four notches double the size). High-resolution wheels and touchpads zoom by how far you turn instead of a full step per event, and scrolling sideways no longer zooms out. Zooming out lands exactly on fit-to-window with the picture centred, and the picture stays centred while it is smaller than the window. The sharper full-resolution picture now arrives when the zoom comes to rest, so it no longer hitches the motion partway through. Ctrl+0 and Ctrl+1 to Ctrl+4 glide too, and Ctrl+1 to Ctrl+4 respond at once instead of waiting for the full-resolution picture. A pinch no longer jumps to several times the size when the full-resolution picture arrives during it.
- iNaturalist upload: a progress bar above the observations fills as the upload runs, one segment per observation: green for each one that went up, red for each that did not, with a count beside it. It stays after the run so the result is visible at a glance.
- iNaturalist upload: when an upload ends with observations that did not go up, a dialog now says so, lists each one with the reason, and can jump to the first. Each failed card also gets a red "Not uploaded" banner and a thicker red outline. Before, the only signs were a line of small text at the bottom of the window and on the card.
- iNaturalist upload: the full-screen photo view keeps the photos it has decoded (up to 400 MB, freed when the upload window closes), so flipping back to one you have already seen is immediate instead of sharpening after a moment. The two photos either side of the current one are decoded ahead, and the photo you clicked is now decoded before its neighbours rather than after them.
- iNaturalist upload: when you place an observation on the map you can set its accuracy in metres (type a number or pick 10 m, 50 m, 100 m, 500 m or 1 km). The map draws it as a circle around the marker, the card shows it, and it is sent to iNaturalist as the positional accuracy. It was always 25 m before, which is still the default.
- iNaturalist upload: during an upload the list scrolls to each observation as it finishes, so you can watch the results come in.
- New Actions > iNaturalist upload. Takes the photos in the current batch (or the current image when nothing is batched), groups them into observations by capture time and GPS distance, and shows one large card per observation with all its photos. Each card can be identified with MycoMap Vision (vision.mycomap.org): the top name is filled in, and every species, genus and family Vision lists is shown as a clickable chip with its confidence, so you can pick a different one or type your own. Grouped too aggressively? Choose how many observations are really in a card from the little dropdown and press Split - FastStack re-partitions those photos by time and location into that many. Photos out of order? Drag any photo onto another card, or onto the strip at the bottom to make it its own observation; tick two cards and press Merge to combine them. The location is the average of the EXIF GPS fixes in the card (a warning appears when they disagree by more than a camera's GPS error, since that usually means the grouping is wrong), and cards without GPS can be placed by clicking on an OpenStreetMap map. Map tiles are cached on disk in a folder you choose, sized from free disk space unless you set a limit; tiles you look at often are kept longest. Photos are shrunk to 1024 px for Vision and 2048 px for iNaturalist with their EXIF kept. Uploaded photos are marked uploaded like a finished drag-and-drop. Your 24-hour iNaturalist API token and MycoMap Vision key go in the dialog's settings and are kept in the OS keyring (Windows Credential Manager, macOS Keychain, Secret Service on Linux); if no keyring is available they go to an owner-only file in the FastStack data folder. Two sliders (time gap, distance) regroup the batch live; Vision answers are kept for cards whose photos did not change. Every upload records how you finally grouped the photos, so new batches start from the slider positions that best reproduce your past decisions, and a folder you have uploaded from before gets the positions you used then. Vision also checks each photo on its own: when some photos score as a different genus than the card, the card warns which ones and offers Split by Vision to give them their own observation.
- iNaturalist upload, continued: when MycoMap Vision is busy or you hit its 20-photos-a-minute limit, FastStack now waits the time the server asks for and tries again by itself (the card shows the countdown; closing the dialog cancels it) instead of failing the card. "Identify all" only asks about cards that have no answer yet. Closing the dialog and opening it again on the same photos picks up where you left off, with your grouping, names and Vision answers intact. A name is looked up at the rank Vision gave it and only among active taxa. Photos whose file name has a quote in it, and photos with an oversized EXIF block, now upload. The settings popup no longer clears a token you paste the moment it appears. Scrolling the map with a touchpad zooms one level at a time.
- Opening a photo from the thumbnail grid no longer shows the photo you looked at last for a moment first, and no longer decodes that photo's neighbours before the one you clicked. The first switch from the grid to the single-image view decodes once at the right size instead of twice.
- After jumping to a photo or opening one from the grid, the photos ahead of it are decoded and ready. They were being thrown away, so the first arrow presses after a jump had to wait. At the first and last photo of a folder, the side that actually has photos now gets the full set of ready images.
- Opening the EXIF, jump, filter or any other dialog right after landing on a photo no longer leaves the picture soft until the dialog is closed.
- Keys typed right after opening a dialog now go to the dialog. G followed straight away by a number used to lose the first digits (and could run them as shortcuts), because dialogs only took the keyboard once their opening animation had finished.
- Ctrl+Z right after Clear Batches or Clear Stacks now restores them even when the current photo has unsaved edits. It used to throw the edits away instead. If you edit after clearing, Ctrl+Z still undoes the edits first.
- Auto adjust (Shift+L) is about three times faster, and gives the same result every time. It used to measure a different copy of the photo depending on whether the full-size image had finished loading, so pressing it twice could give slightly different numbers.
- Going back to a photo you just edited and arrowed away from is instant again; its saved version is decoded in the background as soon as the save finishes.
- When the window returns to a size it had a moment ago (a tiling window manager making room for another window and taking it back, a panel opened and closed), the photos already decoded for that size are reused instead of all being decoded again.
- The sharpening pass that follows an edit no longer renders more pixels than the photo takes up on screen. On a wide screen this is nearly half the work for a 4:3 photo and a third for a portrait one.
- Saving edits on large photos is a bit faster: the two slowest color conversion steps now use four CPU cores.
- Faster start in folders with many subfolders. The counts and coverage bars under each folder are remembered between runs and only recomputed for folders that changed.
- The quick preview shown first when you arrow to a photo is sharper at window sizes that sit just under one of the JPEG decoder's size steps. A 20 megapixel photo in a picture area a little under 972 pixels tall was being decoded at 648x486 and stretched to about twice that until the sharp version arrived; it is now decoded one size up and scaled down to fit.
- When a photo you edited finishes saving in the background, FastStack no longer stalls for a moment to write faststack.json; that write now happens off to the side.
- Folder tiles in the thumbnail grid count uploaded, stacked and edited photos only for photos that are still in the folder. Photos that had since been deleted or moved away were still being counted.
- faststack.json files are about a quarter of their old size (a 3,900-photo folder went from 1.3 MB to 0.1 MB), so they load and save faster. Each photo now takes one line, sorted by name, and settings that are off are simply left out instead of being written as "false". Existing files are converted the next time FastStack saves them, nothing is lost, and older FastStack versions can still read the new files.
- Marking photos uploaded after a drag writes faststack.json once instead of twice, and the first slider move or auto adjust on a photo no longer stalls while "auto-add edited to batch" writes it.
- Fixed a layout warning in the Clear Batches dialog.
- Debug logging: `--debug` logs one readable line per key press ("Key Shift+L -> quick_auto_adjust") and one per prefetch update, and no longer logs bare modifier keys, every cache entry dropped on a resize, repeated Wayland drag traces, or the full list of backup files on every rescan. `--debugcache` lines for photos that were already decoded are less than half their old length. Startup and folder-load milestones say what happened instead of "first decode submitted" when nothing was decoded.
- On Linux with photos on an NTFS drive, every photo could show up twice (double the image count, two arrow presses per photo). The ntfs3 driver lists a folder's files more than once when a file in it is written during the listing, which FastStack's own faststack.json save could cause. Folder listings now ignore the repeats.
- iNaturalist upload: drag a photo within its observation card to reorder the photos; a bar shows where it will land. The order on the card is the order on iNaturalist, so the first photo is the one shown in lists. Click a photo to see it full screen: the arrow keys (or the mouse wheel) flip through the photos of that observation, Esc or a click goes back. Each photo has a small green number in its upper right corner, on the card and in the full-screen view, so you can tell which is which.
- iNaturalist upload: the Name field suggests names from iNaturalist as you type, and abbreviations work: "p semilanc" offers Psilocybe semilanceata. Up/Down choose, Enter or Tab (or a click) takes the suggestion, Esc keeps what you typed. The field is no longer in italics, which were harder to read while typing.
- iNaturalist upload: while dragging a photo, holding it near the top or bottom edge of the card list scrolls the list, so a photo can be taken to an observation that is off screen.
- iNaturalist upload: zooming the location map no longer blanks the whole map on every wheel step. The previous zoom level stays on screen, stretched, until the new tiles are in, and panning keeps the tiles already shown instead of loading them again.
- iNaturalist upload: the Vision counter now says that its second number is MycoMap's total for your API key, not a count for the current photos.
- Added Python 3.14 support. Release builds are now tested and packaged with Python 3.14.10.
- New stack paint brush for in-camera focus stacks (the "... stacked.JPG" files Olympus / OM cameras make). Press "Stack" in the compact editor and paint one of the photos the stack was made from back over the stacked result - handy for bringing back a clean background, or fixing halos and smeared spots the camera's stacking left behind. The little dropdown next to the button picks which photo to paint from: 1 is the one focused closest, and it starts on the one focused furthest back. "S: Stack output" paints the stacked photo itself back over anything you painted before. FastStack lines each photo up with the stack automatically (the camera crops and enlarges them a little differently each time), so the painted parts fit in without seams. While you hover, the brush circle shows exactly what a click would paint. Any slider changes you make apply to the painted parts too, and dodge & burn works on top. Right-drag or Alt-drag puts the stack back. The button is grey when the photo is not an in-camera stack or its input JPGs can't be found - FastStack looks in the same stack input folders Restack uses, and next to the stacked photo.
- The "Dodge & Burn" button is now just "Burn" to make room for "Stack".
- Clearing the drag & drop batch is now "Clear Batches..." in the Actions menu and asks first. The | key no longer does it, so a stray keypress can't throw away a batch (Ctrl+Z still restores a cleared batch).
- In both brushes you can now pan by dragging with the middle mouse button, as well as with Space+drag.
- Much better Highlights slider. When the bright parts of a photo are too bright - white petals, a pale mushroom cap, clouds - turning Highlights down now brings back the detail in them, the way it does in other image editors. The old slider just made bright areas dimmer and duller, and the detail stayed washed out. The new one darkens each bright area as a whole but keeps the small light-and-dark differences inside it (and even strengthens them a little), so veins, wrinkles and texture show up again instead of turning into a flat grey-white patch. It also rescues highlights you pushed past white with Exposure - usually -50 is enough. Colors stay the same, there are no glowing halos around edges, and it is 2-3x faster than before. Highlights is now in the compact editor and works with the dodge & burn brush, so you can paint it onto just the sky or just a white cap. Pure white areas with no detail at all (a blown-out sky) will just turn light grey, since there is nothing there to recover. Saved edits that used the old Highlights slider will look a bit different.
- When in crop mode, you can now toggle the grid visibility.  Nice for lining things up / keeping edges equal.
- New dodge & burn brush in the compact editor (Shift+D). The sliders turn orange and set what the brush does - any mix of exposure, brightness, contrast, whites, shadows, blacks, temp, tint, vibrance and color mix. Left-drag paints, right-drag or Alt-drag erases. Each stroke adds one coat, so painting over the same spot again makes the effect stronger. Changing the sliders after painting starts a new layer, so earlier strokes keep their look; click a layer to change its sliders later, hide it, or delete it. [ and ] change the brush size, Space+drag pans, Ctrl+Z undoes the last stroke, and M (or holding Ctrl) shows where you painted. Layers are saved with the edit, so you can come back and change them.
- In the thumbnail grid, right-click an empty folder to delete it. Folders with no images but a few small leftover files (like faststack.json) can be deleted too - FastStack lists what is in them and asks first. Folders with images show no menu.
- Dodge & burn: the compact editor has a "Burn" button to turn the brush on and off, and a ? button that lists all the brush controls.
- Removed the background darkening tool (K). Dodge & burn does the same job: paint the background with a negative exposure or blacks recipe.
- Zooming in and back out is much cheaper. FastStack used to throw away every image it had decoded around you each time the zoom state changed, so after a zoom round trip the next arrow presses had to wait for new decodes. The fit-to-window images are now kept while you are zoomed in and reused when you zoom back out.
- Faster grid refreshes, filters and sorting on big folders, especially on network drives. Every image without an entry in faststack.json was being checked against the disk four times on each pass; those checks now run only when an old-style entry actually needs them.
- Lower memory use: the small safety buffer of recently shown images is now limited by size instead of a fixed count, which could pin several GB of full-resolution frames on a 4K screen.
- Changing "Optimize For" in Settings now re-decodes the images around you right away, instead of only the current one, and images still being decoded with the old setting can no longer slip into the cache.
- Develop RAW accepts a RawTherapee path with quotes or ~ in it, and validates the executable the same way the Edit (P) launcher does instead of running whatever the setting points at.
- Undo fixes: if a delete had already finished, Ctrl+Z could skip over the previous undo step (a cleared stack or batch) instead of undoing it; and undoing a saved edit now waits when that image is still being saved, rather than racing the save.
- The editor's Clarity, Texture and Sharpness no longer reuse blurs from the previous version of a photo after you save and reopen it.
- Windows: pressing F11 to leave full screen now returns a maximized window to maximized instead of a smaller window.
- Linux (Wayland): programs FastStack launches (GIMP, RawTherapee, Helicon Focus, a reopened FastStack window) no longer inherit the drag-and-drop protocol logging FastStack uses internally, and their console output is no longer swallowed.
- Output from programs FastStack launches (OpenFocus or Helicon Focus, GIMP or Photoshop, RawTherapee, ExifTool) now shows up in FastStack's console or log file with the program's name at the start of each line, such as `[OpenFocus] Aligning 12 images`, so it is clear which message came from where. When FastStack runs without a console it goes into the log file, where it used to be dropped. A program keeps running on its own if you close FastStack before it finishes.
- Thumbnail grid and sort: switching folders now saves the position and pending flags of the folder you are leaving first; files other than images (notes, lock files) created or deleted in the folder no longer trigger a rescan; and the grid no longer re-reads every file's details on the UI thread on each refresh.
- If faststack.ini becomes unreadable, saving a setting now rewrites all of your settings instead of just the ones changed in that session.
- Restack Source RAWs works for stacked photos named ".jpeg" as well as ".jpg", and the editor treats ".jpe" files as JPEGs.
- The Key Bindings help and README no longer list number-key aspect ratio shortcuts that did not exist; aspect ratios are chosen in the panel at the top left of crop mode.

## 1.6.9 (2026-09-12)

- Improved Brightness and positive Contrast adjustments, with gentler protection of bright and dark detail. Blacks and Whites set the brightness range before the new curves are applied, so lowering Whites can still bring bright detail back into range. Reducing Contrast keeps its previous response. Previews and saved JPGs use the same adjustments.
- Previously saved edits keep their original appearance. When resuming an older edit, "Use improved adjustments" switches to the new curves without resetting the crop or slider settings. Edits from an unsupported version show a warning instead of being silently converted.

## 1.6.8 (2026-08-10)

- Auto levels (L) no longer washes out photos. It used to judge brightness from the whole picture, so a mushroom on a black background looked "too dark" and got brightened way too much. It now looks at the subject instead of the background, and turns the brightness up much more gently.
- New "Blacks Clip %" setting under Auto Levels. Leave it at 0 for the old behavior. Turn it up (try 1 to 3) if backgrounds that should be black keep coming out grey - it forces that share of the darkest pixels all the way to black. Some photos will go too dark, so it's off by default.
- Pressing P now opens Photoshop immediately and discards any pending FastStack edits; when Photoshop creates or overwrites the expected JPG (including for RAW-only entries), FastStack reloads it and automatically adds it to the batch when that option is enabled.
- The aspect ratio box in crop mode now has an X to close it when it's in the way.
- Holding Space to see the original photo now works a lot better.
- Fixed sluggish held-arrow navigation after cached images were evicted. FastStack now detects stale prefetch bookkeeping and resumes decoding ahead before the navigation buffer runs dry.
- Edits now look sharp the moment they appear, instead of showing blurry for half a second and then snapping into focus. There is a new "Editing Preview Resolution" setting for this - leave it on Match Window, or pick a smaller size if editing feels slow on a big screen.
- Fixed an occasional stutter while holding an arrow key. FastStack rechecks the folder for new photos in the background, and even when nothing had changed it was interrupting the flip and making the next photo load slowly.
- Faster startup. Some of the image loading setup now happens in the background while the window is opening, instead of delaying the first photo.
- Fixed the menus, text and photos turning tiny after waking the computer from sleep. Windows sometimes doesn't tell FastStack how much your screen is zoomed, and now FastStack notices and fixes it on its own instead of needing a restart.
- Update notices are less annoying. FastStack no longer pops up a window a couple of seconds after it starts. When a new version is out you get a small bar just above the status bar with a "What's New" button, and you can close it with the X. Help > Check for Updates still opens the full window right away.
- FastStack no longer tells you about an "update" that is really just a rebuild of the version you already have. Only a genuinely newer version counts.
- If the update check can't reach the internet, FastStack tries again in about an hour instead of giving up for the whole day.
- Removed the "Install Updates Automatically" checkbox from Settings. It never did anything - FastStack tells you when a new version is out, and you install it yourself.
- Each download page on GitHub now lists what actually changed in that version, taken straight from this file.

## 1.6.7 (2026-08-03)

- Implemented safe multi-process sidecar merging - now having multiple Faststack windows won't clobber sidecars with old data.
- We now watch for changes in images and load the new image - very useful if you are editing photos in Gimp or Photoshop.
- Pressing P to open an image in Photoshop now also copies the JPG path to the clipboard, even when Photoshop opens the paired RAW file.
- Image position is now restored by filename, folders default to filename sorting, and each folder remembers its selected sort mode. Overwriting an image no longer moves it to the end.
- Flipping through images by holding down the arrow key is now faster and smoother.
- If a stack input directory is detected, the Action menu now has a menuitem to switch to the stack input directory. If you switch, that menu item becomes a switch back to main photo directory menu item.
- Faster startup. OpenCV is now only loaded the first time it's actually needed instead of at launch, so FastStack should open noticeably quicker.
- The Settings, Image Editor, and Darken panels now load in the background only when you first open them, instead of all being built at startup — another startup speed win.
- Fixed a rare crash/glitch when a new photo is still being written to disk (e.g. copied in from Photoshop/Gimp) right as FastStack tries to load it — it now waits briefly and retries instead of showing a broken image.
- Fixed an occasional failure to move files to the Recycle Bin on Windows when another program briefly had the file open — FastStack now retries a few times before giving up.
- Status messages can now show in different colors (e.g. warnings)

## 1.6.6 (2026-07-08)

- Added a new color-mix adjustment section in the editor with per-hue saturation controls
- Location of the stack inputs (for the restack feature) is now configurable.
- If you hold down shift when navigating through photos with right or left arrow, it jumps by 10 images.
- New "Show Only" submenu in the Actions menu. Pick any mix of Favorites, Batch, Uploaded, Stacked, Restacked, Edited, or Todo and flip through just those photos - handy for slideshows on a projector.
- Folder thumbnails now show a bright red square on the sparkline if anything is still sitting in a batch, so you don't forget to upload stuff. Even one photo lights it up.
- Files that are in the batch now show up in the sparkline in red.
- Windows now start with the same position and geometry that they had when you last closed Faststack.
- If the computer crashes, faststack offers to restore the windows that were open so you don't lose any work.
- Starting FastStack without picking a folder now reopens the folder you had open last time.
- The image no longer shifts slightly a half second after you adjust an editor slider. Same fix for holding Space to compare with the original, which is also much faster now on large images.

## 1.6.5 (2026-06-20)

- Better automatic photo adjustments. Auto-levels, auto white balance, brightness, highlights, shadows, and vibrance now produce more natural results.
- Faster editing and previews. Sliders, quick-adjust keys, crop/rotate previews, JPEG loading, and full-resolution renders are much faster, so editing should feel noticeably more responsive.
- Improved crop and rotate workflow. Cropping is faster and more reliable, and rotate/straighten mode now shows a helpful grid so horizons and vertical lines are easier to align.
- More reliable color display. Several preview/color-management issues were fixed so edited images display more consistently, especially when working with ICC color profiles.
- Safer batch clearing shortcut. The batch-clear shortcut is now `|` instead of plain `\`, making it harder to trigger accidentally.
- Easier external editor setup. The app now automatically searches for Photoshop and Helicon Focus paths across supported systems, including macOS, Linux, and Windows, so external editor setup should require less manual configuration.

## 1.6.4 (2026-06-06)

- Image editor exposure and whites slider changes now apply twice as much per slider unit without changing auto levels or other exposure logic.
- Fixed crop geometry when rotating an already-cropped image in the editor, so preview and save now preserve the intended crop after 90-degree rotation.
- Compact image editor now includes a contrast slider.
- Right-click crop entry in loupe view is now reliable after panning and with trackpads that report mixed button state.
- Loupe status bar EXIF details now show the distance in meters from the previous photo when both images have GPS coordinates.
- Quick auto levels/auto color (`l` and `L`) now also raise the vibrance if FastStack thinks it should be raised. There is a setting to enable/disable this, enabled by default.
- Holding Space in loupe view now shows the original source image with the current crop still applied, hiding other live edits until Space is released.
- Crop mode now works while the compact image editor is open - it is still disabled if the expanded editor is open.
- Highlights slider now recovers a broad range of bright tones with a smooth falloff, instead of only affecting near-white pixels, while leaving midtones unchanged.
- Compact image editor keyboard handling reworked: Left/Right now navigate to the previous/next image even when the editor is focused, Up/Down raise/lower the highlighted slider, and clicking a slider's label highlights it as the Up/Down target. Other shortcuts (B to batch, F, D, I, G, etc.) now also work while the editor is focused. README gained a full Image Editor section.
- Added Actions -> Duplicate Image, which copies the current visible image to a `_duplicate` filename and inserts it as the next image without copying backups or RAW pairs.

## 1.6.3 (2026-04-16)

- Reworked quick auto-adjust and crop into one shared live edit session for the current image instead of saving on every keypress.
- `l` now runs quick auto-levels, `L` runs auto white balance plus auto-levels, `A` runs quick auto white balance, `-` lowers highlights/whites in 14-point steps, `_` raises whites in 14-point steps, and `=` keeps pushing shadows in 7-point steps inside that live session.
- Crop and editor edits now keep accumulating in memory on the current image instead of forcing an immediate save or backup churn.
- The live session is persisted once when you navigate away, start a drag, explicitly save, or quit, so preview stays responsive while drag-out and navigation still get the latest pixels.
- Fixes crop preview behavior so committed crops continue to display correctly when zooming.
- Adds `+` as the inverse shadow/blacks adjustment for quick auto-adjust.
- Fixes the Actions → Sort submenu behavior by using a popup instead of a sibling menu.
- Adds `--loupe` startup mode for faster launch into single-image view on large folders.
- Updates README shortcut and command-line documentation.

## 1.6.2 (2026-03-28)

- Added a reusable soft-mask subsystem for local adjustments (mask model, mask engine, masked operations).
- Added a Background Darkening tool (K key) as the first consumer of the mask system.
  - Paint rough background hints (left-click) and subject protection (right-click).
  - Strokes act as smart hints combined with image analysis, not hard mattes.
  - Modes: Assisted, Paint Only, Strong Subject Protection, Border-Connected Auto.
  - Controls: darken amount, edge protection, subject protection, feather, dark range, neutrality, expand/contract, auto from edges.
  - Configurable mask overlay (blue default, selectable colours, toggle visibility).
  - Darkening uses pedestal subtraction + multiplicative darkening for natural results.
  - Mask data stored in normalised coordinates, survives rotate/straighten/crop changes.
- Added "Darken Background (K)" button in the Image Editor effects section.
- J and K keys no longer navigate to next/previous image. Use arrow keys instead.
- K key now opens the Background Darkening tool (works from loupe view or inside the editor).
- Added a feature to sort the photos.

## 1.6.1 (2026-03-13)

- Added a slim custom title bar with hover-revealed menus.
- Added custom minimize, maximize, and close buttons for the frameless window.
- Added a zoom indicator in the title bar and the current directory path in the status bar.
- Moved menu activation from hovering over the image to hovering over the title bar.
- Expand the default prefetch window from a radius of 4 to 12 images.
- Introduce directional awareness to task cancellation logic, making the prefetcher a lot faster.
- Improved TurboJPEG setup on Windows by using shared library detection logic in JPEG decoding and thumbnail prefetching. Thanks to Andy Arijs for the PR!
- Added Windows documentation for installing turbojpeg.dll, using FASTSTACK_TURBOJPEG_LIB, and understanding fallback behavior. Thanks to Andy Arijs!
- FastStack now more clearly explains when it falls back to Pillow for JPEG decoding and thumbnails. Thanks to Andy Arijs!
- Recycle bin restore is now per-directory: each bin shows its destination, file counts, and an independent Restore button
- Bins with legacy files that cannot be auto-restored are clearly labeled instead of silently ignored
- Restore feedback reports skipped files and legacy remainders
- RAW decode failures now show a distinct "Preview unavailable" placeholder instead of a plain dark image

## 1.6.0 (2026-03-06)

- Added a "Todo" flag: toggle with D, filterable in Filter dialog, shown on thumbnails (badge, tile visuals, red on sparkline), and displayed as "Todo since {date}" in the UI.
- Fixed batch range alignment after deletions to prevent stale/misaligned UI state.
- Improved cross‑platform thumbnail path matching, more robust shutdown/teardown, and reduced eviction-related UI races.
- Fixed image list refresh after filesystem watcher events so the current image stays selected when possible.
- Fixed undo and rollback so deleted images are restored to the correct positions.
- Fixed stack state being lost or shifted incorrectly after delete and undo operations.
- Improved display cache invalidation so zoom, resize, filter, and edit changes refresh the correct image version.
- Improved prefetch behavior when zooming or resizing to reduce stale background work.
- Improved thumbnail lookup speed by adding a faster path-to-row mapping.
- Reduced chances of UI state getting out of sync after external file changes.
- Added `@overload` type hints to `SidecarManager.get_metadata` to provide strict static typing based on the state of the `create` parameter.
- Modified `SidecarManager.get_metadata` to accept a `create` boolean parameter. When `create=False`, the method now returns `None` instead of instantiating and saving an empty metadata entry.
- Updated `AppController` read-only operations (such as thumbnail dictionary generation, status checks, and batching) to request metadata with `create=False`.
- Refactored `AppController` flag extraction (e.g., `uploaded`, `favorite`) to explicitly handle `None` values, replacing older, bulky type-checking logic that looked for both `dict` and `object` structures.

## 1.5.9 (2026-02-16)

- Full-Screen Mode: Press F11 to toggle fullscreen in loupe view
- Spark Line Display: Grid view now shows upload progress indicators per folder.
- Optimized grid view performance and prefetch behavior.
- Added EXIF brief display in status bar showing ISO, aperture, shutter speed, and capture time.
- Enhanced metadata display with camera-style shutter speed formatting.
- Added new thumbnail badges for Backups (Bk) and Developed (D) variants.
- Improved cache eviction handling and thread-safety for concurrent operations.
- Fixed a bug where deleting an image could mess up the batch selection ranges if the delete was cancelled, failed, or undone.

## 1.5.8 (2026-02-13)

- Instant delete: move recycle/permanent delete to background thread; debounce refresh; improved undo handling.
- Users can now filter by flags (uploaded/stacked/edited/restacked/favorite)
- Fixed bugs in grid view
- Added **Jump to Last Uploaded** (Alt+U + menu item) to jump to the most recently-uploaded photo in the folder.
- Improved **shutdown safety**: saving and delete/recycle operations now finish cleanly on exit to avoid data loss.
- Improved **thumbnail responsiveness**: visible thumbnails are now queued with higher priority than background prefetch.
- Improved **prefetch stability/performance**: prefetch work runs on daemon threads and cleans up finished futures.
- UI tweaks: recycle-bin details text is selectable and uses updated colors; metadata filename now shows RAW extension when present (e.g., `IMG_0001.JPG + ORF`).
- Helicon Focus: Avoid a race condition by deferring deletion of temporary file lists until app shutdown.

## 1.5.7 (2026-02-09)

- Auto levels is now much faster!
- Images can now be tagged as favorite, and there is a menu item to add favorited images to the batch.
- Avoid full directory rescan after quick saves by inserting the backup file into the cached list via bisect using indexer sort rules.
- Speed up AWB (Lab) by subsampling from editor float_image; add no-op thresholds + clearer “direction” labels.
- Improve auto-levels/AWB UX: detailed status messages and per-stage timing logs (compute/save/list/total).
- Track last auto-levels detail string for “saved” message reuse; minor import/indexer integration tweaks.
- Centralize canonical image sort key in indexer; store developed adjacency name on ImageFile.
- Sync filename filter to the thumbnail grid model (apply/clear) and cancel stale thumbnail prefetch jobs so filtered thumbnails load quickly.
- Add debug timing logs for auto-levels and auto white balance (subsample/mask/Lab compute) to pinpoint slow stages.
- Add debug-only timing breakdowns for image load, auto-levels percentile analysis, and save pipeline in `ImageEditor`.
- Refactor `ThumbnailModel` filtering into `set_filter()` with an active filter state; assert refresh runs on the GUI thread to catch threading mistakes.`
- Export performance: Skip the expensive sRGB→Linear→sRGB round-trip when no linear-space edits are active (WB/exposure/highlights/shadows/clarity/texture/sharpness), and clamp export output to [0,1] on that path.
- Save performance: Avoid float_image.copy() during export when the edit set guarantees the pipeline won’t mutate the input buffer.
- Load performance: Apply EXIF orientation on the 8-bit Pillow path before float conversion (rotate uint8), and only rotate the float buffer on the 16-bit OpenCV path.
- Logging/robustness: Switch warnings/errors to lazy log formatting and improve load/save diagnostics.
- Quick Auto Levels saves are faster for regular JPGs by using a lightweight “levels-only” save path when possible.
- Folder refreshes from filesystem changes are now debounced (grouped together), so you get fewer slow rescans during saves.
- Backup images (`*-backup.jpg`, `*-backup2.jpg`, etc.) are no longer shown in the image list.

## 1.5.6 (2026-02-08)

### Performance

- Debounced `metadataChanged` / `highlightStateChanged` emissions to reduce UI overhead during rapid navigation.
- Increased default prefetch radius to **6** and raised prefetch worker cap to **8** for smoother fast navigation.
- Added optional `[DBGCACHE]` timing logs for image request/decode and UI refresh paths when `debug_cache` is enabled.

### Stability

- Refactored shutdown into `shutdown_qt()` (main thread) and `shutdown_nonqt()` (background-safe), wired from `aboutToQuit` in `main()` with a timeout/stacks fallback to diagnose hangs.
- Added cooperative cancellation and `cancel_futures=True` shutdown behavior to both main image and thumbnail prefetchers.
- Ensured thumbnail “ready” callbacks run on the Qt thread when available; hardened cancellation/callback ordering to avoid deadlocks and worker-thread Qt warnings.
- Enabled Ctrl-C termination via SIGINT handling and a periodic Qt timer to allow Python signal processing.

## 1.5.5 (2026-02-07)

### Changed

- Image save behavior in the editor is now navigation-aware:
  - Only clear editor state / close editor UI when the user is still on the same image.
  - Only perform a full list refresh + re-select logic when the user is still on the same image.
  - If the user navigated away, preserve their selection and only invalidate the saved image’s cache entry.

- Recycle/delete of JPG+RAW pairs is now more atomic and robust:
  - Check RAW existence **before** any moves to avoid post-move existence ambiguity.
  - Move JPG first; only attempt RAW move if JPG succeeds and RAW existed.
  - If RAW move fails after JPG succeeds, roll back the JPG move to keep pairs consistent.
  - Track `raw_moved` based on whether RAW existed and whether it was moved successfully.

- Cache invalidation after edits is now targeted instead of global:
  - Replace multiple `image_cache.clear()` calls after save/export with `image_cache.pop_path(saved_path)` to invalidate only the edited file.

- Keep internal path→index lookup consistent:
  - Rebuild the path-to-index map after operations that mutate the image list, including after recycle/rollback flows.

### Fixed

- Rotation/autocrop and straighten edge handling:
  - Use `floor()` instead of `round()` in inscribed-rectangle and crop coordinate math to reduce off-by-one drift.
  - Skip inset trimming for exact 90° rotations to preserve full dimensions and avoid unnecessary cropping.

## 1.5.4 (2026-02-04)

### Fixed

- Image rotation fixed - no more black wedges on the edges of the image.
- Prevented “undo delete” from resurrecting files when recycle/rollback fails: if a JPG can’t be restored after a partial delete, it’s marked as deleted (`jpg_moved=True`), a warning is shown, and a `recycled_jpg_path` breadcrumb is stored for potential cleanup.
- Improved crop behavior when straightening/rotating with `expand=True` by transforming crop coordinates from original image space into the expanded canvas.
- Prevented exporting with stale preview-resolution blur caches by validating cached array shapes against the current Y channel dimensions.
- Improved highlight recovery by switching to an adaptive rational compression shoulder (new `k` parameter) and added tests for identity-at-zero, pivot invariance, and increasing compression with higher amount.
- Fixed QML empty-state message timing by only showing “No images in this folder” after the folder has been scanned at least once.
- Improved Escape key reliability during crop/rotation by explicitly re-focusing the loupe view.

### Changed

- Refactored deletion into a unified core deletion engine (`_delete_indices`) shared by loupe, grid cursor, grid selection, and batch deletion paths.
- Deletion now uses an optimistic UI update for instant feedback, with deferred/coalesced disk refresh to avoid flicker and “deleted items reappear” issues.
- Grid deletion now supports multi-selection and cursor deletion through a single entry point, rebuilding the path→index mapping for reliable lookup.
- Image saving is now offloaded to a background thread to keep the UI responsive:
  - Added an `isSaving` state to disable Save actions and show “Saving…” feedback.
  - Prevented “surprise close” by only auto-closing the editor if the user is still on the same image when the save completes.
- Improved recycle-bin cleanup on quit:
  - Replaced the simple message dialog with a richer dialog showing per-bin counts (JPG/RAW/other) and an optional detailed file list.

### UI

- Resized the Image Editor dialog to accommodate the saving state/controls.
- Enhanced recycle bin cleanup dialog layout and interaction (expandable detailed list, clearer button actions).

## 1.5.3 (2026-01-27)

### Added

- New **Thumbnail Grid View** (folder-style browser) with a fast thumbnail pipeline:
  - `ThumbnailModel`, `ThumbnailProvider`, `ThumbnailPrefetcher`, `ThumbnailCache`, and `PathResolver` integrated into `AppController`.
  - App now defaults to starting in grid view (thumbnail mode) and initializes the model/resolver on startup.
  - Registered a dedicated QML image provider (`thumbnail://...`) and exposed `thumbnailModel` to QML.
- UI controls to switch between **Thumbnail View** and **Single Image View**:
  - Menu item in the actions menu to toggle views.
  - `T` shortcut to toggle grid/loupe view.
  - Grid-mode status bar controls for selection count, clear selection, refresh, and quick return to single image.

### Changed

- Implemented grid/loupe view switching using a `StackLayout` in `Main.qml` to keep both views loaded and preserve state while toggling.
- Improved grid-to-loupe opening performance by adding an O(1) resolved-path → index map (`_path_to_index`) for quick lookup when opening an image from the grid.
- Directory changes now refresh thumbnail infrastructure:
  - Clear thumbnail cache before refresh to avoid stale thumbnails.
  - Update model directories, refresh, update resolver, and emit `gridDirectoryChanged`.
- Grid selection count is now exposed efficiently to QML via `uiState.gridSelectedCount` (avoids copying full selected-path lists just to display counts).

### Fixed

- Thread-safety for thumbnail completion callbacks:
  - Thumbnail decode completion now hops to the GUI thread via an internal signal (`_thumbnailReadySignal`) using an explicit `Qt.QueuedConnection`.
  - Added guards to avoid model updates during/after shutdown.
- Added shutdown safety for thumbnail prefetcher (guard against partial initialization).

## 1.5.2 (2026-01-25)

### Added

- **Highlight recovery telemetry + UI indicators**
  - New highlight state analysis in the editor pipeline (headroom/clipping/near-white metrics) and a UI signal (`highlightStateChanged`) to keep it live.
  - Image editor dialog now shows **Headroom** and **Clipped** indicators under the histogram when relevant.
- **Unified EXIF orientation handling**
  - Editor now **bakes EXIF orientation into pixels on load** (Pillow original + float master buffer), and saving **sanitizes Orientation to 1** to prevent double-rotation in viewers.
  - Prefetcher now applies EXIF orientation in a **single unified post-decode block**, reusing pre-read EXIF when available.
- **Optional OpenCV dependency support**
  - Centralized optional OpenCV usage (`optional_deps`) with fallbacks (e.g., Pillow-based Gaussian blur fallback when OpenCV is unavailable).
  - Tests updated to skip/patch appropriately when OpenCV isn’t installed.

### Changed

- **Save flow restored to “old behavior”**
  - Saving now: **closes editor → clears editor state → refreshes image list → reselects saved image → clears cache/prefetches → syncs UI**.
  - Save errors now surface as user-visible status messages with safer exception handling.
- **Histogram rendering and layout improvements**
  - Histogram panel height increased; channel labels expanded (Red/Green/Blue); non-minimal histogram display enabled.
  - Single-channel histogram drawing now downsamples using **max-pooling** when canvas width is smaller than bin count to reduce aliasing/spikes.
- **Slider double-click reset robustness**
  - Replaced heuristic double-click logic with `TapHandler` double-tap reset and removed competing `slider.value` writers for more deterministic behavior.
- **Color/edit pipeline tuning**
  - Contrast and saturation slider sensitivity reduced (scaled effect).
  - Headroom “safety” shoulder moved to linear space (`_apply_headroom_shoulder`) replacing the old sRGB-side shoulder.
  - Auto-levels now kicks the preview worker for immediate visual feedback; histogram updates are guarded by visibility in more places.

### Fixed

- **EXIF orientation “double rotation” bugs**
  - Saving now consistently drops/sanitizes EXIF when orientation can’t be safely serialized, preventing incorrect viewer rotations.
  - Developed JPG sidecar EXIF from a paired JPEG is sanitized for Orientation as well.
- **Prefetch stability under rapid scrolling**
  - ImageProvider keepalive queue increased (32 → 128) to reduce crashes from QML/texture lifetime mismatches during thrash.
- **RawTherapee Windows path detection**
  - Improved version selection by sorting detected installs via a version-aware path component key (e.g., `5.10` > `5.9`).

## [1.5.1] - 2026-01-23

### Added

- Added experimental RAW processing via Rawtherapee
- Added explicit **JPEG vs RAW editing modes** with UI + signals to keep QML and backend in sync (`editSourceModeChanged`, `saveBehaviorMessage`). RAW mode can develop to a 16-bit working TIFF and optionally write a `*-developed.jpg` output while leaving the original JPEG untouched.
- Added **RAW development workflow** via RawTherapee **CLI** (`rawtherapee-cli`) with configurable extra args, better error reporting, output validation, and timeout handling.
- Added editor quality upgrades: **16-bit aware editing pipeline** using float32 working buffers, sRGB↔linear conversions for “true headroom” edits, OpenCV Gaussian blur helpers, and new **Texture** control.
- Added editor metadata display in the window title (filename + detected bit depth).
- Added robust undo/restore helper (`_restore_backup_safe`) to better handle locked files and tricky restore scenarios.
- Added support for indexing and displaying `*-developed.jpg` images and **orphaned RAWs** in the browser list; updated pairing test expectations accordingly.

### Changed

- Reworked README installation instructions:
  - macOS recommended flow with **Python 3.12** (Homebrew) + venv + `pip install .`
  - Simplified run command (`faststack`) and clarified Windows/Linux steps.
- Switched RawTherapee path detection defaults from GUI executable to **CLI executable** on Windows/macOS/Linux.
- Improved Prefetcher decode behavior by using TurboJPEG **only for JPEGs**, with a Pillow fallback for non-JPEG formats or decode failures.
- Centralized navigation state changes (`_set_current_index`) and ensured edit mode resets appropriately on navigation (defaults back to JPEG unless RAW-only).

### Fixed

- Fixed editor memory usage by clearing large editor buffers when the editor closes and resetting cached preview state.
- Fixed a QML slider double-click reset edge case where the slider could remain in a pressed/dragging state (force release via a short disable/reenable tick).
- Fixed histogram scheduling/thread-safety issues by tightening locking around pending/inflight state and improving failure handling when preview data is missing or executor submission fails.

## [1.5.0] - 2025-12-01

- Fixed rotating images via the crop interface.
- Control-1 zooms to 1:1 magnification (100%). Control-2 to 200, etc to control-4 (400%).

## [1.4.0] - 2025-12-01

- Changed how image caching works for even faster display.
- Pressing H brings up a RGB histogram which is designed to show even a little bit of highlight clipping and updates as you zoom in.
- Added batch delete with confirmation dialog.
- Added the --cachedebug command line argument which gives info on the image cache in the status bar. Doesn't seem to slow down the program at all, just takes up room in the status bar.- Added a setting that switches between image display optimized for speed or quality.
- **Auto-Levels:** Automatic image enhancement with configurable threshold and strength (L key)
- **Image Metadata:** Extract and display EXIF metadata (I key)
- **Image Processing:** Auto white balance, texture enhancement, and straightening
- **Crop Operations:** Fixed crop functionality with rotation support

## [1.3.0] - 2025-11-23

- Added the ability to crop images, via the cr(O)p hotkey. It can be a freeform crop, or constrained to several popular aspect ratios.
- Sorts images by time.
- Added the Stack Source Raws feature in the Action menu - if you import your images with stackcopy.py --lightroomimport (https://github.com/AlanRockefeller/faststack) and you are viewing a photo stacked in-camera, this feature will open the raw images that made this stack in Helicon Focus.
- Some fixes to the image cache - it doesn't expire when it shouldn't, does expire when it should, and warns you when the cache is full so you can consider increasing the cache size in settings.

## [1.2.0] - 2025-11-22

- Fixed menus, they now work well and look cool.
- Updated auto white balance to make it better, and put some controls for it in the settings

## [1.1.0] - 2025-11-22

### Major Features

- **Built-in Image Editor:** Full-featured image editor with draggable window
  - Exposure, highlights, shadows, whites, blacks, brightness, contrast
  - White balance (Blue/Yellow and Magenta/Green axes)
  - Auto White Balance button using grey world assumption
  - Saturation, vibrance, clarity, sharpness
  - Vignette effect
  - Rotation (90°, 180°, 270°)
  - EXIF metadata preservation (GPS, camera settings, timestamps)
  - Press `E` to open editor, `Ctrl+S` to save
  - Sequential backup naming (filename-backup.jpg, filename-backup2.jpg, etc.)

- **Quick Auto White Balance:** Press `A` key for instant auto white balance
  - Uses grey world assumption algorithm
  - Automatically saves with backup
  - Full undo support with Ctrl+Z

- **Enhanced Batch Display:** Batch counter shows total selected images
  - `B` key toggles images in/out of batch selection

### UI/UX Improvements

- **Updated Key Bindings Dialog:** Added documentation for new features
  - Auto white balance (A key)
  - Image editor toggle (E key)

## [1.0.0] - 2025-11-21

### Major Features

- **Batch Selection System:** New batch selection mode for drag-and-drop operations
  - `{` to begin batch, `}` to end batch, `|` to clear all batches
  - `X` or `S` keys remove individual images from batches/stacks (shrinks or splits ranges)
  - Batches automatically cleared after successful drag operation
  - Multiple files can now be dragged to browsers and external applications simultaneously
- **Manual Flag Toggles:** Added keyboard shortcuts to manually control metadata flags
  - `U` toggles uploaded flag
  - `Ctrl+E` toggles edited flag
  - `Ctrl+S` toggles stacked flag
- **Edited Flag Tracking:** New metadata flag for images edited in Photoshop
  - Displays "Edited on [date]" in status bar (green)
  - Can be manually toggled with `Ctrl+E`
- **Jump to Image Dialog:** Press `G` to jump directly to any image by number
  - Dynamic input field sizing based on image count
  - Proper keyboard event capture while dialog is open

### UI/UX Improvements

- **Auto Zoom Reset:** Image view automatically resets to fit-window after drag operations
- **Smooth Window Dragging:** Fixed flickering when dragging title bar by using global coordinates
- **Status Bar Enhancements:**
  - Added batch info display (green badge showing position/count)
  - Added uploaded status display
  - Added edited status display

### Bug Fixes

- **Multi-file Drag:** Simplified drag implementation to work correctly with Chrome and other browsers

## [0.9.0] - 2025-11-20

### Performance Improvements

- **Zero-Copy JPEG Read:** Eliminated memory copy by passing mmap directly to decoders, reducing I/O time by 25-60% for large JPEGs.
- **Filter Performance:** Cached image list in memory to eliminate disk scans on every filter keystroke (100-1000x faster for large directories).
- **Smart Cache Management:** Removed unnecessary cache clearing on resize/zoom - LRU naturally evicts old entries while allowing instant reuse.
- **Generation Thrashing Fix:** Navigation no longer increments generation counter, preventing cache invalidation on every keystroke.
- **Directional Prefetching:** Asymmetric prefetch now biases 70% ahead and 30% behind in travel direction for faster sequential browsing.
- **ICC Transform Caching:** Cached ICC color transforms to eliminate repeated transform builds during color-managed viewing.
- **TurboJPEG for ICC:** ICC color path now uses TurboJPEG for decode+resize, then Pillow only for color conversion.

### Features

- **JPG Fallback for Helicon:** Helicon Focus stacking now works with JPG-only workflows when RAW files absent.
- **Comprehensive Timing Instrumentation:** Added detailed decode timing logs in debug mode for performance analysis.
- **Jump to Photo:** Press `G` to jump directly to any image (feature documented more fully in [1.0.0]).

## [0.8.0] - 2025-11-20

- Backspace key now deletes images (in addition to Delete key). Control-Z restores.

- Photoshop integration now automatically uses RAW files when available, falling back to JPG.
- We now have some new color modes in the view menu to make the images in your monitor reflect reality. ICC profile mode works best on my system - try it if the images are over-saturated - or turn down the saturation in saturation mode. Test it out by loading an image in Faststack and Photoshop or another image viewer and make sure the colors look the same.

## [0.7.0] - 2025-11-20

### Added

- **High-DPI Display Support:** Images now render at full physical pixel resolution on 4K displays by accounting for `devicePixelRatio` in display size calculations.
- **Ctrl+0 Zoom Reset:** Added keyboard shortcut to reset zoom and pan to fit window (like Photoshop), with visual feedback.
- **Active Filter Indicator:** Footer now displays active filename filter in yellow bold text for better visibility.
- **Directory Path Display:** Title bar now shows the current working directory path, centered between menu and window controls.

### Fixed

- **Property Name Mismatch:** Corrected `get_stack_summary` to `stackSummary` in UIState to match QML property naming conventions.
- **FilterDialog Theme Support:** Enhanced FilterDialog with proper Material theme support and background styling for consistent dark/light mode appearance.
- **Missing Signal Emissions:** Added `stackSummaryChanged` signal emission when stacks are created, cleared, or processed.

### Changed

- **Improved Error Handling:** Replaced broad `Exception` catches with specific exception types (`OSError`, `subprocess.SubprocessError`, `FileNotFoundError`, `IOError`, `PermissionError`).
- **Better Logging:** Changed `log.error()` to `log.exception()` to include full tracebacks for debugging.
- **Argument Parsing:** Now uses `shlex.split()` with platform-aware parsing (Windows vs POSIX) for proper handling of quoted paths and special characters.

### Testing

- **Executable Validator Tests:** Added comprehensive test suite for executable path validation with 8 test cases covering various security scenarios.

## [0.6.0] - 2025-11-03

### Fixed

- Resolved an issue where the prefetch range was not being applied correctly after changing the prefetch radius in settings.
- Corrected `decode_jpeg_thumb_rgb` to ensure that thumbnails generated by PyTurboJPEG do not exceed the `max_dim` by falling back to Pillow resizing when necessary.
- Addressed excessive metadata queries during application startup by deferring UI synchronization until after images are loaded.
- Fixed a bug where the zoom state callback was not firing, leading to low-resolution images being served when zoomed in.
- Resolved a QML error "Cannot assign to non-existent property 'scaleTransform'" by correctly placing the scale change handlers within the `Scale` transform.
- Handled the empty image files case in preloading to prevent unnecessary processing and correctly update the UI.

## [0.5.0] - 2025-11-03

### Added

- Load full-resolution images when zooming in for maximum detail.
- Call Helicon Focus for each defined stack when multiple stacks are present.

### Changed

- The filesystem watcher is now less sensitive to spurious modification events, reducing unnecessary refreshes.
- The preloading process now shares the same thread pool as the prefetcher for better resource utilization.
- Stacks are now cleared automatically after being sent to Helicon Focus.

### Fixed

- Corrected a `ValueError` in `PyTurboJPEG` caused by unsupported scaling factors.
- Resolved an `AttributeError` in the JPEG scaling factor calculation.
- Fixed an issue where panning the image was not working correctly.
- Addressed a bug where panning speed was incorrect at high zoom levels.
- Ensured that stale prefetcher futures are cancelled when the display size changes.

### Performance

- Improved image decoding performance by using `PyTurboJPEG` for resized decoding.
- Tuned the number of prefetcher thread pool workers based on system CPU cores.
- Replaced synchronous file reads with memory-mapped I/O for faster image loading.
- Optimized image resizing by using `BILINEAR` resampling for large downscales.
- Debounced display size change notifications to reduce redundant UI updates.

## Version 0.4

### Todo

Make it use the full res image when zooming in
When multiple stacks are selected, call Helicon multiple times
After Helicon is called, clear the stacks
Fix S key - I guess it should remove an image from the stack? Clarify what it does now.

### New Features

- **Two-tier caching system:** Implemented a two-tier caching system to prefetch display-sized images, significantly improving performance and reducing GPU memory usage.
- **"Preload All Images" feature:** Added a new menu option under "Actions" to preload all images in the current directory into the cache, ensuring quick access even for unviewed images.
- **Progress bar for preloading:** Introduced a visual progress bar in the footer to display the status of the "Preload All Images" operation.

### Changes

- **Theming improvements:** Adjusted the Material theme to ensure the menubar background is black in dark mode, providing a more consistent user experience.
- **Window behavior:** Changed the application window to a borderless fullscreen mode, allowing for normal Alt-Tab behavior and better integration with the operating system.

## Version 0.3

### New Features

- Implemented a "Settings" dialog with the following configurable options:
  - Helicon Focus executable path (with validation).
  - Image cache size (in GB).
  - Image prefetch radius.
  - Application theme (Dark/Light).
  - Default image directory.

## Version 0.2

### New Features

- Added an "Actions" menu with the following options:
  - "Run Stacks": Launch Helicon Focus with selected files or all stacks.
  - "Clear Stacks": Clear all defined stacks.
  - "Show Stacks": Display a dialog with information about the defined stacks.
- Pressing the 'S' key now adds or removes a RAW file from the selection for processing.
- Implemented tracking for stacked images:
  - `EntryMetadata` now includes `stacked` (boolean) and `stacked_date` (string) fields.
  - `launch_helicon` records stacking status and date upon successful launch.
  - The footer in `Main.qml` displays "Stacked: [date]" for previously stacked images.

### Changes

- Pressing the 'Enter' key will now launch Helicon Focus with the selected RAW files. If no files are selected, it will launch with all defined stacks.
- Refactored the theme toggling logic in `Main.qml` to use a boolean `isDarkTheme` property for more robustness.

### Bug Fixes

- Fixed an issue where both the main "Enter" key and the numeric keypad "Enter" key were not consistently recognized.
- The "Show Stacks" and "Key Bindings" dialogs now correctly follow the application's theme (light/dark mode).
- Fixed a bug that caused the "Show Stacks" dialog to be blank.
- Resolved a `NameError` caused by using `Optional` without importing it.
- Corrected an import error for `EntryMetadata` in the tests.
- Updated a test to assert the correct default version number.
- Fixed a `TypeError` in tests caused by a missing `stack_id` field in the `EntryMetadata` model.
- Resolved a QML issue where `anchors.fill` conflicted with manual positioning, preventing panning and zooming.
- Corrected the `launch_helicon` method to only clear the `selected_raws` set if Helicon Focus is launched successfully.
- Resolved `TypeError` and `Invalid property assignment` errors in QML related to settings dialog initialization and property bindings.
- Fixed QML warnings related to invalid anchor usage in `Main.qml`.
- Fixed missing minimize, maximize, and close buttons by correctly configuring the custom title bar.
- Resolved QML warnings about `mouse` parameter not being declared in `MouseArea` signal handlers.
