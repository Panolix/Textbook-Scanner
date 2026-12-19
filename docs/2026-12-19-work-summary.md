# Work Summary — 2026-12-19

This document captures everything done today on the Textbook Scanner dewarp / preprocessing improvements, the evidence gathered, what was shipped, what was rejected, and the open questions/ideas for later.

---

## 1. Repository state at end of day

- Branch: `main`, pushed to `origin/main` at **`f07e680`** (`Preserve intentionally rotated sticky-note layouts without flattening`).
- Working tree: **clean** (the small flat-gate experiment described in §5 was reverted; it is documented there as a proposal, not committed).
- Commits pushed today / in this session (newest first):

| Commit | Message | Scope |
|---|---|---|
| `f07e680` | Preserve intentionally rotated sticky-note layouts without flattening | Detect designed multi-orientation text blocks (sticky-note pages); leave them untouched in smart + neural dewarp; regression test |
| `10183ee` | Support sparse pages with LOO validation and normalized curvature guard | Sparse pages (6–11 baselines), leave-one-out validation, span-normalized curvature guard, benchmark updates |
| `cfee0a3` | Cap RapidOCR guard image resolution and reuse one guard engine config | Guard OCR cap at 2400 px long side and a single reused engine config; faster/full-res guard validation without changing output resolution |
| `9a2e698` | Protect highlights during lighting leveling with a soft luminance shoulder | C1 soft shoulder above L=232 toward ceiling 248 preserving channel ratios; removes clipping/hot tiles on bright pages |
| `914898b` | Improve smart dewarp: inclusive multi-column flattening, boundary shadow handling, and evaluation tooling | Inclusive strict+narrow-column detector, localized 13-knot full-baseline flattening mesh, boundary penalty/adaptive taper, all-line/all-column guards, live-eval metrics/checks, synthetic benchmark |

Files touched across these commits:
- `src/textbook_scanner/pipeline/smart_dewarp.py`
- `src/textbook_scanner/pipeline/preprocess.py`
- `tests/test_curved_geometry_and_dewarp.py`
- `tests/test_calibration.py` / `tests/test_smart_dewarp.py` (earlier commits)
- `scripts/dewarp_synthetic_benchmark.py`
- `scripts/pipeline_live_eval.py` (earlier commit)

Bundled artifact from earlier in the day: `comparison/improvements-preview-2026-12-19-v2/index.html` and comparison sheets (ignored preview directory; temporary HTTP server on `127.0.0.1:8766` has stopped).

---

## 2. What was actually shipped today

### 2.1 Sparse-page support + normalized curvature guard (`10183ee`)

- Sparse pages now recognized down to `SPARSE_MIN_LINES = 6` baselines with vertical spread ≥ 0.20.
- Sparse mesh uses quadratic vertical mode (`n_y = 3`) with stronger ridge/smoothness scales (`2.0` / `1.5`) and a leave-one-line-out check `_sparse_mesh_generalizes`:
  - median ratio ≤ 0.90, improved fraction ≥ 0.70, worst ratio ≤ 1.75.
  - Sparse failures return `skipped/insufficient_text_baselines` (no new review flags).
- Geometry guard now judges curvature using chord angle in degrees (`curv_deg_p90`) normalized by line span, instead of raw pixel bow; allows strong overall flattening with bounded residual angular bow.
- Synthetic benchmark update: sparse eligibility and conservative skip reporting; still 0 failures.
- Validation evidence:
  - Synthetic sparse: 9/10 accepted (letter_en 5/5; large_print 4/5; `large_print/s_wave` conservatively skipped by LOO); flat sparse refs flat/skip.
  - Real p208 accepted in full pipeline with OCR guard (`dev 0.188→0.061`, OCR confidence 99.456→99.214, token retention 1.0).
  - Real p2 still rejected by OCR/curvature guard (skipped); other real sparse pages skipped/LOO-rejected.
  - Full 262-test suite passed (3 skipped) after this + sticky fix; ruff clean.

