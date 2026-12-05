# Adaptive RAW development and calibration

**Status:** Proposed technical specification, revision 1  
**Date:** 2026-12-04  
**Scope:** FastStack RAW development, camera calibration, preference learning and batch optimization

## 1. Motivation and objectives

FastStack already develops RAW files with RawTherapee, hands 16-bit working TIFFs to PhotoCraft, and can re-render JPEGs with automatic RAW white balance. The goal is to improve these workflows together rather than create unrelated processing paths.

The initial test camera is the OM System OM-1. At ISO 200, RawTherapee's Auto-Matched Curve ISO Low profile provides a reasonable tonal baseline, but camera JPEG colors and detail can still be preferable. Preliminary visual tests of one flash macro photograph favored the original camera JPEG, with Adobe Camera Muted and Camera Portrait DCPs combined with histogram matching close behind. This is a starting observation, not a general ranking of profiles. The photographer uses multiple in-camera picture modes, including i-Enhance, and shoots with flash, natural light, external LED and mixed illumination.

The product should learn to develop RAWs in a way that is useful across cameras, subjects, lighting conditions and intended output. It must preserve scientific photographic detail and allow a camera JPEG to win when the RAW-derived candidate is not an improvement.

### Goals

- Improve the initial TIFF supplied to PhotoCraft by P and Develop RAW.
- Improve W, the experimental RAW white balance re-rendering command.
- Make unattended folder-scale RAW optimization practical, with fast review afterward.
- Learn camera rendering automatically from unedited RAW/JPEG pairs, without requiring manual ratings.
- Learn photographer preferences from fresh comparisons and optionally from subsequent review decisions.
- Support different development objectives, including editing-ready and upload-ready outputs.
- Use complete EXIF and MakerNotes, image analysis and optional lighting labels.
- Keep algorithms deterministic where possible, reproducible, testable and camera-independent.
- Provide a shared backend accessible from CLI and GUI. Retain existing photo management and save/undo behavior.
- Preserve original RAWs, original JPEGs, existing edits, and metadata. Never invent morphological detail.

### Non-goals for the initial release

No generative restoration, invented detail, semantic relighting, automatic uploading, cloud processing, large neural network training, automatic rewriting of originals or mandatory color target purchase. No requirement to reproduce the manufacturer's proprietary image processing exactly. No assumption that old edited photographs are optimal training targets.

## 2. Current implementation and integration points

The existing source provides several building blocks:

| Component | Current role | Proposed evolution |
|---|---|---|
| `faststack/io/rawtherapee_profile.py` | ISO-based bundled PP3 discovery and selection | Shared profile resolver and layered recipes |
| `faststack/app.py` | Develop RAW worker; 16-bit working TIFF lifecycle | Delegate rendering to a shared service; retain controller orchestration |
| `faststack/controller/image_editor_handoff.py` | PhotoCraft ORF/CR3 handoff via working TIFF | Select an editing-ready recipe; verify TIFF provenance and preserve manual edits |
| `faststack/controller/raw_white_balance.py` | Default RAW profile plus WB overlay; optional second highlight-compressed render; crop/rotation matching and safe JPEG replacement | Shared engine with confidence-based WB selection and improved highlight evaluation; retain transactional save/undo |
| `faststack/imaging/local_adjust.py` and `mask_engine.py` | Local adjustment maps, additive brush coats, linear exposure and sRGB brightness | Reuse existing edits; transform coordinates when moving between RAW and JPEG geometries |
| `faststack.json` | Existing editing and image state | Preserve compatibility; associate optional render provenance without putting a large training dataset in each folder |

The November 28 ISO-profile feature selects Low below 800, Medium from 800, High from 3200. Unknown ISO falls back to Low. The thresholds are configurable. P/Develop RAW use the ISO selection; W currently uses RawTherapee's configured default with an AWB PP3 overlay. Explicit user profile arguments currently suppress automatic ISO selection. Keep those compatibility semantics while introducing a separate overlay mechanism.

