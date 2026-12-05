# RAW development: evidence-first plan

**Status:** Revised proposal, 2026-12-04  
**Supersedes:** The broader architecture in commit 157aa4493f38c0ff223d3caa9c05cea49d8a0784 (retained in Git history).

## 1. Goal and evidence

Improve P (PhotoCraft working TIFF), Develop RAW, and W (RAW white balance JPEG), then investigate unattended development of a day's photos. Editing Ready and Upload Ready are distinct, user-selectable goals. Batch should default to Upload Ready; P should default to Editing Ready. Preserve the original RAW and JPEG, existing edits, and scientific detail.

Evidence so far: on one ISO 200 OM-1 flash macro photograph shot in i-Enhance mode, the camera JPEG was preferred; Adobe Camera Muted and Portrait with RawTherapee histogram matching came close. This is not enough evidence to choose a universal profile, fit a scene model, or justify a calibration database.

The photographer uses multiple picture modes, flash, ambient light, external LED, and mixed illumination. Existing edited JPEGs are imperfect and are not optimal training targets. Flash EXIF is a useful clue, not a guarantee of dominant illumination; LED can be invisible to EXIF.

**Decision:** implement the small shared-engine improvements now, and run a disposable pilot before committing to the former phases 3–9. A fixed per-camera recipe may be sufficient. Prefer the simplest solution that demonstrates a meaningful, repeatable improvement.

## 2. Immediate implementation (small PRs)

### PR 1 — Shared rendering function, compatibility only

Existing integration points:
- `faststack/app.py`: Develop RAW backend, currently a 60-second timeout and nonempty output check.
- `faststack/controller/raw_white_balance.py`: `build_raw_awb_command`, `_raw_awb_run_pass`, `_raw_awb_worker`, currently 180-second timeout, Pillow verification and cancellable subprocess.
- `faststack/io/rawtherapee_profile.py`: existing ISO profile discovery, band selection and explicit argument handling.
- `faststack/controller/image_editor_handoff.py`: PhotoCraft handoff via working TIFF.

Add a single small rendering module (for example `faststack/io/rawtherapee_render.py`). Keep profile selection in the existing profile module. A function taking executable, input path, output path, ordered CLI arguments, timeout and optional cancellation/process hooks is sufficient. Reuse child environment, platform-specific subprocess handling, tool output logging, timeout handling and output validation. No Qt dependency in the function. Callers retain their existing worker threads, progress reporting, cancellation ownership, temporary-file lifecycle, save/undo and editor handoff.

Do not homogenize the existing command lines, timeout or default profile semantics in this refactor. Keep P/Develop RAW 60 s and W 180 s initially; any timeout change is a separate policy decision. Check output format and readability; for TIFF verify actual 16-bit samples via TIFF tags rather than Pillow's displayed RGB mode. Test using a fake subprocess and small image fixtures. Preserve explicit -p/-d/-s/-S behavior.

Gate: existing P, Develop RAW and W regression tests pass, and the existing arguments and successful output are unchanged except that corrupt outputs are rejected. No new calibration machinery.

### PR 2 — Profile selection and TIFF provenance

A recipe is simply an ordered list of PP3 paths. RawTherapee applies repeated -p profiles in order, starting from neutral values (or the configured default with -d); -s/-S applies the input sidecar last. Use a base ISO profile, optional camera DCP overlay, optional objective overlay, then explicit user choices. Do not create a recipe class hierarchy or generic resolver framework.

- Keep the existing ISO Low/Medium/High thresholds (800 and 3200) and missing-ISO behavior; validate threshold ordering if needed.
- Add an opt-in shared camera/overlay setting. W can use the ISO-band base plus its WB overlay rather than -d, with legacy W behavior still selectable/default until evaluated. This is an intentional behavior change, separate from the refactor.
- For P and Develop RAW, allow an imported camera DCP/PP3 overlay. Keep the current legacy base when none is selected.
- Editing Ready and Upload Ready may later be two named overlay files. Start empty or conservative until evidence supports differences. Custom remains the existing args mechanism; scientific color waits for a target-based workflow.
- Do not bundle Adobe profiles; use locally installed profiles or independently licensed alternatives.
- Use -O to save RawTherapee's output processing parameters. Verify exact sidecar naming and contents on supported versions, including whether automatically computed curves are represented. Store a small adjacent JSON fingerprint with input identity (size/mtime), ordered profile content hashes, relevant external DCP/CLUT dependencies, effective args, renderer version, and output TIFF size/mtime. A PP3 alone does not detect a changed RAW or external profile.
- When the TIFF's fingerprint differs, treat it as potentially manually edited. Never automatically overwrite it; let the user regenerate a separate copy or explicitly replace it. If an unmodified generated TIFF has stale provenance, offer regeneration. Existing TIFFs lacking provenance remain usable and are treated conservatively.
- Stage output in a temporary file on the destination filesystem; publish after verification, and publish the provenance last. Missing/mismatched provenance must never imply safe automatic overwrite.