### 2.2 Intentionally rotated sticky-note layouts (`f07e680`) — main fix of the day

**Problem discovered from user feedback + visual review:**
- On the “arbeiten mit Methode” / “Gewusst wie …” pages (PDF pages **236, 237, 239, 240, 241, 242, 243**; p238 is also a sticky-layout page that was already in review), the flattened output looked visibly worse than the pre-dewarp image: text inside colored “sticky note” boxes was warped in multiple directions and the box borders became wavy.
- Root cause was **not** page curl / mesh noise on those pages. The notes are printed graphics placed **diagonally rotated by design**, with the text inside intentionally aligned to the tilted note:
  - p241 BEFORE: left column median line angle **−3.28°**, right column **+2.55°**; page header (“… arbeiten mit Methode”) and footer page number are horizontal.
  - p240 BEFORE: left column median **−2.68°** (modes near −6° and −2.5°), right column **+3.34°**; header/footer horizontal.
  - p243 BEFORE: left **−3.09°**, right **+5.95°** (modes around +3° and +6°).
  - p236 BEFORE: clusters around **−6°**, **−3°**, and **+3°**.
  - p242 BEFORE: clusters around **−6.1°**, **−2.9°**, and **+3.2°**.
  - p237 BEFORE: left **−3.19°**, right **+3.01°** (plus +5.5° mode).
  - p239 BEFORE: left **−3.36°**, right **+3.66°** (plus +5° mode).
- The full-baseline flattening objective tried to force every detected baseline to 0°. That rotates each sticky note's text independently toward horizontal, while the straight note borders are bent by the smooth shear field — exactly what the user saw. **The BEFORE image is the correct layout on these pages.**

**Evidence that borders were straight before and warped by flattening:**
- p241 top box border (native px, 1600-scale analysis then ×2.19 native; central crop):
  - BEFORE: cubic residual RMS **0.30 px**, max **0.72 px** (essentially perfectly smooth).
  - CURRENT flattening: RMS **1.17 px**, max **2.77 px**; residual around a straight line rose from 0.54 → 2.89 px RMS (max 1.79 → 6.62 px).
- p239 top border: cubic RMS **0.30 → 0.42 px**, max **0.65 → 1.13 px**; straight-line RMS 0.57 → 1.82 px.
- p237: 0.30 → ~0.32 px in the central crop (smaller there, but same multi-orientation issue).
- Full-page before/current guides and 1:1 crops visibly show the designed angled notes vs the distorted “flattened” notes.

**Fix implemented:**
- Added `_intentionally_rotated_layout(report)` in `smart_dewarp.py`:
  - Sort all detected baseline angles.
  - Find the optimal 1-D 2-means split (contiguous sorted groups) and require both clusters to have **≥ 4 lines**, negative-cluster median **≤ −2.0°**, positive-cluster median **≥ +2.0°**.
  - This is deliberately conservative: a single smooth page curl produces a continuous angle distribution, not substantial opposing orientation clusters. On the 55-page synthetic curled benchmark, **no curled page triggers** it. On the 221 real pre-dewarp samples, it triggers **only** the 7 sticky-note pages above (plus p238 when checked on its existing untouched image).
- `_geometry_gate` now returns `flat` / `intentional_rotated_layout` for such pages, so smart dewarp leaves the original image untouched and does not add a review flag.
- `neural_dewarp_page` also checks the same helper before invoking the model/grid and returns `flat` / `intentional_rotated_layout`; the neural fallback cannot re-warp designed note layouts.
- Added regression test `test_smart_dewarp_preserves_intentionally_rotated_sticky_notes` using a synthetic flat page with two colored notes rotated +4.5° / −4.5°; verifies both smart and neural paths return untouched `flat/intentional_rotated_layout`.

**Verification:**
- Targeted test passes in 0.1 s.
- 221 real pre-dewarp samples (production smart path with stub OCR):
  - Before this fix: 220 accepted + 1 normal flat (`p47`).
  - After this fix: **213 accepted**, **7 `flat/intentional_rotated_layout`** (p236, 237, 239, 240, 241, 242, 243), **1 normal flat** (`p47`); no page with a changed image is non-accepted; all 213 accepted pages remain exactly as before.
  - p238 (missing from the 221 sample paths because it was already review/untouched) was separately checked on its existing output image and also satisfies `_intentionally_rotated_layout=True`.