Existing tests for profile selection, PhotoCraft handoff, RAW WB, RAW development completion, save transactions and edit-state migration are regression requirements. Re-inspect the current source when implementing; module and API names below are proposals, not existing interfaces.

## 3. User-facing development objectives

Output format and rendering objective are separate settings. A user may request an upload-ready TIFF or an editing-ready JPEG, even though the usual combinations are shown below.

| Objective | Default output | Intent |
|---|---|---|
| Editing Ready | 16-bit TIFF | Attractive starting point; preserve headroom, shadow texture and color; avoid baked-in aggressive contrast, output sharpening and clipping |
| Upload Ready | Full-resolution JPEG | Finished, visually pleasing photograph requiring little or no further editing |
| Camera Match | JPEG or TIFF | Approximate the specific in-camera JPEG picture mode, WB and tone rendering |
| Scientific Color | TIFF or JPEG | Prioritize accuracy under known calibration/illumination; clearly indicate when no valid calibration exists |
| Custom | User choice | Explicit recipe or profile and constraints |

P and Develop RAW default to Editing Ready. W defaults to conservative RAW WB correction, preserving the previous composition, edit policy and JPEG format. Batch defaults to Upload Ready; the user may select any objective. A preference model trained for Upload Ready must not silently override Editing Ready.

Editing-ready quality cannot be judged by visual punch alone. A slightly conservative render may be preferable if it permits later exposure adjustments without clipping. A 16-bit TIFF is already rendered, not a substitute for the RAW; track headroom and keep the original.

## 4. Proposed architecture

```mermaid
flowchart TD
    P["P / Develop RAW"] --> API["Shared RAW development service"]
    W["W / RAW WB"] --> API
    B["Batch jobs / CLI"] --> API
    C["Calibration / validation"] --> API
    API --> I["Input identity, metadata, preview analysis"]
    I --> R["Recipe resolver"]
    R --> S["Candidate generation and scoring"]
    S --> T["RawTherapee renderer"]
    T --> Q["Quality checks and geometry"]
    Q --> E["Optional existing-edit transfer"]
    E --> O["TIFF / JPEG / provenance"]
    O --> F["Review and feedback"]
    F --> L["Calibration and preference models"]
    L --> R
```

### Module boundaries (proposed)

- `faststack/rawdev/types.py`: immutable request, recipe, feature, render and quality records.
- `faststack/rawdev/profiles.py`: discover installed profiles, validate DCP/ICC files, resolve ISO defaults and PP3 layers.
- `faststack/rawdev/metadata.py`: ExifTool integration, metadata caching and normalized feature extraction.
- `faststack/rawdev/analysis.py`: previews, color-space normalization, luminance/color/noise features and region statistics.
- `faststack/rawdev/renderer.py`: RawTherapee command builder, subprocess lifecycle, output verification, resource constraints.
- `faststack/rawdev/geometry.py`: orientation, crop, image registration and coordinate transforms.
- `faststack/rawdev/policy.py`: objective-specific candidate generation, quality scoring, confidence and fallback decisions.
- `faststack/rawdev/calibration/`: dataset preparation, comparison sessions, camera matching, model fitting and validation.
- `faststack/rawdev/jobs.py`: durable queue, job checkpoints, review and promotion.
- GUI adapters in controllers and QML; CLI adapters call the same service, with no Qt dependency in core algorithms.

Avoid a giant replacement of existing controllers. Move shared rendering logic first, add an experimental opt-in policy, then integrate new features incrementally.

### Service contract

A request includes RAW identity, optional paired JPEG, objective, output format/path, camera/profile policy, WB policy, edit transfer policy, render size/quality, cancellation token and resource budget. The resolved recipe includes actual base profile, ordered overlays, explicit overrides, output color space, geometry and algorithm versions. A render result includes artifact path, status, effective recipe, diagnostics, metrics, elapsed time and source fingerprints. No silent fallback: record the actual fallback and reason.

Separate planning from execution. Resolve and freeze the recipe for a job before starting it. Configuration changes while a job is running must not unexpectedly change subsequent frames.

## 5. Profile management and rendering