Gate: demonstrate P and W with explicit profile overlay, including paths with spaces, no silent missing-profile fallback, and protected manually edited TIFFs. Verify tagged 16-bit TIFF colors and headroom in PhotoCraft. Do not assume TIFF bit depth alone preserves RAW dynamic range.

### PR 3 — Small independent W highlight fix

Today the first render triggers compression when the fraction of pixels with any RGB channel >=250 exceeds the existing threshold; the second render is accepted without comparison.

Keep the original output and remeasure the second pass with the same metric. Accept automatic compression only when it actually improves the metric; otherwise retain the first render and log the reason. Preserve explicit fixed compression behavior. A failed optional second pass should not discard an otherwise valid first pass unless cancelled. Test improved, unchanged, worse, failed and cancelled cases. This is a near-white proxy, not proof of RAW clipping or color quality. More advanced scoring should wait for real failures; do not claim this test ensures better appearance.

## 3. Disposable experiment (before calibration infrastructure)

Use the standalone [pilot script](experiments/rawdev_pilot.py), not a new application feature. Select approximately 30 verified original RAW/JPEG pairs from several shooting sessions. Use examples of white/cream fungi, dark subjects, saturated colors, insects, vegetation and broader habitat photos. Include flash, ambient, external LED and mixed illumination, multiple camera picture modes, varied ISO and apertures. Avoid near-duplicate frames and focus stacks. Aim for roughly 20 discovery photos and 10 independent holdout photos; assign entire shooting sessions to one split.

The manifest is a CSV with columns:

```csv
raw,jpeg,lighting,session,split
/path/to/photo.ORF,/path/to/original.JPG,flash,day1,discovery
/path/to/another.ORF,/path/to/another.JPG,ambient-led,day2,holdout
```

Choose actual unedited JPEGs, not automatically any backup. Paths may be relative to the manifest. Label lighting where known; use unknown if not. Avoid adding personal paths or photographs to Git.

The pilot renders five candidate recipes plus the original JPEG reference, using identical output quality and camera WB where the default baseline permits. The stock baseline is retained exactly; imported DCP candidates do not add WB or other creative changes.

| ID | Recipe |
|---|---|
| stock | Current ISO Auto-Matched profile |
| muted-matched | ISO base + Camera Muted, histogram matching on / DCP tone curve off |
| portrait-matched | ISO base + Camera Portrait, histogram matching on / DCP tone curve off |
| natural-matched | ISO base + Camera Natural, histogram matching on / DCP tone curve off |
| muted-native | ISO base + Camera Muted, histogram matching off / DCP tone curve on |
| camera-original | Original JPEG, unchanged |

The last two Muted variants isolate the tone-rendering choice for the same DCP. The native variant is RawTherapee's rendering with DCP curve enabled, not a claim to duplicate Adobe Camera Raw. DCP look tables, hue/saturation maps and baseline exposure remain enabled in both variants. The previously supplied script explicitly set histogram matching and DCP tone curve oppositely; nevertheless, inspect effective PP3 and actual renders, as look tables may depend on the intended curve. Before running all 30, inspect a single pair and confirm the chosen profile loads, its PP3 settings are honored, and geometry/color space are consistent. Do not run the full pilot if that check fails.

On Linux with the user's existing Adobe installation, from a checkout containing the pilot:

```bash
python docs/experiments/rawdev_pilot.py /path/to/pilot.csv /path/to/new-pilot-output
```

Requires RawTherapee CLI, ExifTool and Pillow (the existing FastStack Python environment is suitable if Pillow is installed). The pilot accepts alternate profile directories and a random seed; use --help. It is single-worker, creates a separate new output directory, keeps anonymized JPEGs in review/, and stores recipes, mapping, logs and metadata separately in private/. No source images are modified. The mapping is not shown in FastStack. Review the files in order by filename; a group shares a number and contains randomly ordered A–F candidates. Keep the key hidden until ratings are recorded. The copied original may have revealing EXIF or framing; avoid inspecting metadata during the blind review.

Use the same candidate set for both objectives, but rate separately:
- Upload Ready: best photo to upload without additional editing.
- Editing Ready: best starting appearance and recoverable-looking detail; then actually test 16-bit TIFF candidates for a small set with representative PhotoCraft edits. JPEG preview preference alone cannot establish editing latitude.

For each group and objective, record best and runner-up letters (ties or neither allowed) in the generated ratings CSV; optional reason tags: WB, hue, saturation, highlights, contrast, detail, overall. Alternatively compare a candidate directly to the original and record win/tie/loss. Review each group at a common display zoom; use full-size views for detail. Randomize discovery photo order, review holdout only after selecting the discovery recipe. Include a few repeated comparisons with reversed order to gauge rater consistency. Do not optimize settings on the holdout.