- Synthetic benchmark (`repo_synth_bench3`, after `f07e680`):
  - flat references: 12 `flat`, 1 `review` (still untouched, not warped);
  - curled pages: **56/57 eligible accepted**, **0 failures**;
  - sparse: 9/10 accepted, conservative skip `large_print/s_wave`;
  - `dev_mean` median **0.354 → 0.054** (83% reduction median, min 49%);
  - `d_dev_mean` median −0.2711 max −0.0365; `d_tilt90` median −1.37 max −0.11; `d_curv90` median −2.54 max +0.44;
  - after vs flat-reference detections excess median +0.0287 max +0.1309.
- Full unit suite after `f07e680`: **262 tests OK (3 skipped)**; ruff clean.

### 2.3 Earlier shipped work (context from today)

- **Highlight soft shoulder (`9a2e698`)**:
  - `level_page_lighting` now uses a C1 luminance knee at **232** and ceiling at **248**, preserving channel ratios.
  - 15-page A/B: clipping ≥250 → ~0, hot tiles → 0, glare reduced, paper L down ~1–4, OCR/contrast preserved.
  - Full 260-page pipeline has **not** been rerun after this tone change; 15-page soft-leveling A/B and existing fixture tests passed.
- **RapidOCR guard cap (`cfee0a3`)**:
  - `RAPID_GUARD_MAX_SIDE = 2400`, single reused guard engine config (`_RAPID_GUARD_LOCK`); guard image only, output resolution unchanged.
  - Real captures: 1.3–3.4× faster OCR, token retention ~0.906–1.0, confidence stable.
  - Full 260 A/B predates this too; 17 smart unit tests + ruff were clean at commit time.
- **Earlier full 260-page A/B (historical, pre-soft-shoulder / pre-guard-cap):**
  - 260/260 preprocessing OK; new accepted 217, review 21, skipped 17, flat 5 (old: 135 accepted / 37 review / 26 skipped / 62 flat).
  - Output geometry medians: dev **0.162 → 0.062°**, worst-column dev **0.350 → 0.130°**, chord tilt **0.911 → 0.214°**; no pages worse >0.05° in dev/tilt; one per-column outlier **p119**.
  - OCR median confidence 99.513 → 99.515, token retention median 1.0, p10 0.9833, min 0.9404; 0 pages below 0.92 retention or confidence drop >1.5.
  - Brightness old-vs-new final outputs unchanged (paper L delta 0, max 1); source rectified median L 216 with no clipping; processed median L 238.
  - Sticky-note fix lands after this run, so a fresh full 260 A/B is still needed eventually.

---

## 3. Experiments that did NOT ship, and why

### 3.1 Global mesh smoothing (`_MESH_SMOOTH` 0.01–0.08) — rejected
- Adding a stronger second-difference smoothness penalty did remove waviness on the sticky-note box borders:
  - p241 border cubic RMS 1.17 → 0.27–0.33 px for smooth values 0.03–0.08; p239 0.42 → 0.23–0.26; p237 0.32 → 0.28–0.30.
- But a 221-page geometry sweep (production smart path with stub OCR) showed severe loss of flattening/acceptance:
  - baseline accepted 220/221;
  - smooth 0.01 → 213 accepted, dev_after median 0.0565 → 0.0831;
  - 0.02 → 209, dev_after median 0.0909;
  - 0.03 → 202, dev_after median 0.0950;
  - 0.05 → 193, dev_after median 0.1035;
  - 0.08 → 186, dev_after median 0.1086;
  - fewer knots (k11 s0.03) → 174 accepted.
  - Example losses at s0.05: p5, p6, p7, p12, p15, p31, p33, p42, p51, p55, p63, p85, p97, p129, p133, p163, p165, p175, p193, p207, p227, p228, p250, p252, p254, p256, p257.