Retain existing ISO profile selection initially. Add camera-specific profile mapping keyed by normalized make/model, optionally camera picture mode and illumination. Do not infer that OM-1 Mark II profiles are equivalent to OM-1 profiles.

Profile layering should support:

1. Base ISO profile (or explicit user-selected base).
2. Camera input DCP/ICC selection.
3. Objective-specific partial PP3.
4. Learned scene/lighting parameter overlay.
5. Explicit user override, subject to validation.

Respect existing explicit -p/-d/-s/-S behavior in legacy argument settings; define a dedicated overlay setting for additive profiles. Test PP3 precedence and version compatibility against supported RawTherapee releases. In particular, distinguish histogram matching from a DCP tone curve and test whether enabling both changes the intended rendering. Do not treat an Adobe DCP as a complete reproduction of the in-camera mode.

Discover bundled profiles and optionally import or reference user-installed DCP/ICC files. On Windows and Linux, support spaces in paths, external drives and mounted Windows installations. Validate model identity, profile readability, supported format, hash and file availability. Store profile provenance. Do not distribute Adobe profiles with FastStack unless redistribution permission is established. Open profiles or locally created DCPs are valid alternatives.

For OM-1 experiments, compare RawTherapee standard input matrix, Adobe Standard, Camera Natural, Vivid, Muted and Portrait, holding other parameters constant. Compare histogram-matched versus native DCP tone rendering separately. Repeat across subjects and lighting; do not choose one based on a single insect photograph. The camera's i-Enhance mode is scene-dependent; multiple picture modes must be represented in the dataset.

Render TIFFs with explicit 16-bit depth and a tagged color space supported by PhotoCraft. Verify color management end-to-end; do not assume a wide-gamut TIFF will display correctly without testing. JPEG outputs should be tagged sRGB by default, with high quality and 4:4:4 sampling where supported. Preserve capture metadata and normalize orientation consistently. Avoid unnecessary JPEG decode/re-encode cycles; crop or transform a lossless intermediate before final JPEG encode where practical.

Use argument arrays, no shell interpolation, bounded child processes, temporary output paths and atomic publication. A successful exit code is not sufficient: validate image dimensions, format, bit depth and file integrity before promotion.

### Working TIFF provenance

Store the RAW fingerprint, profile hashes, effective PP3/settings, renderer version, objective, output color space and creation status alongside the working TIFF. Detect stale generated TIFFs when the RAW or recipe changes. Never automatically discard a TIFF that may have been manually edited in PhotoCraft; offer regenerate-as-new or explicit replacement. Existing TIFFs without provenance remain usable as legacy artifacts.

## 6. Metadata and photographic condition analysis

Use ExifTool as the preferred comprehensive metadata source, with a batched invocation and structured JSON. Preserve all available EXIF and MakerNotes locally, including GPS and serial-number fields where present. Retain tag group names and duplicates or use a structured representation that avoids collisions between repeated tags. Record ExifTool version and extraction errors. If ExifTool is absent, fall back to currently supported EXIF parsing and clearly report reduced metadata coverage. Metadata extraction must not alter source files.

Derive normalized features with explicit unknown values:

| Group | Examples |
|---|---|
| Camera and optics | Make, model, firmware, lens, focal length, extender, focus distance, aperture, focus bracketing |
| Exposure | ISO, shutter, compensation, metering, drive mode, capture time and sequence |
| Illumination | Flash fired, external/internal flash, compensation, bounce, WB mode, recorded channel gains, custom WB, known lighting labels |
| Camera rendering | Picture mode and effect, contrast, saturation, sharpness, gradation, tone levels, noise filter, art filters |
| Geometry | Orientation, RAW dimensions, active crop, aspect ratio, lens correction, JPEG dimensions |
| Sensor and focus | Black levels, valid bits, available color matrix, sensor temperature, AF point and selected area |

Camera-specific fields are optional. Validate interpretation before using proprietary numeric values. For example, an OM-1 color matrix in MakerNotes is an investigation lead, not automatically a valid DCP matrix. Focus distance may be approximate; autofocus point can be wrong due to tracking, recomposition or background focus.

