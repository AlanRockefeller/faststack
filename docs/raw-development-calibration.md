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
- Use -O to retain the requested processing parameters, not a record of computed internal state. The auto-matched curve is calculated during rendering and is not serialized by this flag; the sidecar does not prove a DCP loaded. The adjacent JSON fingerprint is the provenance: source size/mtime, ordered profile and external DCP/CLUT hashes, effective arguments, renderer version and output size/mtime. Inspect logs and preflight images to test profile application; never infer successful loading from the sidecar alone.
- When the TIFF's fingerprint differs, treat it as potentially manually edited. Never automatically overwrite it; let the user regenerate a separate copy or explicitly replace it. If an unmodified generated TIFF has stale provenance, offer regeneration. Existing TIFFs lacking provenance remain usable and are treated conservatively.
- Stage output in a temporary file on the destination filesystem; publish after verification, and publish the provenance last. Missing/mismatched provenance must never imply safe automatic overwrite.

Gate: demonstrate P and W with explicit profile overlay, including paths with spaces, no silent missing-profile fallback, and protected manually edited TIFFs. Verify tagged 16-bit TIFF colors and headroom in PhotoCraft. Do not assume TIFF bit depth alone preserves RAW dynamic range.

### PR 3 — Small independent W highlight fix

Today the first render triggers compression when the fraction of pixels with any RGB channel >=250 exceeds the existing threshold; the second render is accepted without comparison.

Keep the original output and remeasure the second pass with the same metric. Accept automatic compression only when it actually improves the metric; otherwise retain the first render and log the reason. Preserve explicit fixed compression behavior. A failed optional second pass should not discard an otherwise valid first pass unless cancelled. Test improved, unchanged, worse, failed and cancelled cases. This is a near-white proxy, not proof of RAW clipping or color quality. More advanced scoring should wait for real failures; do not claim this test ensures better appearance.

## 3. Three small experiments before building infrastructure

Use [rawdev_pilot.py](experiments/rawdev_pilot.py) and [rawdev_tally.py](experiments/rawdev_tally.py), standalone disposable scripts. No application changes or database. Restrict this pilot to OM-1 ISO below 800 to keep demosaicing and NR regimes comparable. Select approximately 30 verified original, uncropped RAW/JPEG pairs across sessions, subjects, picture modes (including Vivid), flash, ambient, LED and mixed lighting. Include 8–10 problem JPEGs (color cast, clipped highlights, difficult shadows or other visible defects), identified before rendering. The sample is deliberately enriched for problems; do not infer prevalence or whole-library success rate from it. Prefer more independent holdout photos if feasible. Keep entire sessions in one split; avoid adjacent frames and focus stacks.

Manifest:

```csv
raw,jpeg,lighting,session,split,problem
/path/photo.ORF,/path/original.JPG,flash,day1,discovery,none
/path/another.ORF,/path/original2.JPG,ambient-led,day2,holdout,color-cast
```

### A. Profile discovery and upload-ready test

Default recipes: stock ISO Low, Muted matched, Portrait matched, Natural matched, Vivid matched, Muted native, plus camera original. Matched variants turn off DCP tone curve; native turns off histogram matching and enables DCP tone curve. Matched curves are calculated using each candidate's DCP settings; color and tone are not assumed mathematically independent.

Run one-photo preflight first. Check profile loading, visually confirm framing and color space, and check whether matched candidates are distinguishable. Near-identical candidates (coarse sRGB thumbnail RMS <=0.75 on every channel) fail a group by default. Investigate logs and verify the DCP path; collapse redundant recipes using --recipes or explicitly allow legitimate near-identical candidates after inspection. This heuristic detects some silent failures but cannot certify that a DCP loaded. Keep Vivid in the comparison unless evidence supports dropping it. Seven candidates initially; collapse redundant profiles before discovery where justified.

```bash
python docs/experiments/rawdev_pilot.py pilot.csv pilot-output --stage preflight
python docs/experiments/rawdev_pilot.py pilot.csv pilot-output --stage discovery
```

Use the same --recipes selection, seed and AWB method for subsequent stages. All JPEG candidates (including originals) are orientation-normalized, converted to tagged sRGB, center-cropped to common dimensions and re-encoded at quality 95, 4:4:4 with EXIF stripped. The common crop assumes small centered RAW margins and verified uncropped full-size camera originals; reject >5% dimension discrepancy and visually check alignment. It is not precise registration. File sizes can still differ due to content and compression. Unprofiled sources are assumed sRGB; verify this when selecting references. Original files remain untouched.

Review shuffled groups in FastStack without opening private/plan.json. Record a complete ranking with ties, e.g. C>A=E>B>D>F for six candidates (include all letters present), plus any unacceptable letters, and notes. There is one finished-render ranking, not an artificial second JPEG-based editing-ready ranking. Three discovery base groups are repeated in reversed order, randomly interspersed and anonymously renumbered. Tally excludes repetitions from win counts and measures pairwise agreement separately. Use a consistent screen/zoom and check full-resolution detail.