- Root reason: penalizing the 2nd difference also shrinks legitimate low-order page curvature/tilt, so it both under-corrects and rejects mild-curl pages. The smoothness experiment was abandoned once the real root cause (designed rotated notes) was identified. (A higher-order D3/D4 difference penalty preserving quadratic/cubic curl is still an idea worth considering if generic mesh overfitting shows up on normal pages later; it was not needed for this issue.)

### 3.2 “Wavy box” false positives on normal pages — no action needed
- The initial colored-box audit flagged 12 additional normal pages (p168, p60, p41, p148, p14, p196, p166, p124, etc.) with large box-edge C_p90 jumps (0.3 → 5–7 px).
- Visual full-page sheets of BEFORE vs CURRENT for those pages looked fine (user confirmed: “those pages you just showed in the chat window look pretty good with the current stuff”).
- The “boxes” were actually colored regions inside photographs/illustrations; mask fragmentation + component changes produced bogus metrics. No text distortion or real waviness was found. Only the 7 sticky-note pages were true regressions.

### 3.3 p100 check (user asked whether some before lines look better)
- Page 98 / PDF p100: BEFORE detected baseline geometry: `dev_mean=0.379°`, `tilt_p90=2.02°`, worst column `0.618°`; left column angles increased from +0.50° near top to +2.17° at bottom (visible downward slope vs horizontal guides); right column varied about −0.1° to −0.8°.
- CURRENT: `dev_mean=0.125°`, `tilt_p90=0.536°`, worst column `0.333°`; both columns near 0°; residual curvature reduced (left col 1.99→1.47 px analysis, right 6.64→4.61).
- 1:1 guide overlays (`p100_guides_lower/upperleft/rightcol_low/leftcol_low.jpg` in temp) show CURRENT lines more parallel to horizontal guides; the italic top-left caption (not detected by the baseline fitter, so not targeted by the mesh) is essentially unchanged.
- Sharpness metrics (Laplacian variance / Tenengrad) were equal or slightly better in CURRENT (left body 516.8→524.7, right body 1415.3→1422.3, caption 111.8→112.1).
- Conclusion: on p100 the current output is objectively straighter and equally sharp; if a specific line still looks better to the eye in BEFORE, it is likely the residual consistency/tilt of the original or the map/caption areas not modeled by the line detector — worth revisiting only with a specific crop/line.

---

## 4. Remaining issues and my thoughts

### 4.1 Sticky-note detection is good for these layouts but not universal
- Current rule catches **opposing designed orientations** (clusters on both sides of horizontal, medians ≤−2° / ≥+2°, ≥4 lines each). That cleanly identifies all 8 known sticky pages (236–243) and triggers zero synthetic curled pages and zero other real pages.
- Limitation: a designed layout where all rotated blocks tilt the **same** direction (e.g., every note at +3° while the page is level) would not trigger; it would still be flattened toward horizontal and could distort note graphics. A single rotated box/callout with no unboxed opposing text could also be missed.
- Better long-term approach:
  1. Detect straight graphic/box edges aligned with text orientation inside a block (e.g., straight-edge + color/region grouping) and treat block orientation as content.
  2. Add a graphic-integrity guard to candidate acceptance: reject candidates that significantly worsen straightness of long near-horizontal graphic edges (box borders/tables) or alter text-vs-border alignment, while still allowing legitimate page-curl flattening that straightens them.
  3. Because current detector is conservative, false negatives only risk a missed skip on exotic designs; false positives on real curved pages are the bigger risk (none seen on 221 real + 55 synthetic pages with current thresholds). Keep thresholds conservative.