Lighting labels: flash, daylight/ambient, external LED, ambient plus LED, flash plus ambient, other mixed/artificial and unknown. Flash-fired EXIF is a useful observed feature but does not prove flash dominated the scene. External LED may be invisible in EXIF, and its spectrum cannot always be inferred from RGB pixels. Learn probabilities or useful processing policies rather than force categorical certainty.

Allow optional manual lighting labels during comparison or folder review, applied to selected shooting groups. Missing labels are normal. Do not make annotations a prerequisite for processing.

### Image features

Compute reproducible features from a fixed, color-managed baseline preview: luminance percentiles, black-background fraction, per-channel clipping/near-clipping, hue/chroma distributions, neutral candidate count, local contrast, highlight spatial distribution, noise estimates, edges, subject/background brightness contrast, potential specular highlights and shadow transitions. Use linear values for exposure and sensor-related operations, perceptual values for color comparison, and clearly document units and color spaces. Include optional AF position as a weak prior for subject regions.

Separate RAW saturation indicators, rendered-output clipping and near-white pixels. Bright saturated colors or white textured subjects do not necessarily need correction. Black backgrounds must not dilute statistics on a small main subject. Report both whole-frame and foreground-region measures, with uncertainty about masks.

## 7. Calibration dataset and local database

Use SQLite in the application data directory for persistent calibration, feedback and job state. Keep large image files and preview artifacts outside the database with bounded caches. Use schema migrations, foreign keys, WAL where appropriate, short transactions, serialized writes and integrity checks. Maintain existing folder sidecars as the source of manual editing state.

Proposed logical schema (names and exact SQL may evolve):

| Table | Core fields |
|---|---|
| photos | id, raw_path, source_identity, camera_key, capture_time, session_id, group_id, raw_dimensions, metadata_id |
| references | id, photo_id, kind, path, fingerprint, geometry, provenance, verified_original, objective, quality_weight |
| metadata | id, photo_id, extractor_version, full_metadata_json, extracted_at |
| features | photo_id, extractor_version, baseline_recipe_id, feature_json, warnings |
| lighting_labels | photo_id/group_id, label, source, confidence, timestamp |
| profiles | id, camera_key, format, name, location, sha256, origin, compatibility |
| recipes | id, canonical_json, hash, objective, profile_ids, engine_version |
| renders | id, photo_id, recipe_id, artifact, fingerprint, metrics_json, status, timings, geometry |
| datasets | id, name, version, manifest, seed, created_at |
| dataset_members | dataset_id, photo_id, split, group_id, weight |
| comparisons | id, session_id, photo_id, objective, render_a, render_b, presentation_order, prompt_version |
| ratings | comparison_id, preference, strength, optional_reason, timestamp |
| models | id, parent_id, camera_scope, objective, algorithm, feature_version, training_manifest, artifact_hash, validation_metrics, state |
| jobs / job_items | job_id, frozen_config, source_identity, state, attempt, output, diagnostics, timestamps |
| feedback | render_id, original_reference_id, decision, reason, manual_edit_delta, timestamp |

Index photo identity, capture groups, camera model, recipe hash, job status and comparison sessions. Use unique constraints for render cache keys and feedback events. Fingerprint source files robustly (size/mtime for inexpensive invalidation, content hashes when necessary). Do not assume a renamed or modified file is the same training reference. Allow relinking moved folders.

Reference kinds: original camera JPEG, embedded camera preview, historical edited JPEG, fresh carefully edited reference, calibrated target, manufacturer-rendered TIFF, generated candidate. Only verified originals train the camera-matching model; other kinds have different evidentiary roles. Use FastStack backups and sidecar state to find originals, but do not assume every backup is unedited. Embedded previews are useful if sufficiently resolved and representative; check their color profile, cropping, resolution and provenance. Reject ambiguous pairs for automatic fitting or ask for explicit confirmation.

Previous edits are weak evidence about problems the photographer noticed, not proof of optimal output. Prefer fresh ratings for the preference model. Never silently use historical edited JPEGs as camera-matching ground truth.