Failures are isolated by group. Rerunning identical arguments skips complete groups verified by content hash and retries incomplete groups. Configuration and source/profile fingerprints guard against mixing runs. A failed near-duplicate group is reported and the run returns nonzero; inspect before proceeding. Existing ratings are retained. This is a disposable pilot, not a production batch queue.

### B. W and problem-photo comparison

For problem photos add a separate blind three-way JPEG group: camera original, legacy W (configured default via -d plus auto WB), ISO Low W (ISO profile plus identical auto WB). Both W variants use the same proposed second-pass acceptance rule: compare the near-white fraction before/after and retain first if no improvement; default Auto method, configurable. This isolates the base-profile change, not an exact reproduction of current W (current W accepts the compressed second pass unconditionally and defaults to JPEG quality 95). Compare wins/ties/losses against legacy W and camera original. To compare W with the best DCP recipe directly, use a subsequent small common-group test if necessary. Evaluate color casts separately from clipping/noise; auto WB may not fix non-WB problems.

### C. Holdout and editing-ready TIFF test

After discovery ratings are complete, score without changing the tally rules:

```bash
python docs/experiments/rawdev_tally.py pilot-output/discovery
python docs/experiments/rawdev_tally.py pilot-output/discovery --choose muted-matched
python docs/experiments/rawdev_pilot.py pilot.csv pilot-output --stage holdout --chosen muted-matched
python docs/experiments/rawdev_tally.py pilot-output/holdout
```

Replace the example chosen ID with the actual discovery decision. Freeze choice, recipe set, manifest and ratings hash. Holdout is not rendered during discovery; it includes only the chosen P candidate, stock and camera original (deduplicated if stock chosen), and the separate W group for problem photos. Review and tally with the same ranking protocol. Do not tune on holdout. The tally reports pairwise counts by group type, ordinary/problem, lighting and picture mode; subgroup counts are exploratory. A 10-photo holdout is small; a two-sided exact sign test at 5% needs at least 9 wins of 10 non-tied comparisons. Report ties and session dependence; do not claim equivalence or significance from the pilot alone.

Separate editing test: prepare a manifest with exactly five problem photographs with hot highlights or deep shadows, preferably not used to tune the candidate. Render 16-bit TIFFs for top two base recipes and one conservative candidate (histogram matching off, neutral curves, -0.35 EV starting exposure; verify these settings in RawTherapee). Example:

```bash
python docs/experiments/rawdev_pilot.py editing.csv editing-output --stage editing --chosen muted-matched --runner-up portrait-matched
```

Apply the same predefined PhotoCraft exposure/shadow/highlight adjustment to each candidate within each photograph, inspect color, detail, clipping, noise and editing latitude. Record both initial appearance and post-edit preference. This TIFF experiment is manual; no claim that a JPEG ranking establishes editability. Verify actual 16-bit sample depth, ICC handling and effective parameters before comparison. The editing script generates TIFFs, not automated PhotoCraft edits or TIFF scoring.

## 4. Separate decision gates

| Workflow | Evidence required | Decision |
|---|---|---|
| P / Develop RAW | Chosen recipe beats stock on held-out photos, with no material regressions, and performs well in TIFF editing test | Offer improved editing-ready default after validation; does not need to beat camera JPEG |
| W | ISO W beats legacy W on WB problem photos without damaging color or highlights | Adopt ISO-band W or retain legacy if no improvement |
| Batch, all photos | Upload-ready RAW clearly beats free camera JPEG on ordinary as well as problem photos, with acceptable failures and enough independent evidence | Consider minimal batch |
| Batch, flagged photos | RAW clearly improves identified problem photos, not ordinary ones | Restrict batch to flagged photos; validate flagging criteria |
| Camera JPEG wins or ties | No reliable upload-ready advantage | No general batch; retain P and W for problem photos and editing |
| Editing Ready vs Upload Ready | Conservative TIFF demonstrably edits better than winning finished look | Separate overlays only if justified |
| Different recipes across lighting/picture mode | Repeatable held-out advantage over best fixed recipe | Simple mapping/win tally first; otherwise fixed recipe |
| Systematic residual after best DCP | Measured, reproducible improvement | Fit small PP3 RGB curve/HaldCLUT residual, keeping RawTherapee the pixel pipeline |
| Context-dependent failures persist | Specific evidence that a feature predicts a useful decision | Add only that feature, validate against fixed baseline |

Decide on practical margins and acceptable failure rates before inspecting holdout results. Report wins/ties/losses and unacceptable counts, not merely top picks. Repeated comparison agreement estimates rating consistency, not a formal equivalence interval. No large preference model from 30 photographs. P, W and batch are independent decisions: P renders RAW regardless, whereas batch must justify extra processing relative to an already available JPEG. If evidence is inconclusive, retain defaults and gather more independent photos.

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

Immediate success: one tested shared render function, optional camera profile overlays, consistent opt-in ISO-band W, safer W highlight second pass and protected working TIFFs. Experimental success: enough independent evidence to decide P, W and batch separately, including whether a distinct editing-ready overlay improves actual TIFF editing. Rewrite the next phase from measured results rather than implement the former speculative architecture.