### 4.2 Flat-page recognition for glass / low-resolution captures (proposal, currently reverted)
- While checking the “buy a glass plate” question, found one synthetic flat reference (`two_col_en_lowres`) that is classified `review / no_candidate_passed_checks` rather than `flat`: it is not warped (candidate guard rejects everything), but it still gets a review flag. Geometry: `n=33`, `dev_mean=0.0703°`, `dev_p90=0.1876°`, `tilt_p90=0.461°`, `curl=0.879` — only fails the flat gate's `dev_p90 < 0.17` threshold due to low-resolution detection noise.
- Proposed tweak (tested but **not committed**, then reverted to keep `main` clean):
  - In both flat-gate branches in `_geometry_gate`, relax `before["dev_p90"] < 0.17` to `< 0.22` (plus brief comment about low-resolution/noisy flat captures).
  - Synthetic benchmark with tweak: **flat references 13/13 `flat`**, curled pages still 56/57 accepted, **0 failures**.
  - Real 221-page verification with tweak (background job finished after stop): 212 accepted, 2 normal `flat` (`p33`, `p47`), 7 sticky `flat`; **no non-accepted changed image**. `p33` flipped from borderline accepted (`dev_before=0.0686°`, `dev_after=0.0455°`, negligible sub-visual warp) to untouched `flat`.
  - This looks like a safe, worthwhile tweak for glass-flattened / low-res captures; need targeted test + full suite if adopted.

### 4.3 Final-raster geometry verification / p119
- Guards and mesh fitting run on the analysis sample (`analysis_image`, long edge 1600). The final output then goes through clarity restoration/resampling, where new narrow columns can appear.
- On p119, a caption column (n=4, center ~0.574) is only detected after final clarity resampling; final live-eval worst-column dev rises (0.222→1.089) while the main column improves (0.198→0.123) and visuals look fine. The acceptance guard had already rejected strengths 1.0/0.75 (`column_deviation_worse`) and accepted 0.5.
- Still open: verify geometry of the **exact final raster** (or run a light post-clarity check) and/or make fixed-column comparisons robust to columns newly appearing at final resolution, without hiding real regressions.
- Also still open: live-eval checks can flag `p119` because the before/after column matching changes; a better final-output guard is preferable to relaxing the check.

### 4.4 Heavy lifted / out-of-focus / motion-blurred pages — deliberately out of scope
- Per user direction, pages like p258/p259/p234 (heavy lifting at the end of the book) and out-of-focus/motion-blurred captures are treated as user-error captures that would be recaptured. They stay safely untouched (review or skipped) rather than being optimized for.
- Earlier curvature-guard normalization (`curv_deg_p90`, shipped in `10183ee`) remains a genuine span-normalized metric improvement (helps narrow lines / large tilt), but no further work on those specific pages is planned.

### 4.5 Full-book validation is stale relative to latest commits
- Last full 260-page A/B was before soft-shoulder leveling and guard-resolution cap, and before sparse/sticky fixes.
- Needed eventually:
  - fresh full 260-page A/B with low concurrency (~2–3 workers; 6 concurrent RapidOCR/DirectML engines caused false failures earlier),
  - live-eval analysis on the new outputs (geometry, OCR retention, brightness/glare),
  - fixture/spread regression test (`TEXTBOOK_SCANNER_REGRESSION=1` + `tests.test_spread_regression`),
  - update comparison preview gallery.
- Expected changes vs old full A/B: 7 sticky pages (236, 237, 239, 240, 241, 242, 243) plus p238 no longer `smart_dewarped` (flat `intentional_rotated_layout`), so accepted count drops from 217 (subject to any other guard changes).

### 4.6 Brightness / glare audit not globally rerun
- Soft highlight shoulder fixed clipping/hot tiles/glare on the 15-page test, and final outputs looked good there, but the full 260-page brightness/glare audit has not been rerun after that tone change (and after sticky pages remain untouched — note before-dewarp tone differs from processed tone).
- Also 12/13 flat synthetic refs classification fix above is relevant to glass capture: flat pages won't be warped, and lighting leveling still applies normally.