Capture groups and near-duplicate images, especially focus stacks, must be kept together across train/validation/test splits to avoid leakage. Prefer holding out whole shooting sessions. Initial sample: 60–100 diverse photos for comparisons, 100–300 verified pairs for early automatic calibration, expanding to larger collections if validation improves. These are initial design estimates, not fixed requirements.

## 8. Automatic camera matching

The objective is to reproduce the camera rendering, not necessarily to reproduce physical color or preferred aesthetics.

1. Locate and verify RAW/JPEG pairs and group by camera/picture mode and photographic conditions.
2. Develop consistent baseline previews using the shared renderer.
3. Decode and color-manage both images to a common space.
4. Register geometry using EXIF crop/orientation as a starting point, then image registration. Estimate scale, translation and additional transforms where justified. Reject poor or ambiguous alignments. Avoid comparing borders, moving content, clipped pixels and high-gradient regions where alignment errors dominate.
5. Measure luminance and chroma residuals using robust, stratified samples (not millions of near-identical black pixels). Evaluate with per-image and per-region metrics.
6. Fit a simple regularized model first: monotonic tone curves, channel gains, linear-RGB color matrix, then hue/chroma corrections if needed. Evaluate a smooth 3D LUT only if it improves held-out data. Enforce bounded transformations, smoothness, reasonable neutrals, stable black/white behavior and gamut handling.
7. Test picture-mode- and lighting-conditioned corrections. A static transform may not reproduce scene-adaptive i-Enhance processing; use a shared model with conditional parameters only when justified by independent validation.
8. Store learned transforms with the exact baseline recipe and color space. Applying an output-domain LUT after a different base DCP or tone curve is not equivalent. Do not label a JPEG-matching LUT as a sensor characterization or an accurate-color DCP.

Fit on suitably exposed pixels, but separately measure highlight recovery and retained detail. Use CIEDE2000, luminance errors, hue/chroma shifts, neutral errors, clipping and multi-scale local contrast, reporting distributions and worst cases, not just one mean. Sharpness differences need full-resolution aligned patches. Optimize color and tone separately before tuning detail. Evaluate all candidate models on unseen sessions, including subjects not seen during training.

For physical color calibration, capture a known target under the actual flash/diffuser, LED and daylight setups, ideally across multiple sessions with controlled exposure. DCamProf or another validated profiling workflow can produce DCP/ICC profiles. Maintain that objective independently from aesthetic learning. Mixed illumination and spectral mismatch limit accuracy; report calibration applicability rather than promise exact colors.

## 9. Preference learning and calibration UI

Add Actions > Calibrate RAW Development. Select camera(s), objective, dataset scope, lighting/subject diversity, available profiles and whether to resume an existing session. Generate candidates ahead of time at consistent preview resolution, with full-resolution synchronized zoom on demand.

Use blind randomized comparisons of two renderings of the same photograph. Include the camera JPEG as a baseline or candidate when relevant. Offer A much/slightly better, B much/slightly better, equal, neither and skip. Keyboard-first controls, synchronized pan/zoom, reversible last rating, optional reason tags and optional lighting labels. Do not show profile names until the rating is recorded (or user explicitly reveals them). Record presentation order. Occasionally repeat a comparison with reversed order to estimate consistency.

Train separate preference policies for editing-ready and upload-ready objectives. Ask editing-ready raters to consider likely editing latitude as well as initial appearance; provide clipping/headroom diagnostics separately from the blind comparison. Scientific Color uses objective references, not popularity.

Initial candidate search stages:
- Profile and tone rendering: default matrix and imported DCPs, matched/native curves.
- Tone: exposure, contrast, highlight rolloff, shadows, black point.
- Color: camera WB, conservative alternate WB, hue-specific corrections, chroma and vibrance.
- Detail: capture sharpening, noise reduction, diffraction-aware adjustments and output sharpening.
- Joint refinement and scene-adaptive selection.

Keep search bounds configurable and validated per parameter; do not conflate FastStack slider units with RawTherapee PP3 units. Start with modest changes, no more than a handful of useful candidates per photo. Do not run a combinatorial grid of every setting.