Compare coarse per-region color/tone statistics only if needed. Similar framing permits coarse blocks or region averages; no elaborate registration pipeline. Cropped or distorted views still require a framing check. Existing frame_crop_box/finalize_output handle W framing and orientation, not arbitrary geometric mask transfer.

## 4. Decision gates after the pilot

Use simple counts per objective and camera, with exploratory splits by flash/ambient/LED and picture mode. Record number of photos and wins/ties/losses against stock and original; a handful of images in a bucket is insufficient for a reliable winner. Prefer a shared recipe if subgroup evidence is weak. Check for obvious bad failures (color shifts, clipping, excessive contrast, lost detail). Inspect disagreements and rerate a few images. An independent holdout is mandatory before changing defaults.

| Observed result | Next step |
|---|---|
| One fixed DCP/PP3 consistently improves stock and competes with camera JPEG within rating variability | Ship optional fixed per-camera recipe; no learning infrastructure |
| Different fixed recipes clearly win for flash vs ambient or distinct picture modes | Simple explicit mapping/win tally; validate across independent sessions |
| A systematic residual remains after choosing the best DCP/tone combination | Fit only the residual on a larger verified set; express correction as PP3 RGB curves or a supported HaldCLUT, keeping RawTherapee the pixel pipeline |
| No fixed recipe works and context-dependent failures are repeatable | Add only the metadata or image feature needed to predict a specific decision; compare against fixed baseline |
| Subjective choices are inconsistent or evidence is insufficient | Keep current default; gather more diverse comparisons instead of fitting a model |
| Upload-ready output wins reliably | Add minimal folder-batch command and review workflow |
| Editing-ready appearance improves but edits expose poor headroom | Refine editing-ready overlay and test actual 16-bit TIFF edits |

Pilot is exploratory: 30 photographs cannot establish statistical equivalence to the camera JPEG or support a large conditional preference model. "Within noise" means practical indistinguishability at this stage, not a formal equivalence claim. Expand sample sizes where the outcome is uncertain. Record results and decisions in this document before authorizing further infrastructure.

## 5. Minimal batch workflow, if warranted

Start with a single-worker Actions > Optimize Photos from RAW command (plus an optional CLI entry point if useful). User chooses scope (selected/current folder), objective (Upload Ready default or Editing Ready) and output type (JPEG variant or 16-bit TIFF). No automatic replacement or upload initially. Reuse the common renderer and current FastStack review UI. Keep a camera JPEG as a valid winner.

No persistent queue or scheduling subsystem required. Each item is independently idempotent. Use deterministic output names or a manifest mapping, temporary same-filesystem output, validated atomic rename, effective PP3 and a small source/recipe/output fingerprint. Skip only verified unchanged results; changed sources/settings or edited outputs require review rather than overwrite. A crash leaves an incomplete result or missing provenance that can be safely retried. Rerun to resume. Separate rendering success/failure from review decisions. Check available disk space and keep one worker initially. Use temporary TIFFs only as needed; retain full-size TIFFs only when requested. Preserve metadata, crop/orientation and existing backup/undo behavior; transfer brush masks only once geometry has been verified in a later experiment.

## 6. What is explicitly deferred

No new SQLite schema, generic feature pipeline, calibration wizard, Bayesian optimization, Bradley–Terry model, multiple CLI applications, scene classifier, extensive module tree, resource scheduler, persistent job queue or automatic subject masks until an experiment demonstrates a need.

Ratings are valuable: CSV/JSON is sufficient initially. Generated renders, profiles, metadata and features can be recomputed or kept as files. Extract metadata on demand, reusing the ExifTool JSON approach in `faststack/io/focus_order.py` when integrating. Start with ISO, camera, picture mode, flash and manually supplied lighting/session. Expand only when a decision needs additional tags. Full EXIF/MakerNote dumps are not required for this experiment; this is a scope/utility decision, not a new privacy constraint. The source ORF remains available.

The earlier ideas remain in Git history as possible extensions: camera JPEG matching distinct from photographic preference and calibrated scientific color; optional fresh ratings; image-based lighting evidence; weak signals from older manual edits; session-level splits; model versioning/rollback if models exist; local non-generative adjustments; focus-stack consistency. Do not treat them as a committed roadmap.

## 7. References and completion criteria

- [RawTherapee CLI documentation](https://man.archlinux.org/man/extra/rawtherapee/rawtherapee.1.en) — repeated -p, -O, output formats.
- [RawPedia color management](https://rawpedia.pixls.us/color_management/) — DCP tone curve, hue/saturation and look tables.
- [Auto-Matched Curve discussion](https://discuss.pixls.us/t/auto-matched-curve/19110/7).
- [ExifTool Olympus tags](https://exiftool.org/TagNames/Olympus.html).

Immediate success: one tested shared render function, optional camera profile overlays, consistent opt-in ISO-band W, safer W highlight second pass and protected working TIFFs. Experimental success: enough independent comparisons to decide whether a fixed recipe or simple conditional mapping suffices. Rewrite the next phase from measured results rather than implement the former speculative architecture.