### 4.7 Reusable tooling still in scratch
- Working scratch dir: `C:\Users\panag\AppData\Local\Temp\opencode\livetest\improve\`
  - A/B/eval: `full_ab_v2.py`, `analyze_full_ab.py`, `eval_grid.py`, `variant_mesh.py`, `analyze_variants.py`, `verify_sticky_real.py`
  - Visual: `make_final_preview.py`, `make_chat_compare.py`, `render_variant.py`, `make_variant_sheets.py`, `inspect_pages_sheet.py`, `wavy_crop.py`, `notes_diag.py`
  - Brightness: `glare_audit.py`, `test_highlight_rolloff.py`, `soft_leveling_ab.py`
  - Diagnostics: `waviness_detail.py`, `box_waviness.py`, `scan_columns.py`, `orientation_scan.py`, `p100_diag.py`, `p100_guides.py`, `p100_skew.py`, `p100_caption_skew.py`, `p100_sharp.py`
- These should be promoted into repo `scripts/` with generic arguments/tests (some are already in `scripts/dewarp_synthetic_benchmark.py` and `scripts/pipeline_live_eval.py`).
- Preview artifacts: `comparison/improvements-preview-2026-12-19-v2/` (ignored) and temp sheets under `...\improve\variant_preview\sheets\`.

### 4.8 Glass plate question — thoughts for the user
- **Yes, a glass/acrylic flattening plate would likely help a lot for this worst-case loose book.** It removes most page curl/lift and focus variation at capture time, which is better than correcting it after the fact, and makes the app's job easier and more reliable.
- The app already has a flat-page gate: clean straight/level pages should be classified `flat / no_meaningful_curl` and left un-warped (no `smart_dewarped` flag, no resampling beyond the normal pipeline, no review flag). Synthetic flat references are 12/13 `flat` today, with the 13th (low-res) still untouched but marked review `no_candidate_passed_checks`; the proposed `dev_p90 < 0.22` tweak makes it 13/13 `flat` and flips borderline p33 to flat safely (see §4.2).
- **Designed sticky-note pages still need the new detection even with glass:** glass doesn't change the fact that the notes are *printed* rotated by design; the new `intentional_rotated_layout` gate ensures even a perfectly flat capture of those pages stays untouched instead of having its notes flattened.
- Practical caveats for glass:
  - Reflections/glare from overhead lights can wash out text; use diffuse/angled lighting, anti-reflective coated glass/acrylic, and keep it clean. The app's glare reduction / highlight protection helps but cannot recover blown-out specular regions.
  - Glass adds a small handling/prep step and weight; for a normal book it may not be necessary, but for this one it is a sensible upgrade.
  - With glass, keep the same top-down capture and avoid motion blur/defocus; out-of-focus captures remain user error and are not optimized.

---

## 5. Suggested next steps (when work resumes)

1. Decide whether to adopt the flat-gate `dev_p90 < 0.22` tweak (§4.2): add/adjust tests, rerun synthetic benchmark + full suite, commit.
2. Implement final-raster geometry verification / p119 handling (§4.3).
3. Run fresh full 260-page low-concurrency A/B + live-eval + brightness/OCR audit on final code; update preview comparison.
4. Promote reusable A/B, visual, brightness, and waviness diagnostic scripts into repo tooling with tests.
5. Optional: improve designed-rotated-layout detection beyond opposing clusters (same-direction rotated blocks / single rotated graphics) or add straight-edge graphic-integrity guard; likely lower priority unless another real page exposes it.
6. Keep heavy lifted / out-of-focus pages untouched (user error; not optimization targets).

---

## Update - SyntheticDoc promotion, edge guard and release v1.1.0

After the audit above, the follow-up session promoted the SyntheticDoc high-res 121x177 ONNX
engine to the primary dewarp path (with legacy smart/UVDoc as fallback only), added the
clipped-text edge guard that avoids paper-border retries on photos/illustrations/tables/empty
borders while restoring clipped text columns (verified on p70 and 260-page scan), pinned and
bundled the SyntheticDoc model asset in release packaging, and prepared release `v1.1.0`.
See `docs/2026-12-19-followup-audit-report.md` sections 12.2-12.5 and
`docs/RELEASE_1.1.0.md` for final implementation, test results and release details.