A practical first model is regularized pairwise logistic/Bradley-Terry ranking over differences in candidate parameters, quality features and scene features. Account for ties or exclude them from directional fitting explicitly. Start with a shared model and a small number of flash/ambient and camera/picture-mode interactions. Add tree or Gaussian-process/Bayesian optimization only if it improves generalization. Active learning should select high-information comparisons and underrepresented conditions while retaining exploration and fixed independent evaluation. Do not stop learning solely because a predetermined rating count is reached.

Record historical editing signals at low weight, optionally use current accept/reject and follow-up changes as new feedback, and allow feedback to be disabled or corrected. Never auto-promote a model merely because more ratings exist. Keep immutable model versions, compare against a fixed baseline, and support activation/rollback.

## 10. Improved RAW white balance and highlight handling

W should be a fast corrective action, not a full aesthetic overhaul unless explicitly configured. Preserve camera-profile policy, current crop and orientation, and existing safe replacement/undo semantics.

Candidate WB methods: recorded camera WB, RawTherapee automatic temperature-correlation, RGB gray method where supported, calibrated flash/LED presets, and bounded partial corrections. Blend WB gains in a physically appropriate normalized gain/log domain, not by averaging Kelvin values. A photograph with mostly green foliage or a black background may provide little neutral evidence. Avoid forcing a gray-world solution.

Score candidates using reliable near-neutral regions (not clipped, black, or arbitrarily assumed neutral), illumination context, consistency of color shifts, foreground luminance and clipping risk. Select a conservative candidate if confidence is adequate; otherwise retain camera WB or present alternatives. Use reduced-resolution analysis when reliable, then verify the full-resolution result. RawTherapee's reduced-resolution processing may not match full resolution exactly; test this.

Existing W uses near-clipping thresholds at RGB >= 250 and compression steps of 0, 250, 400. Improve this by distinguishing actual output saturation from near-white pixels, comparing channel-specific and foreground clipping, estimating recoverable RAW highlight detail where supported, and testing milder continuous or bounded candidate strengths. Compare the second render to the first before accepting. Compression that reduces clipping but destroys contrast or changes colors is not automatically better. Preserve specular highlights when appropriate. If no candidate improves the result, retain the best baseline. Record why a candidate was chosen or rejected.

## 11. Existing edit transfer

The initial RAW optimization path may offer unedited variants. Later, reuse FastStack edit recipes when the photographer requests it, applying them to a lossless RAW-derived base rather than a repeatedly compressed JPEG.

- Resolve the actual recipe source and target fingerprints; distinguish crop-only, global edits and masks.
- Map original source coordinates to new RAW render coordinates through orientation, active crop, registration and existing crop/straightening transforms. Verify brush radius and mask alignment.
- Preserve brush layer order, additive coats, erase behavior, and FastStack's current linear exposure and sRGB brightness semantics.
- Avoid double application of changes, especially WB or exposure already baked into a developed baseline. Offer explicit preserve/rebase or reset-conflicting-edits behavior; retain original recipe.
- Reject automatic transfer if alignment is uncertain or the source has changed. Provide side-by-side review.
- Do not overwrite an existing manually edited TIFF. Use existing atomic-save and undo infrastructure for accepted JPEG replacements.

A direct transfer is useful but not guaranteed optimal when the base color and tone change. Separate the transferred recipe from the learned automatic development recipe and allow additional manual editing.

## 12. Unattended batch processing

Add Actions > Optimize Photos from RAW. Scope: selection, current folder, marked photos, unedited photos, or optional recursive folder selection. Default to Upload Ready, with any objective and output format selectable. Let users choose whether to preserve existing edits, generate only working TIFFs, or create JPEG variants for review. Exclude stack sources/duplicates by default when a final stacked image is the intended deliverable; make scope visible. Never apply independently learned per-frame curves or WB to a focus stack without a stack-consistent policy. Stack output optimization is a distinct later workflow.

Batch jobs use a durable local queue. Snapshot source identities, profile and model versions, effective settings and destination policy. Status: queued, running, paused, completed, skipped, failed, needs review, accepted or rejected. Interrupted running jobs are reconciled and safely requeued. Output filenames must be collision-safe, with separate variants by default. No automatic upload.

Controls: pause after current item, cancel, resume, retry failed items, worker count, CPU/memory budget, temporary disk location, minimum free space and optional processing time window. RawTherapee is internally multithreaded; measure actual throughput and prevent CPU oversubscription. Use low-priority background workers where supported; keep interactive browsing responsive. Temporary 16-bit TIFFs can exceed 100 MB per image; process and discard intermediates after verified final output unless explicitly retained. Bound cache and queue disk usage, recover temporary files safely after crashes.

Review: fast side-by-side/synchronized zoom against original camera JPEG and current edited JPEG as appropriate; filter by confidence, predicted improvement, clipping or failures. Accept/reject individually or by explicit selected group. A camera JPEG or existing edit may remain the winner. Candidates can be kept as separate variants or promoted through existing backup/undo/save safeguards. Revalidate source and target identity at promotion time. Explicit opt-in is required before unattended replacements could be considered in a future release.

## 13. Proposed CLI and settings

CLI names are illustrative and not implemented yet. GUI and CLI must use the same request schema, validation and engine.

```sh
faststack-calibrate scan /path/to/photos --recursive
faststack-calibrate compare /path/to/photos --objective editing-ready
faststack-calibrate learn-camera --dataset om1-training
faststack-calibrate train-preferences --objective upload-ready
faststack-calibrate validate --dataset om1-holdout
faststack-develop photo.ORF --objective editing-ready -o photo.tif
faststack-develop /path/to/photos --batch --objective upload-ready --output-dir /path/to/variants
faststack-develop --resume JOB_ID
```

Provide machine-readable JSON reports, human summaries, dry-run manifests, stable exit codes and cancellation. Dry run must not change source images. Commands should not require Qt initialization. Configuration should expose profile import, per-camera defaults, objective defaults for P/W/batch, overlays, learned model activation, calibration DB location, preview caching and resource limits. Keep existing rawtherapee options compatible; opt-in experimental policy must not alter legacy behavior by default.

## 14. Evaluation, tests and acceptance criteria

Use the existing OM-1 insect photograph as an initial qualitative regression fixture if available locally, not as a representative training or testing benchmark on its own. Obtain diverse RAW/JPEG pairs and held-out sessions. Keep user photo fixtures out of the repository unless explicitly added with permission; use synthetic or appropriately licensed public fixtures for automated tests.

| Area | Required verification |
|---|---|
| Renderer | Correct command ordering, spaces in paths, DCP selection, missing profiles, malformed PP3, subprocess failure/cancel, output bit depth and ICC |
| Compatibility | Existing P/W/Develop RAW, existing backups and undo, stale/edited TIFF behavior, unsupported camera/ExifTool absence |
| Metadata | ORF and other RAW formats, duplicate MakerNotes, unknown lighting, flash metadata conflicts, normalized fields and caching |
| Geometry | Rotation, cropped JPEGs, active sensor margins, scaling, lens distortion, low-confidence registration and brush-coordinate transfer |
| Quality | Neutral stability, true clipping vs near-white, saturated subject colors, white mushrooms, dark backgrounds, noisy and diffraction-limited images |
| Calibration | Reproducible split, no stack/session leakage, deterministic fitting, held-out improvement vs baseline, no regression on important subgroups |
| Preference | Randomization, ties/skips, rating resume, reversed-pair consistency, objective separation, model rollback |
| Batch | Queue restart, disk full, source modification, concurrent edit, cancel, duplicate names, failed render, no accidental overwrite or upload |
| Performance | Per-stage time, peak memory, disk use, worker scaling and interactive latency; Linux first, then Windows/macOS |

For release decisions, use an independent blind evaluation against current FastStack, camera JPEG, best fixed DCP and other relevant baselines. Report win/tie/loss rates and uncertainty by illumination, camera, picture mode and objective. Evaluate editing-ready renders after representative subsequent edits as well as their initial appearance. Check detail with full-resolution crops, and use calibrated targets for physical color accuracy. Define numerical release thresholds after collecting pilot baseline results; do not invent universal Delta E or preference targets. A new default requires evidence of improvement without material regressions, successful safety tests and explicit user approval. When confidence is low, retain existing baseline or request review.

## 15. Implementation milestones

| Phase | Deliverable and completion gate |
|---|---|
| 1 | Shared renderer and recipe/profile resolver; P/W/Develop RAW compatibility tests pass, legacy mode remains default |
| 2 | DCP import/discovery, PP3 layering, TIFF provenance and color-managed handoff; manual profile comparison on several OM-1 sessions |
| 3 | SQLite calibration store, ExifTool and preview feature pipeline; verified RAW/JPEG pairing and dataset grouping |
| 4 | CLI and GUI blind comparison wizard; resumable ratings and baseline evaluations, no automatic model activation |
| 5 | Automatic camera matching, simple regularized models and independent validation; exportable versioned transforms |
| 6 | Objective-specific preference model and confidence-based WB/highlight candidate policy; validated against baseline |
| 7 | Persistent batch queue, non-destructive output and review, resource controls and crash recovery |
| 8 | Safe edit transfer, continuous optional feedback, model versioning and rollback; improve stack consistency |
| 9 | Optional subject-aware local optimization, calibrated target workflow and broader camera support |

Each phase should be reviewable independently. Prefer small PRs with tests and changelog updates. The first implementation should be a compatibility refactor plus explicit profile overrides and provenance, not an attempt to train a complex model immediately.

## 16. Open decisions and experiments

- Which DCP and tone combination best generalizes across lighting and picture modes? Muted and Portrait are promising for one test, not established winners.
- Which working/output color spaces does PhotoCraft reliably honor, and what TIFF tone/contrast leaves useful headroom?
- Can the camera MakerNote color matrix and recorded WB gains improve the current RAW baseline, and are they already consumed by the underlying decoder?
- What is the practical preview/full-resolution quality and throughput tradeoff on typical Linux/Windows hardware?
- Is a simple camera-matching transform sufficient, or do i-Enhance and mixed illumination require more context?
- What portion of existing backups are verified original JPEGs, and which embedded previews are suitable references?
- How should group-level processing handle focus stacks and changes in illumination within a sequence?
- How many human comparisons improve validation beyond a fixed preset? Determine with learning curves, not an arbitrary quota.
- Which automatically inferred lighting features are robust enough to use without user labels?

### Optional manufacturer reference experiment

No Windows boot is required for initial experiments when Adobe DCPs are already accessible from Linux. If useful later, compare OM Workspace original settings, i-Enhance, Natural and Vivid; and Adobe Camera Raw Adobe Color, Adobe Standard, Camera Natural, Muted, Portrait and Vivid. Export full-size 16-bit TIFFs with the same tagged output color space where supported, record versions, profiles, white balance and all processing settings, and avoid resizing or undocumented auto adjustments. These are comparison references, not automatic ground truth.

### References for implementation

- [RawTherapee documentation](https://rawpedia.rawtherapee.com/)
- [RawTherapee command-line options](https://rawpedia.rawtherapee.com/Command-Line_Options)
- [RawTherapee color management](https://rawpedia.rawtherapee.com/Color_Management)
- [ExifTool Olympus MakerNotes](https://exiftool.org/TagNames/Olympus.html)
- [DCamProf documentation](https://rawtherapee.com/mirror/dcamprof/dcamprof.html)
- [OM Workspace](https://software.omsystem.com/omworkspace/en/)
- Existing FastStack code and tests listed in section 2.

## 17. Summary of design commitments

One shared renderer; explicit selectable output objectives; full local metadata; camera matching independent of preference learning and physical calibration; scene-adaptive but uncertainty-aware policies; previous edits as weak evidence; fast visual feedback; no fabricated detail; non-destructive and reproducible batch processing; and camera-independent architecture with the OM-1 as the initial development target. The immediate deliverable is a better editing-ready TIFF and a reliable common RAW development path. The longer-term deliverable is a system that improves with use and can prepare a day's photographs for review and upload.
