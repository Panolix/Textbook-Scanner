# Follow-up audit report — 2026-12-19 (final findings & handoff)

This document is the handoff for the follow-up review of the previous agent's dewarp work,
the additional fixes made in this session, the evidence gathered, external alternatives
researched, and open items for future sessions/agents. It complements
`docs/2026-12-19-work-summary.md` (the earlier agent's summary, left untracked as received).

## 1. Repository / environment map

- Repo: `C:\Users\panag\Documents\GitHub\textbook-scanner` (branch `main`, base commit `f07e680`).
- Demo project used for all real-page audits:
  `%LOCALAPPDATA%\Programs\Textbook Scanner\projects\entdecken-und-verstehen-9-10-cornelsen-4ae56f`
  (260 pages, Cornelsen German history textbook; rectified pre-dewarp source pages under
  `generations/3972b97c1d614690b14f3f59fe0bdc16/source/page_XXXX.jpg`).
- Scratch audit tooling/logs (not committed):
  `C:\Users\panag\AppData\Local\Temp\opencode\livetest\improve\`
  (see §7 for files and commands).
- Working tree changes from this session:
  - modified `src/textbook_scanner/pipeline/smart_dewarp.py`
  - modified `src/textbook_scanner/pipeline/preprocess.py`
  - new `src/textbook_scanner/pipeline/layout_guard.py`
  - modified `tests/test_curved_geometry_and_dewarp.py`
  - this report (+ pre-existing untracked `docs/2026-12-19-work-summary.md`).

## 2. What the previous agent's work got right (verified independently)

- Fresh 260-page run reproduces the broad improvement of the multi-column baseline flattening:
  median all-line deviation dropped roughly 0.16° -> 0.06°, OCR confidence/retention held, and
  the 7–8 sticky-note workbook pages (`p236–p243`, including untouched `p238`) are no longer
  warped by the smart path.
- Inclusive narrow-column detection genuinely fixes 3-column/sidebar blind spots (e.g. `p54`,
  `p106`, `p132`, `p062`, etc.).
- The synthetic benchmark generator is useful, and the 13-knot spline does flatten strong curl
  pages cleanly when the objective is correct.

## 3. Problems found in this audit

1. **Sticky/rotated-layout gate too narrow and prone to false positives**
   - `_intentionally_rotated_layout` only checked for two opposing angle clusters (medians <= −2°
     and >= +2°, >= 4 lines each). Synthetic pages with same-direction rotated notes, a single
     tilted callout, or mild opposing notes (±1.5°) were still accepted and visibly warped text and
     box borders.
   - Conversely, a strong smooth bowl curl makes left/right columns lean in opposite directions,
     so the heuristic can reject genuine curl as "intentional layout". On the earlier fresh run,
     real lifted page `p259` was silently labeled `flat/intentional_rotated_layout` (no review
     flag) even though it is genuine page curvature, not a designed layout. Fix: straightness +
     spatial-field criteria plus straight-chain corroboration (`chains >= 2` when chains are
     supplied). Targeted rerun of `p259` with final code now returns `review/no_candidate_passed_checks`
     (untouched, both smart and neural candidates rejected by guards) — correct visible handling.
2. **Straight rules/borders bent on ordinary pages (waviness)**
   - The 13-knot mesh fits only text baselines; long straight printed rules/underlines/box borders
     (not text baselines) were bent by 1–4 px on real pages (`p76`, `p77`, `p86`, `p92`, `p103`,
     `p164`, `p210`, etc.). Prototype measurement: `p76` worst straight-chain bow 2.19 px RMS /
     4.36 px max at 1600-px analysis scale; `p77` 1.43/3.63 px; `p92` 1.27/2.87 px.
   - Reproduced visually and with a new straight-chain detector; this is a real root cause for
     user reports of wavy box outlines/less straight graphics on normal pages too.
3. **Slight text-edge sharpness dip vs old outputs**
   - Consolidating warp-time sharpening into one 0.22 noise-cored clarity pass reduced ink-edge
     acutance by ~2–3% on previously dewarped pages vs the old outputs while reducing paper noise.
     Independent metric on fresh v1 outputs: old_smart `lap_ink` ratio median 0.975, `grad_edge`
     0.988, `paper_noise` 0.838; old_neural similar (0.973/0.982/0.877).
4. **Live-eval outlier pages `p119` / `p101` are metric artifacts**
   - `p119`: the "4th caption line" that worsens worst-column deviation is actually the red
     `DIE WOCHE` cover logo/title inside the illustration being picked up as a short relaxed text
     line; body/caption text visually matches/improves. `p101`: huge `skew_max`/`bow` comes from a
     graphic label in the timeline/map illustration detected as a line; page body is visually fine.
   - Not a reason to weaken guards, but a future evaluation should exclude non-text/illustration
     regions from live-eval column metrics.
5. **Earlier `p119`-style final-raster issue remains an open topic**
   - Guards still run on the 1600-px analysis sample; final-raster clarity can expose new small
     columns/lines that weren't in the pre-warp guard. Current guard's per-column checks don't
     reject brand-new columns. Worth a light post-clarity geometry check if it recurs visibly.

## 4. Changes made in this session

### 4.1 New `src/textbook_scanner/pipeline/layout_guard.py`
- `detect_straight_chains(image, edge_rms_max=0.45, min_len_frac=0.10)`:
  Canny + HoughLinesP candidates verified against actual edge pixels along the line (coverage,
  median profile straightness, contrast), deduplicated. Returns long, genuinely straight edge
  chains (rules, borders, table lines, photo frames) with pixel coordinates/RMS/length/angle.
- `chain_after_distortion(chain, displacement, strength)` and
  `graphic_integrity_violation(chains, displacement, strength, rms_limit=0.55, max_limit=1.20)`:
  maps chain points through a candidate displacement field and flags candidate warps that bend
  straight graphics (linear tilt/translation allowed).
- `rotated_boxed_text_layout(report, chains, width, height)`:
  recognises rigid tilted text blocks framed by straight parallel borders aligned with >=4
  straight text baselines whose orientation differs by >=1.2° from other substantial lines.
  Requires a parallel frame pair (two sides at different heights), which eliminates false
  positives on smooth curled pages. Catches same-direction notes, single tilted callouts, mild
  opposing notes; does not fire on any tested curl pages or normal real pages.

### 4.2 `smart_dewarp.py`
- `_line_geometry_rows` now also stores normalized `x0`/`x1` spans per row (needed by box-layout
  guard; harmless extra fields in reports).
- `_intentionally_rotated_layout(report, chains=None)` hardened:
  keeps the 2-means opposing-cluster test, then requires straight baselines (median
  `curv_deg <= 0.22`, fraction with `curv_deg <= 0.25` >= 0.55) and either extremely rigid,
  high-precision lines (median <= 0.08, fraction >= 0.60) or a spatially non-smooth angle field
  (weighted 2D quadratic fit residual RMS >= 0.14 × `tilt_p90`). When `chains` is supplied
  (production and neural paths), a page with fewer than 2 verified straight chains is not
  classified as intentional layout (genuine bowl curl has no straight rules left). This excludes
  strong bowl curls and `p259` while preserving real sticky pages (5–14 chains each) and all
  synthetic designed layouts. `_geometry_gate(before, chains=None)` threads chains through; core
  computes `graphic_chains` before the gate and records `graphic_chains` in accepted metrics.
- `baseline_mesh(..., straight_chains=None, chain_weight=_CHAIN_WEIGHT=8.0)`:
  - unconstrained IRLS fit runs exactly as before;
  - only chains that the unconstrained field would visibly bow (RMS > max(0.50, 0.20+1.5×before_rms)
    and max > 1.15 px) get a non-affine-displacement penalty (line can still translate/tilt);
  - re-solves with those selected constraints; if no chain selected, output is identical to
    baseline (so pages like `p191`/`p234` are unaffected).
  - `_sparse_mesh_generalizes` passes chains through to LOO fits.
- `_smart_dewarp_core`: detects graphic chains, then runs `_geometry_gate(before, chains)` and
  returns `flat/intentional_rotated_layout` if boxed rotated-text layout detected, passes chains
  to mesh (`baseline_mesh(..., straight_chains=graphic_chains)`, `_sparse_mesh_generalizes`),
  and rejects trial strengths whose displacement triggers `graphic_integrity_violation`
  (`rejected="graphic_edges_worsened"`, stores `graphic_violation`). Accepted metrics record
  `graphic_chains`.
- `neural_dewarp_page`: computes `layout_chains` before the gate, uses the same hardened
  opposing/boxed-layout gates, and applies the candidate/native graphic integrity guard
  (`graphic_edges_worsened` / `full_resolution_graphic_edges_worsened`) so UVDoc fallback also
  cannot bend straight boxes/rules or rotate designed note layouts. On `p203` this rejected
  UVDoc candidates that would bend a 269-px vertical straight edge 1.6–3.5 px RMS (4.9–10.6 px max)
  on a full-page illustration with text box; page stays untouched and review-flagged.

### 4.3 `preprocess.py`
- Added `CLARITY_AMOUNT = 0.36` (was 0.22) used for resampled final output and the stored
  `before_dewarp` preview. Independent simulation on fresh outputs showed extra clarity δ=0.14
  restores `lap_ink` ratio 0.976 -> 0.990, `grad_edge` 0.988 -> 0.997, full `lap_var` 0.951 -> 0.978
  while `paper_noise` stays unchanged at 0.837× old noise (soft mask skips flat areas).

### 4.4 Tests added (`tests/test_curved_geometry_and_dewarp.py`)
- `test_smart_dewarp_preserves_same_direction_and_single_tilted_boxes`
- `test_strong_bowl_curl_is_not_mistaken_for_rotated_layout`
- `test_straight_graphic_edges_are_protected_from_mesh_bow`
- Existing `test_smart_dewarp_preserves_intentionally_rotated_sticky_notes` kept passing after gate
  hardening.

## 5. Validation evidence (filled in below once final run completes)

### 5.1 Synthetic
- `scripts/dewarp_synthetic_benchmark.py` (fixed code, `repo_synth_bench_new2_out.txt`):
  flat references `{'flat': 12, 'review': 1}` (none warped); curled **56/57 eligible accepted**
  (0 skipped with <6 baselines; intended sparse skip `large_print/s_wave`);
  dev_mean median 0.354 -> 0.054 (83% median reduction, min 49%); d_dev max -0.0365;
  failures 0.
- Wide/strong curl + designs survey (`prod_synth_wide_results.json`):
  **105/105 stronger-amplitude curls accepted** (dev median 0.487 -> 0.072, 0 pages worse >0.02);
  bench 56/57 eligible accepted; flat refs 12 flat +1 review untouched;
  all 5 designed layouts (same-direction +3/−4, single tilt, mild opposing ±1.5, opposing ±4)
  returned `flat/intentional_rotated_layout`.
- In-isolation graphic constraint check (all 223 real pre-dewarp samples with stub OCR):
  selective chain constraints preserve all baseline accepted pages (214 accepted, same dev
  median/mean/max as baseline, pass2 9 -> 11); real rule-page worst bow examples with w=8:
  `p76` 2.19→0.18 px, `p77` 1.43→0.33, `p86` 1.42→0.19, `p92` 1.27→0.20, `p103` 1.23→0.08,
  `p164` 1.39→0.12, `p210` 1.00→0.14, `p191`/`p234` unchanged baseline solution.

### 5.2 Real 260-page fresh full pipeline A/B (v2 vs old installed work)
Fresh low-concurrency run (`final_audit_run.py final_audit_v2`, 3 workers, all 260 outcomes ok;
log `final_audit_v2_out.txt`, full analysis `analyze_final_audit_v2_out.txt` + `final_audit_v2/analysis.json`).
Note: the full v2 run happened just before the final `chains >= 2` corroboration tweak on the
opposing-layout gate; a targeted rerun of `p259` after that tweak is included below. That tweak
only changes `p259` (flat/intentional -> review), no accepted page or image.

- Statuses (v2 corrected for p259 targeted rerun):
  accepted **213**, review **18**, skipped **16**, flat **13** (5 `no_meaningful_curl` + 8
  `intentional_rotated_layout` for `p236–p243`). Working v2 run before p259 tweak: 9 intentional,
  17 review. Old installed baseline: 135 accepted / 37 review / 26 skipped / 62 flat.
- Transition by old kind (v2 corrected):
  - old_smart (122): 118 accepted, 2 review, 2 flat intentional (`p240`, `p241`)
  - old_neural (13): 12 accepted, 1 review (`p234`)
  - old_review (37): 21 accepted, 11 review, 5 flat intentional (`p236,237,239,242,243`)
  - old_flat (62): 56 accepted, 5 flat no curl, 1 flat intentional (`p238`)
  - old_skipped (26): 6 accepted, 16 skipped, 4 review
  - `p203` moved accepted(neural in v1) -> review: our neural graphic guard rejected UVDoc
    candidates (0.75/0.5/0.35) because a 269-px vertical straight edge was bent 3.5/2.3/1.6 px RMS
    (10.6/7.0/4.9 px max); page is a full-page illustration with overlaid text box. Untouched and
    flagged for review; OCR conf 99.06 -> 99.18, retention 1.0. `p79` became accepted (review ->
    accepted, dev 0.085 -> 0.061°, OCR retention 0.988).
  - `p259` targeted rerun with final code: `review/no_candidate_passed_checks` (both smart and
    neural rejected by guards; untouched, review flag) instead of mislabeled `flat/intentional`;
    ideal outcome for this heavy lifted user-error page.
- Geometry final rasters old -> v2 (all 260):
  - all-line `dev_mean`: median 0.162 -> 0.061°, delta med -0.088°, new worse >0.05: 2 (`p101`
    graphic-label detection artifact, `p108` skipped/untouched tone/detection only).
  - `dev_p90`: 0.304 -> 0.109°; worst-column dev p90: 0.350 -> 0.125°; worst-column tilt p90:
    1.114 -> 0.313°; chord p90: 0.911 -> 0.198°.
  - old_smart (122): dev mean med 0.178 -> 0.059, new<old 119/122, worse>tol 0; worst col
    0.361 -> 0.116; tilt 1.044 -> 0.184.
  - old_neural (13): dev 0.177 -> 0.075, new<old 13/13; worst col 0.355 -> 0.179; tilt 0.754 -> 0.280.
  - old_review (37): dev 0.198 -> 0.128; old_flat (62): 0.110 -> 0.051; old_skipped: 0.141 -> 0.080.
  - Outliers `p119` / `p101` are illustration-graphic-text line detections, not visible body
    regressions (see §3.4). `p108` is skipped/untouched, geometry metric differs only from tone
    changing which illustration lines are detected.
- OCR final outputs old vs v2 (RapidOCR on 260 final rasters):
  - confidence median 99.513 -> 99.515 (delta med 0.000, p10 -0.112, min -0.501).
  - token retention med 1.0000, p10 0.9754, min 0.8497 (`p259`, unchanged blurred page where
    soft-shoulder tone changes tokenization while confidence actually rises 86.03 -> 86.33 and
    token count 346 -> 341; not a warp regression). old_smart retention med .9969 min .9544;
    old_neural med 1.0 min .9836; old_flat med 1.0 min .9627. 0 pages besides p259 below 0.92
    retention / conf drop >1.5.
- Brightness / glare old vs v2: paper_L med 238 -> 238 (delta med -1), contrast 142 -> 141.5
  (delta med -1), paper_uniformity 25 -> 22 (delta med -3), clip>=250 med 0.091% -> 0.000%,
  hot tiles med 0.455% -> 0.000%, glare med 0.000% unchanged. Soft-shoulder benefit confirmed on
  full book.
- Sharpness old vs v2 (independent ink-edge metrics):
  - overall `lap_var` ratio med 0.9797 (p10 .962, 0 pages <.90); `lap_ink` med 0.9904 (p10 .981);
    `grad_edge` med 0.9957; `paper_noise` med 0.8576 (14% less noise than old).
  - old_smart: `lap_ink` .9863 (v1 was .9746), `grad_edge` .9939 (v1 .9876), `lap_var` .9729
    (v1 .9507), paper_noise .838. old_neural: `lap_ink` .9833 (v1 .9730), `grad_edge` .9878
    (v1 .9819), `lap_var` .9600 (v1 .9405).
  - Clarity simulation on v2 outputs: extra δ=0.14 on top (≈ amount 0.50) gives `lap_ink` 1.002,
    `grad_edge` 1.003, `lap_var` 1.003 with paper_noise unchanged .836; so if exact old acutance
    parity is wanted, `CLARITY_AMOUNT` ~0.42–0.44 is the tuned value, at the cost of a bit more
    edge contrast/possible halos. Current 0.36 is a conservative recovery.
- Visual sheets `comparison/audit-followup-2026-12-19/pXXX_before_v1_v2.jpg` generated for
  `p76, p77, p86, p92, p103, p164, p210, p191, p259` (before dewarp / v1 prev agent / v2 new).
  Inspected `p76` and `p164`: v1 shows the wavy rule/underline, v2 matches the straight pre-warp
  rule. `p259` sheet shows untouched before/v1/v2 (now review-flagged after final gate tweak).

### 5.3 Unit tests / lint
- Ruff (`ruff check src tests desktop.py`): All checks passed (final tree).
- Full unit suite (`python -m unittest discover -s tests`, log
  `scratch/unit_all_v2_final_out.txt`): **Ran 265 tests in 187.7 s — OK (skipped=3)**.
  (The console also prints a benign mocked `PP-DocLayoutV4 inference failed (DML transient error)`
  line from an existing layout test; the suite result is OK.)
- Targeted `test_smart_dewarp` + `test_curved_geometry_and_dewarp` + `test_rim_clarity_and_alignment`
  (43 tests) passed earlier; 4 added/updated guard tests pass on the final tree.
- Final production-code synthetic survey (`audit_prod_synth_wide_final_out.txt`): wide 105/105
  curls accepted (dev 0.487->0.072, worse>0.02: 0); benchmark 56/57 accepted (intended sparse skip);
  flat refs untouched; all 5 designed layouts `flat/intentional_rotated_layout`.
- Note: after the final full v2 run, the only code tweak was moving the `chains >= 2` check ahead
  of the rigid-baseline early return in `_intentionally_rotated_layout` (so `chains=[]` cannot
  bypass corroboration). Targeted p259 rerun with final code = `review/no_candidate_passed_checks`;
  unit tests + synthetic survey were rerun on the final tree. No accepted real page's geometry
  changes from this tweak (only p259's classification/review flag).

## 6. External alternatives researched (broader pipeline, future options)

User note: licensing is not a blocker for this project (repo can be private), but accurate license
and offline compatibility notes are kept for future decisions.

### 6.1 Dewarp / flattening
- **Flattener** (`github.com/deveworld/flattener`, Apache-2.0; pip `flattener-scan`; ONNX Runtime
  CPU models total ~36 MB: dewarp, page gate, orientation; also spread splitting). Most promising
  end-to-end alternative to benchmark against our pipeline on real phone captures. Newer project,
  trained on synthetic docs, needs layout-preservation/table/rotated-block testing; model input is
  full photo (gate/detect/orient/dewarp) vs our rectified-page smart dewarp. Benchmarked in §6.1b.
- **AADD** (AAAI 2026): axis-aligned loss/inference; README says Apache-2.0 and models/code release
  status is "coming soon" (first short research brief said MIT + ONNX; README is authoritative).
  Its goal of forcing axis alignment is contrary to preserving intentionally rotated content.
- **SyntheticDoc high-res checkpoint** (MIT, PyTorch; 121×177 grid) and UVDoc: possible neural
  fallback upgrades if exported to ONNX; page-cropped input.
- **PINTO0309/doc-dewarping** (MIT, classical GCS surface + LSD line segments with robust outlier
  rejection): closest classical prior art to our new straight-chain constraints; reference only.

### 6.1b Hands-on benchmark: Flattener 1.1.1 ONNX vs current pipeline
Installed in an isolated scratch venv (Python 3.12, `uv pip install flattener-scan`, ONNX CPU backend,
models auto-downloaded to `scratch/hf_cache`), run on original camera photos from the demo book:
`flattener-scan -i DSCF...JPG <out> --backend onnx --threads 4 --long-side 2400 --json --record`.
Script: `scratch/compare_flattener.py`; results/sheets:
`comparison/flattener-vs-current/` (`comparison.json`, `<photo>_our_vs_flattener.jpg`).

| Photos / pages | Current v2 geometry (dev / worst-col / chord90 °) | Flattener geometry | Notes |
|---|---|---|---|
| DSCF4498 → p54/p55 (3-col) | p54 .082/.164/.370; p55 .035/.119/.222 | p54 .097/.199/.543; p55 .074/.138/.328 | Current straighter; token retention vs current .9963/.9967; Flattener p55 narrower crop (2400×1697 vs 3508×2562) |
| DSCF4509 → p76/p77 | p76 .076/.141/.211; p77 .056/.442/.137 | p76 .087/.181/.305; p77 .110/.246/.489 | Current better overall; Flattener token retention .9882/.9927; p76 lines 66→64 |
| DSCF4517 → p92/p93 | .065/.184/.352 and .070/.149/.350 | .115/.287/.498 and .080/.173/.435 | Current better; retention .9951/1.0; Flattener OCR conf +0.22 on p92 |
| DSCF4537 → p132/p133 | p132 .154/.431/.342; p133 .036/.149/.159 | p132 .134/.303/.241 (lines 58→53); p133 .079/.176/.365 | Mixed; Flattener loses 5 lines on p132, retention .9962/.9932 |
| DSCF4553 → p164/p165 | .090/.262/.139 and .064/.100/.198 | .093/.153/.274 and .095/.151/.411 | Flattener better wcol p164, current better dev/chord p165; retention .9888/.9904 |
| DSCF4591 → p240/p241 (sticky notes) | p240 1.128/1.844/5.985; p241 .857/1.236/3.361 (untouched design) | p240 .697/1.139/3.772; p241 .544/.783/2.574 | **Flattener rotates/flattens designed note text** (chord90 drops ~2.2° / 0.8°) — visibly alters intentional layout; current preserves it |
| DSCF4572 → p202/p203 (full illustration spread) | split correctly, p203 review/untouched (illustration) | **failed to split spread**: one 1621×2400 image (`DSCF4572.jpg`), warnings neighbor_page_partial/possible_occlusion/orientation_uncertain | Current better |
| DSCF4600 → p258/p259 (late lifted right page) | split correctly; both review/untouched (user confirmed right pages lifted considerably by book weight) | **failed to split spread**: one 2400×1855 image (`DSCF4600.jpg`), warnings neighbor_page_partial/page_region_larger | Current better |

Summary:
- Flattener is impressively fast (~1.5–2.4 s per photo/spread on CPU at long-side 2400, models
  ~36 MB) and produces decent flat pages on normal splits, but on this corpus the current v2
  pipeline is equal or better on geometry on most pages, retains more/equal OCR tokens on every
  page (`retention 0.9882–1.0` vs current), and is clearly better on designed sticky-note pages,
  full-illustration spreads, and lifted right-side spreads (Flattener fails to split the last two).
- Flattener output differs in crop/aspect and uses default `--sharpen 1`; its higher `lap_ink`
  is partly sharpen+resolution (not directly comparable). A later fair test could rerun with
  `--long-side 3508 --sharpen 0` and our lighting/OCR stack.
- Verdict: **keep current guarded smart/neural pipeline as primary**; Flattener's small gate and
  orientation ONNX models are the most promising auxiliary pieces to test next (boundary/retake),
  not a wholesale replacement.

### 6.2 Other pipeline stages (second research pass)
- **Boundary/orientation:** Flattener `gate.onnx` + `orient.onnx` (~4 MB total; Apache-2.0; ONNX
  CPU; gate 0.977 mIoU self-reported) and **DocAligner** ONNX (~5–13 MB; Apache-2.0; SmartDoc
  JI 0.989/0.991 self-reported) as fallback for complex backgrounds/low-confidence quads;
  spread/gutter still needs own logic (gate treats open book as one mask). Priority 1 experiment.
- **Layout/read-order alternatives considered:** PP-DocLayoutV3/V4 ONNX (~130–137 MB, Apache-2.0)
  via RapidLayout; DocLayout-YOLO (75 MB ONNX, AGPL code / Apache-2.0 weights) as lighter
  boxes-only fallback; TOC Forge (MIT, TOC→bookmark mapping logic reference); Docling/Marker/
  Surya/MinerU/PP-StructureV3 full stacks rejected as heavy/redundant (Surya/Marker weights also
  OpenRAIL-M). Existing RapidOCR + custom layout code likely sufficient unless reading-order/
  bookmarks become core pain.
- **Lighting/shadow/glare:** **GCDRNet ONNX** (~22 MB, GCNet+DRNet via RapidUnDistort) best
  size/benefit for shadow/colour cast/bleed-through, flag-gated; DocShadow-SD7K (~114 MB) heavy
  hard-shadow specialist; DocRes (MIT, no official ONNX ~264 MB community) trails; clipped glare
  is unrecoverable. Classical robust non-text illumination map with gain clamp/guided smoothing
  remains a cheap fallback.
- **Clarity/deblur:** **NAF-DPM ONNX** (~18 MB, MIT via RapidUnDistort) optional behind blur flag
  with strict OCR-consistency checks; RT-Focuser tiny generic motion deblur (no document evidence);
  DocDiff generative; generic NAFNet/GoPro risk glyph smoothing. Prefer cheap focus/exposure/
  orientation/OCR-confidence quality gating (retake hints) before any deblur model.
- **OCR/layout/bookmarks:** **PP-DocLayoutV3/V4 ONNX** (~130–137 MB Apache-2.0 via RapidLayout)
  if multi-column reading order/heading hierarchy becomes a priority (heavier); TOC Forge
  (MIT, logic reference for TOC→bookmarks); existing RapidOCR + layout code may suffice.
- **Evaluated/not shortlisted:** Docling/Marker/MinerU/PP-StructureV3 full stacks (size/redundancy),
  DocTR (redundant with RapidOCR), DeQA-Doc (7B desktop unusable).

## 7. Scratch tooling / how to reproduce

All under `C:\Users\panag\AppData\Local\Temp\opencode\livetest\improve\` unless noted:
- `final_audit_run.py final_audit_v2` — fresh full 260-page preprocessing to `final_audit_v2/work`.
- `analyze_final_audit.py` — OCR + geometry + brightness/sharpness A/B vs old project work
  (currently pointed at `final_audit_v2`; outputs `analysis.json`, `analyze_final_audit_out.txt`).
- `audit_sharpness.py` — independent ink-edge acutance/noise old vs new + clarity simulation.
- `audit_prod_synth_wide.py` — production smart_dewarp wide-curl/bench/flat/design survey.
- `audit_prod_real260.py` — production smart_dewarp survey on raw 260 source pages (stub OCR).
- `make_audit_sheets.py` — creates `comparison/audit-followup-2026-12-19/pXXX_before_v1_v2.jpg`
  1:1 crop sheets (before / previous-agent v1 / new v2).
- Flattener benchmark: isolated venv at `C:\Users\panag\AppData\Local\Temp\opencode\flattener_venv`
  (`flattener-scan==1.1.1`, Python 3.12, ONNX CPU), cached models in
  `...\opencode\hf_cache`, outputs/logs in `...\opencode\flattener_bench\out` + `batch.log`,
  comparison script `compare_flattener.py`, results/sheets `comparison/flattener-vs-current/`.
- Research/feature artifacts: `audit_rotation_gate.py`, `audit_box_waviness.py`,
  `audit_layout_features.py`, `audit_layout_rules.py`, `audit_box_layout_rule.py`,
  `audit_graphic_guard.py`, `audit_guard_sweep.py`, `audit_mesh_sweep*.py`,
  `variant_mesh*.py`, `build_row_cache.py`, JSON results alongside.
- Repo commands:
  `uv run --locked python -m unittest discover -s tests -v`;
  `ruff check src tests desktop.py` (local ruff at
  `C:\Users\panag\AppData\Local\Programs\Python\Python311\Scripts\ruff.exe`);
  `python scripts/dewarp_synthetic_benchmark.py --out <dir>`.

## 8. Open items / recommended next steps
1. Visually inspect fresh v2 sheets (`comparison/audit-followup-2026-12-19/`) — done for p76/p164/p259;
   sheets available for p77, p86, p92, p103, p210, p191. Flattener sheets in
   `comparison/flattener-vs-current/`.
2. Decide whether to commit the working-tree changes (layout_guard + smart_dewarp + preprocess + tests);
   current changes are uncommitted on top of `f07e680`.
3. Follow-up model tests worth doing: Flattener gate+orient ONNX and/or DocAligner as boundary/orientation
   fallback/veto; GCDRNet ONNX (22 MB) for shadow/uneven-light pages; only if reading-order/bookmarks
   matter, PP-DocLayoutV3/V4/RapidLayout; optional NAF-DPM behind blur flag with OCR consistency checks.
   Flattener full-pipeline was benchmarked here and is not a wholesale upgrade.
4. Consider light post-clarity final-raster geometry check / excluding illustration text from
   live-eval column metrics (`p119`/`p101`), and maybe exclude graphic labels from text-line
   geometry metrics generally.
5. Optional: extend box-layout detector for single-border boxes (currently straight-chain guard
   catches most) and lower-cost chain detector if smart_dewarp CPU time becomes a concern
   (~0.15 s per active analysis page measured). Clarity could be raised from 0.36 to ~0.42–0.44
   if old acutance parity is preferred over lower edge contrast/noise (see §5.2).
6. Full-book fixture/spread regression (`TEXTBOOK_SCANNER_REGRESSION=1`) and comparison preview
   refresh after any further changes. `p259`/`p258` heavy lifted right pages are user-confirmed
   capture issue; current handles them conservatively as review/untouched.

## 9. Model comparison library + extra model tests (2026-12-19 evening)

### 9.1 Interactive comparison menu (built and running)

- Location: `comparison/model-comparison/` (gitignored, self-contained). Local server:
  `python server.py --port 8777`, currently running at `http://127.0.0.1:8777/`; saves the
  user's picks/comments automatically to `comparison/model-comparison/decisions.json`.
- Contents: 10 body pages - **p54, p76, p92, p106, p132, p134, p135, p155, p164, p203** - and
  47 full-resolution candidates. Sources: DSCF4498, 4509, 4517, 4524, 4537, 4538, 4548, 4553,
  4572. **All p240+ / lifted end-of-book pages were deliberately excluded** (earlier draft
  candidates on p240/p241/p258/p259 were deleted) after user frustration about repeatedly
  showing the lifted tail of the book; p134/p135 (DSCF4538) replaced the sticky-note/lifted
  cases so the set still includes an untouched skipped page, an untouched review page with
  glare, and a full-page illustration.
- Candidates per page: Current v2 (fresh `final_audit_v2` output; untouched on p134/p135/p203),
  SyntheticDoc high-res, Flattener 1.1.1, UVDoc unguarded, plus Before dewarp on the 7 pages
  where v2 ran smart dewarp. 4 candidates on p134/p135/p203 (no separate Before-dewarp file).
- Normalization: every model candidate is post-processed with the app's own
  `level_page_lighting(side, strength=0.75)` -> `fit_to_page(300 DPI)` ->
  `restore_text_crispness(amount=0.36, side=side)`, so brightness/tone/clarity baseline matches
  Current (minor crop/aspect differences remain part of what is being judged). Current v2 and
  Before-dewarp already carried this pipeline from the audit run.
- Menu behaviour: per-page verdict (Pick as best / None looks acceptable / Clear verdict), area
  checkboxes (text straightness, sharpness, layout & graphics, crop/margins, lighting, noise &
  artifacts, other), "Where on the page" field, free-text comments, optional per-candidate notes,
  overall notes, auto-save + Save now + beforeunload beacon, progress/undecided navigation,
  full-resolution lightbox (wheel zoom around cursor, drag pan, double-click 2x, [ / ] candidate
  switch, Pick as best inside viewer, Esc close), and a hidden-by-default Technical details toggle
  showing automatic geometry/OCR/acutance metrics per candidate. Raw metrics are in
  `assets/metrics_full.json` (computed with `scripts/pipeline_live_eval.py` at 1600 px + token
  retention vs Current + ink-edge acutance). Metrics are diagnostic only; picture-heavy pages
  p134/p135/p203 have very few text baselines and produce noisy line-detector angles.
- Validation of menu: tested in OpenCode browser at 880x867 viewport (Chrome-like Chromium):
  pick/area/where/comment/candidate-note/general-note saves round-trip to decisions.json, reload
  persistence, none/clear toggles, Next/Jump-undecided navigation, metrics toggle, lightbox
  open/zoom/reset/next/pick/Esc. Fixed a mobile-width grid overflow (`.rail` needed
  `min-width:0`) and confirmed no new console errors.

### 9.2 Extra model tests (2026-12-19 evening)

- **Flattener 1.1.1 fair rerun** (`--long-side 3508 --sharpen 0 --pages auto`, forced
  `--pages 2` when auto failed; outputs in `...\flattener_bench\fair_auto` and `fair_forced`,
  logs `fair_batch*.log`; normalized copies in `...\model_comparison_outputs\flattener`):
  - Auto split succeeded for DSCF4498, 4509, 4517, 4524, 4537, 4548, 4553, 4591 (single left/right
    pages picked from split pairs). Auto split **failed** for **DSCF4538** (single unsplit
    `DSCF4538.jpg`) and **DSCF4572** (single unsplit `DSCF4572.jpg`); `--pages 2` then succeeded
    for both (`rectified_with_warnings`, reason `two_pages`), giving p134/p135 and p203.
  - Normalized metrics vs Current on the 10 pages (dev mean / worst-col / chord p90 deg):
    - Current better geometry on all 7 smart-dewarped pages except p132.
    - p132: Flattener dev .068 vs Current .154, worst .125 vs .431, chord .218 vs .342 - but
      detected text lines 51 vs Current 58 (loses 7 grayscale baseline detections) and token
      retention vs Current is .9962.
    - p135 (Current untouched): Flattener .042/.063/.172 vs Current .151/.181/.553; p203
      (Current untouched): Flattener .058/.117/.209 vs Current .261/.316/.823. Encouraging on
      those untouched review pages, but automatic metrics there are line-sparse; visual vote in
      the menu decides.
    - Token retention vs Current .9744-1.0 across all pages. **Ink-edge acutance after the same
      clarity 0.36 pass is consistently ~0.84-0.88x Current on every page** (e.g. p54 218.5 vs
      257.4; p92 194.2 vs 230.2; p203 264.8 vs 310.9). Earlier default `--sharpen 1` masked this;
      at `--sharpen 0 --long-side 3508` Flattener's remap is softer even after our clarity pass.
- **SyntheticDoc high-res 121x177** (MIT; PyTorch 2.16.0+cpu / torchvision 0.29.2+cpu in
  `...\opencode\synthdoc_venv`; repo `...\opencode\synthdoc_repo` at `training/`; checkpoints
  `training/model/highres_121x177.ckpt` and `original_31x45.ckpt` downloaded from
  `https://igl.ethz.ch/projects/SyntheticDoc/`; high-res used at input resolution 1440x1024,
  `--no-shadow-removal`; 10 padded inputs -> `synthdoc_outputs_pad`, normalized copies in
  `model_comparison_outputs\syntheticdoc`):
  - Unpadded inference on p54 cut/cropped page edges; fixed by adding a 6% neutral outer margin
    (118,118,122 RGB) before inference. Model maps the full canvas to a full rectangular page
    (no neutral border remains). Side effect: normalized width is ~2.9% wider than Current
    (e.g. p54 2639 vs 2563 at 3508 tall) because the padded canvas aspect is wider; visible in
    the menu as slightly wider page geometry.
  - Geometry vs Current: Current better mean deviation on p54, p92, p106, p132, p155; p76 tie
    (.076 both, SyntheticDoc chord .160 vs .211); p164 SyntheticDoc slightly better dev
    (.076 vs .090) but worst-col .236 vs .262. On Current-untouched pages p135 .132 vs .151
    dev (mixed OCR .463 vs .714), p203 .178 vs .261 dev but chord 1.014 vs .823 (mixed).
  - Token retention vs Current .9744-1.0 (p54 .9963, p76 .9882, p92 .9806, p106 .9744,
    p132 .9962, p155 1.0, p164 .9926, p135 1.0, p203 1.0; p134 no text). Ink-edge acutance
    after same clarity pass ~0.95-0.97x Current (slightly softer than Current, slightly better
    than Flattener).
  - Runtime CPU: model load + 10 pages in about 1-2 minutes total; feasible. `original_31x45`
    checkpoint was downloaded but not tested.
- **UVDoc unguarded normalized** (`...\model_comparison_outputs\uvdoc`; repo `UVDoc_grid.onnx`
  via `dewarp_page` neural path; raw model output + our leveling/fit/clarity):
  - Unpadded UVDoc on p54 clipped/cut page corners/edges (output border fractions showed gray
    padding covering bottom/right only); fixed with same 6% neutral margin + neutral border trim
    so page edges survive. Output page width varies slightly (fit preserves trimmed ratio).
  - Geometry vs Current: mixed/worse on most text pages (p54 dev .147 vs .082, worst .338 vs
    .164, chord .888 vs .370; p92 chord 1.075 vs .352; p106 dev .208 vs .083). p132 dev
    .149 ~ Current .154 but worst .229 better than .431; p155 .100 vs .054 dev; p135 .128 vs
    .151; p203 .190 vs .261 dev but chord .853 vs .823. p134 automatic 3.34 deg comes from a
    single detected title/illustration line, not trustworthy.
  - Token retention vs Current .9701-1.0; acutance ~1.00-1.02x Current (sharpness preserved).
    Visual vote in menu decides whether unguarded UVDoc ever wins on a review page.
- **RapidUnDistort GCDRNet + DRnet (unshadow) and NAF-DPM (unblur)** (installed scratch
  `...\opencode\rapid_venv`, `rapid-undistorted==1.0.1`; ONNX models auto-downloaded from
  ModelScope to `rapid_undistorted/models/{gcnet,drnet,nafdpm}.onnx`, ~39 MB total; config
  `...\opencode\rapid_models_config.yaml`; outputs `...\opencode\rapid_bench`):
  - Quick test on 2200 px long-edge current v2 outputs p134, p135, p203, p258 (p134 unshadow
    ~1.5 s, NAF-DPM unblur ~9.3 s on CPU; p135/p203/p258 unshadow ~0.8-1.8 s; p203 unblur
    ~8.4 s).
  - Visual check p134: **GCDRNet oversaturates and blows out/over-contrasts highlights**;
    **NAF-DPM looks softer and shifts tone** (text/photo contrast washed). Neither is integrated
    into the comparison menu; not recommended for adoption based on this test (GCDRNet's
    research promise for shadows/bleed-through did not translate cleanly on this glossy textbook
    with clipped glare, where clipped highlights cannot be recovered anyway).
- Scratch tooling for this evening (under `...\opencode\livetest\improve\`):
  `gen_candidates_uvdoc.py`, `gen_candidates_flattener.py`, `build_comparison_metrics.py`,
  `build_comparison_library.py`; outputs `...\opencode\model_comparison_outputs\{flattener,uvdoc,syntheticdoc}`,
  `...\opencode\flattener_bench\{fair_auto,fair_forced}`, `...\opencode\synthdoc_outputs_pad`,
  `...\opencode\synthdoc_inputs_pad`, `...\opencode\rapid_bench`.
- Next step: once the user votes/comments in the menu, read
  `comparison/model-comparison/decisions.json` (best, areas, where, comment, candidate_notes,
  general_comment) and use the winning approaches + failure comments to drive generic fixes;
  do not adopt any model wholesale from automatic metrics alone. Rebuild the library after
  pipeline changes with `build_comparison_library.py` (assets/data) and keep the server
  restartable via `python server.py`.

## 10. User decision analysis (saved picks/comments in decisions.json)

### 10.1 Tally (10 cases, 1 verdict = none)
- **SyntheticDoc high-res: 6 picks** - p54, p132, p134, p135, p155, p164.
- **Flattener 1.1.1: 3 picks** - p76, p92, p203.
- **None: 1** - p106 ("obviously out of focus or captured during movement").
- **Current v2: 0 picks; UVDoc: 0 picks; Before dewarp: 0 picks.** On the 7 pages where Current
  applied smart dewarp (54, 76, 92, 106, 132, 155, 164) SyntheticDoc won 4, Flattener 2, none 1;
  Current was never preferred ("just waves the text, doesn't do a lot"). Current was untouched
  (skipped/review) on p134/p135/p203, where users still chose SyntheticDoc (p134/p135) or
  Flattener (p203) over it.
- Areas checkboxes barely used (only p54 ticked Text straightness + Layout/graphics). Comments
  are the useful signal: straightness/waviness, stretch, borders/spine split, sharpness/natural
  look; no comments about brightness/tone (normalization was neutral; paper_L matched within 0-1).

### 10.2 What the user wants / does not want
- Wants physical, whole-page flattening: removes waviness toward column/block ends, restores
  lateral foreshortening ("subtle stretching"), keeps page margins and outer book-side/page
  boundary straight, spine split does not grab the neighbour page or cut close to content.
- Wants text straight **relative to itself**, not forced to absolute 0 degrees or overcorrected:
  p164 comment explicitly says slight diagonal/natural residual angles are fine; SyntheticDoc
  "doesn't artificially overcorrect straightness".
- Wants clean sharpness / natural detail. Perceives SyntheticDoc as sharpest; Flattener is
  "a bit less sharp than syntheticdoc" and on p203 looks "a bit like a facelift haha" though
  accepted when geometry wins.
- Does not want: Current's under-correction/waviness; UVDoc; border denting/cutting close to
  content/spine leakage (p92, p54); blurry motion-affected capture pages presented as model
  choices (p106); absolute-metric overcorrection or overshoot stretch (p132 Flattener +5.0% vs
  SyntheticDoc +2.7% was not chosen).
- Tradeoffs: on p203 geometry/graphics straightness beat sharpness; on p135 Flattener had the
  best automatic geometry but was narrowest (-0.9% vs Current) and softest (~0.87x Current
  acutance), and SyntheticDoc (+2.7% wider, ~0.96x Current, lower glare) won; p76 Flattener
  won on visible outer-side/border straightness even though its text metrics were worse.

### 10.3 Hidden congruences / metric contradictions in the data
1. **Width stretch signature:** every one of the 9 picks is wider than Current by **+2.68% to
   +3.87% (mean +3.09%)**. SyntheticDoc picks average +2.84% (2.68-2.97%); Flattener picks
   average +3.60% (3.10-3.87%). Current keeps projected width nearly unchanged (ratio ~0.729-
   0.731); user systematically prefers pages widened ~3-4% (restoring curved-page projection
   foreshortening). UVDoc widens ~1.4-2.8% too, so width is necessary-not-sufficient here, but
   it is the strongest shared signature of all picks and explains repeated "stretch" praise.
2. **Self-curvature vs absolute-horizontal metrics:** user picks improve `curl` (curv_score)
   vs Current on **7/8 text-bearing pages** (all except p76 +4.9%; p54 -19%, p92 -4%, p132
   -10%, p135 -46%, p155 -17%, p164 -11%, p203 -77%) and improve `max_bow_px` on **7/8**
   (same except p132: 23.0px vs Current 19.3px, right-column residual; Flattener/uvdoc lower).
   By contrast picks improve absolute `dev_mean_deg` only **3/8** and `chord_p90_deg` only
   **1/8** (p203) vs Current - `worst_col_dev` 3/8. The old absolute-horizontal metrics largely
   rank Current above the user's picks; they penalize preserved slight relative tilts (e.g.
   p155 SyntheticDoc right column ~+0.26 deg, p132 columns -0.16/-0.21 vs Current right col
   ~0.00). This quantitatively matches the p164 comment: target is low curvature/self-
   straightness + natural relative geometry, not all lines at 0 deg. Note SyntheticDoc still
   has a real outlier on p132 right column (dev_p90 0.778 deg, max_bow 23px) that the user did
   not notice; a guard should watch per-column residuals (median/p90 over columns, not max of
   raw absolute).
3. **Acutance paradox:** chosen candidates have lower `lap_ink` than Current on 9/9 picks
   (SyntheticDoc 0.949-0.967x, mean 0.956x; Flattener 0.843-0.883x, mean 0.863x), yet user
   repeatedly calls SyntheticDoc sharper and notes Flattener is less sharp on p203. Relative
   model ordering (SyntheticDoc ~1.12x Flattener) matches perception; Current's higher
   Laplacian is not perceptual sharpness (likely inflated by waviness/noise/crop). Do not target
   raw lap_ink.
4. **p106 capture-quality gate:** user verdict none is corroborated by data - p106 has lowest
   OCR confidence among pages (98.23-98.91 vs 99.18-99.71 elsewhere), low ink acutance (132 vs
   173-294 on other text pages), fewer detected lines (26-32). This is blur/motion in capture,
   not dewarp candidate failure; add blur/focus gate or exclude from comparison sampling.
5. **OCR/content safety:** chosen candidates retain 98.82-100% of Current tokens and OCR conf
   within +/-0.25; p135 SyntheticDoc even has lowest candidate OCR conf (-0.25) yet wins
   visually, p203 Flattener OCR 99.294 vs SyntheticDoc 99.449. OCR is not driving picks and no
   content loss is evident.
6. **Geometry-only selector would fail:** p135 Flattener is #1 on dev/worst/chord/curl/OCR
   among candidates yet not chosen (narrower/softer; SyntheticDoc preference); p76 Flattener
   is 4-5th on dev/worst/curl/acutance yet chosen for outer book-side/border. p92 Flattener
   (curl rank 1, width +3.83%) and p203 (rank 1 on every geometry metric, width +3.10%) are
   metric-corroborated. p132 Flattener has best geometry numbers but loses 7 detected lines
   (51 vs 58), is softest (0.88x) and widest (+5.0%) -> SyntheticDoc chosen instead. p134
   SyntheticDoc has no text metrics, width +2.68%, lower glare_pct (1.30 vs Current 1.81 /
   Flattener 1.97) and mid acutance; plausible stretch/sharpness/glare win.
- Design implication: SyntheticDoc-style global whole-sheet unwarp + natural lateral expansion
  (~3%) + clean rendering is the best base; add Flattener-like page-boundary/outer-book-side
  preservation and straight-graphics handling for layout/edge-heavy pages. Add page-boundary
  straightness + self-curvature metrics, avoid absolute-0 overcorrection, add blur page gate,
  and keep a second Flattener candidate for boundary/graphic-sensitive pages until a hybrid
  captures both.

## 11. Round-2 comparison test + extra models/tools (2026-12-19 late evening)

### 11.1 Library, pages and UI
- Location: `comparison/model-comparison-round2/` (gitignored, self-contained). Server:
  `python server.py --port 8778`, running at `http://127.0.0.1:8778/`; decisions reset to clean
  empty state (`decisions.json`, schema 2) for the user. Round-1 menu remains at
  `comparison/model-comparison/` port 8777.
- **10 new pages, 10 candidates each = 100 normalized results**:
  pages **17, 26, 43, 70, 113, 121, 137, 139, 196, 213** from ten distinct photos
  (DSCF4479, 4484, 4492, 4506, 4527, 4531, 4539, 4540, 4569, 4577). All are in the body
  (p17-p213; nothing from the last 20 pages). Screened for sharp/good captures: source focus
  2001-3013, OCR confidence 99.59-99.70%, 259-409 tokens, glare <=0.31%, all v2 smart dewarp
  accepted (strength 0.75-1.0). Layouts include Q&A boxes, timelines, a UN diagram/boxes, maps,
  photos and dense columns.
  - An initial candidate page p188 (DSCF4565) was **removed** and replaced by p137 (DSCF4539):
    Flattener auto failed to split DSCF4565 (unsplit sideways single output 2329x3508) and
    forced `--pages 2` produced sideways narrow half-spreads (1160/1164x3508, `page_cut_off`),
    making its Flattener/hybrid candidates invalid. DSCF4539 auto-split cleanly.
- Candidates per page (same order/keys 1-9,0): `current`, `syntheticdoc_6`, `syntheticdoc_3`,
  `syntheticdoc_9`, `flattener_0`, `flattener_sharp`, `flattener_4096`,
  `hybrid_flat_synth`, `aadd_full`, `docscanner`.
- **Same normalization for all**: our `level_page_lighting(side, 0.75)` -> `fit_to_page(300 DPI)`
  -> `restore_text_crispness(0.36, side)` on every model/variant raw output; Current v2 is the
  fresh audit output (already normalized). Tested switches only: SyntheticDoc neutral margin
  3/6/9%; Flattener `--sharpen 0` vs `0.4` and `--long-side 4096` vs 3508; AADD AP margin 0.06
  (intrinsic); DocScanner 6% neutral input margin to avoid clipping; hybrid pipeline.
- **New keyboard-first UI**: Stage view (one large focused model) + Compare grid toggle (G);
  candidate chip strip; `←/→` switch models, `↑/↓` (PageUp/PageDown) switch pages, `Enter` pick
  focused, `N` none, `C` clear, `1-9/0` pick model directly, `Z` full-res lightbox, `T`
  technical details, `?` help/legend modal. Single-key shortcuts pause while typing in fields.
  Lightbox: `←/→` model, `↑/↓` page (keeps model slot), `Enter` pick displayed, wheel zoom
  around cursor, drag pan, double-click 2x, `+/-/0`, `Esc`; also on-screen Page/Model/Pick/Close
  buttons. Stage metrics panel shows output size, width% vs Current, self-curvature (curl), max
  bow, absolute deviation, worst-column, chord p90, OCR confidence, token retention, acutance,
  paper L85. Tested in Chromium desktop 1874x1279 (and round-1 menu at 880x867): arrow-key
  model/page navigation, digit picks, N/C, Enter, stage↔grid, T, help modal, lightbox
  model+page arrows + Enter pick + Esc, autosave and persistence all passed with zero console
  errors. Fixed round-1 mobile rail overflow is inherited.
- Scratch tooling: `run_flattener_round2.py`, `gen_candidates_round2.py` (SyntheticDoc margin
  sweep, DocScanner, AADD, hybrid), `normalize_round2_final.py`, `build_round2_metrics.py`,
  `build_round2_library.py`, `test_boundary_tools_round2.py`; raw/final outputs under
  `...\opencode\round2\{raw,final,flattener}`; manifest `round2\final\manifest_final.json`,
  boundary results `round2\boundary_tests.json`.

### 11.2 Model/tool findings (automatic metrics vs Current across the 10 new pages)
- **Flattener 1.1.1 variants** (auto split succeeded 10/10 new photos; 0 forced splits):
  - `flattener_0` (3508, sharpen 0): mean width +2.17% vs Current (range -1.1%..+4.1%, not a
    consistent stretch); curl ratio 1.266x Current, dev +0.032 deg, chord +0.181 deg; acutance
    0.856x Current; min token retention .9787.
  - `flattener_sharp` (sharpen 0.4): geometry essentially unchanged (curl 1.284x, dev +0.031,
    chord +0.183), token retention same, **acutance 1.205x Flattener-0 = ~1.032x Current**.
    Mild internal sharpen 0.4 fixes Flattener's softness; now in menu as a serious border/softness
    tradeoff candidate.
  - `flattener_4096` (long-side 4096, sharpen 0): geometry unchanged, **acutance 0.943x
    Flattener-0 (0.807x Current)** because fitting to 3508 long softens the extra resolution;
    no gain at standard page size. Not recommended.
- **SyntheticDoc highres margin sweep** (all 10 pages):
  - Width vs Current: 3% margin +1.54% avg (1.5-1.6%), 6% +2.97% (2.8-3.1%), 9% +4.27%
    (4.1-4.4%). Round-1 6% setup reproduces its consistent ~+3% stretch.
  - 3% margin is **worse** on self-curvature: curl 1.253x the 6% value, dev +0.027, chord +0.183
    vs Current (6%: curl 0.998x, dev +0.012, chord +0.093; 9%: curl 0.988x, dev +0.008, chord
    +0.093). 3% min token retention .9768, 6% .9735, 9% .9636; OCR deltas all ~-0.02..-0.04.
  - 6% and 9% are geometrically similar; 6% has slightly better token retention. Menu tests
    whether +4.3% stretch (9%) is better/worse than +3% (6%) visually.
- **Hybrid Flattener→SyntheticDoc** (`hybrid_flat_synth`): Flattener 3508 sharpen-0 page ->
  6% margin -> SyntheticDoc, width restored to Flattener aspect. Width tracks Flattener
  (+2.15% avg), **best average self-curvature (curl ratio 0.944x Current)**, dev +0.015, chord
  +0.107, geometry often near SyntheticDoc; however **acutance 0.734x Current** (double
  resampling + clarity) -> very soft. In menu to judge if boundary+straightness outweighs
  softness.
- **AADD full (AAAI 2026, MIT)** — official release branch `aaai2026-release`, checkpoint
  `aadd_full.pkl` / HF ONNX 31.6 MB, input 488x712 RGB, output 45x31 grid; ran official PyTorch
  CPU code with AP pass (`ap_margins=[0.06]`, ~1.0-1.2 s/page). Note raw README on `main` was
  stale; release branch/HF has weights. Normalized result: width 0% (same page aspect as Current,
  no lateral expansion), curl 1.318x Current, dev +0.074, chord +0.491, OCR -0.025, min token
  retention .9503, acutance .967x Current. Metric behavior suggests near-identity geometry on
  these already page-cropped sources + axis-aligned constraint hurting; visually in menu, likely
  weak vs SyntheticDoc.
- **DocScanner-L (IJCV 2025)** — official weights downloaded from repo's Google Drive folder
  (`DocScanner-L.pth` 29.3 MB + `seg.pth` 4.7 MB), repo code hardcoded CUDA/old torch; ran on CPU
  with `map_location='cpu'` and device fixes in scratch script (0.5s forward/page, 12 recurrent
  iters at 288x288). 6% neutral input margin prevents edge clipping (unpadded output clipped left/
  top). Normalized: width +2.97% (same canvas artifact as SyntheticDoc because output maps full
  canvas), curl 1.917x Current (worse on 9/10 pages), dev +0.080, chord +0.385, OCR -0.050, min
  token retention .9888, acutance .965x Current. Present in menu; metrics weak.
- **DocAligner ONNX (boundary tool)** — tested LCNet100 4.8 MB and FastViT-SA24 83 MB heatmap_reg
  mirrors (Apache-2.0) with upstream heatmap decoding. Reference card image matched expected
  corners (~40-49,198-225,385-422,345-361; peaks ~0.93). On original open-book photos,
  FastViT-SA24 returned the **whole open-book spread's outer corners** on 9/10 photos (peaks
  mostly 0.3-0.87; p196 failed) and LCNet100 on ~7/10; neither reliably finds individual
  left/right page corners. On padded single-page images (page border at known pad), predictions
  were inconsistent/low-confidence (LCNet100 median peak .015, corner error median 19.3%, max
  95.7%; FastViT median peak .597, corner error median 11.2%, max 64.8%). **Not adopted**;
  open-book spread splitting/corners remain with existing page/spread geometry + Flattener
  gate/orient.
- **Flattener gate + orient ONNX (boundary/orientation test)** — part of Flattener 1.1.0 ONNX
  bundle (gate 2.25 MB, orient 1.78 MB; exercised through all variant runs + `boundary_tests.json`).
  On the 10 new photos: all 10 `two_pages` auto split, outcomes `success`/rectified with
  warnings, **0 orientation_uncertain warnings** (orientation decisions stable/unambiguous on
  this set), `possible_occlusion` warnings 4/10, `neighbor_page_partial` 2/10,
  `source_downscaled` 10/10. Gate/orient worked as orientation/split sanity checks, but they are
  not a drop-in replacement boundary detector for arbitrary captures (forced splits remain
  fragile; see discarded DSCF4565).
- **Page-selection lesson**: p188/DSCF4565 was sharp by source metrics (focus 2037, OCR 99.70%)
  and still exposed a Flattener split/orientation failure, while 10 other photos split cleanly.
  Keep a cheap split-success/boundary sanity check in candidate sampling; do not assume sharpness
  metrics alone guarantee a clean multi-model test page.

### 11.3 Round-2 aggregate table (mean vs Current; 10 pages)
| Candidate | Width vs Current | Curl ratio | Dev Δ (deg) | Chord Δ (deg) | OCR Δ | Min token ret. | Acutance ratio |
|---|---:|---:|---:|---:|---:|---:|---:|
| current | 0.00% | 1.000 | 0.000 | 0.000 | 0.000 | 1.0000 | 1.000 |
| syntheticdoc_6 | +2.97% | 0.998 | +0.012 | +0.093 | -0.039 | 0.9735 | 0.960 |
| syntheticdoc_3 | +1.54% | 1.202 | +0.027 | +0.183 | -0.008 | 0.9768 | 0.963 |
| syntheticdoc_9 | +4.27% | 0.988 | +0.008 | +0.093 | -0.023 | 0.9636 | 0.958 |
| flattener_0 | +2.17% | 1.266 | +0.032 | +0.181 | -0.039 | 0.9787 | 0.856 |
| flattener_sharp | +2.17% | 1.284 | +0.031 | +0.183 | -0.030 | 0.9787 | 1.032 |
| flattener_4096 | +2.14% | 1.276 | +0.032 | +0.184 | -0.039 | 0.9716 | 0.807 |
| hybrid_flat_synth | +2.15% | 0.944 | +0.015 | +0.107 | -0.041 | 0.9716 | 0.734 |
| aadd_full | 0.00% | 1.318 | +0.074 | +0.491 | -0.025 | 0.9503 | 0.967 |
| docscanner | +2.97% | 1.917 | +0.080 | +0.385 | -0.050 | 0.9888 | 0.965 |

(Width range for Flattener variants is -1.1%..+4.1% because Flattener's page boundary crop varies;
SyntheticDoc widths are tightly consistent at +1.5%/+3.0%/+4.3%.)

### 11.4 Next step
- Wait for user votes/comments in `comparison/model-comparison-round2/decisions.json`; read
  best/areas/where/comment/candidate_notes/general_comment and use them to decide whether to
  promote SyntheticDoc 6% or 9% margin, Flattener sharpen 0.4, or a controlled hybrid; treat
  AADD/DocScanner as tested unless visual votes contradict metrics. Then apply chosen generic
  pipeline changes + tests and update docs/report. Keep both menus restartable
  (`python server.py --port 8777` / `--port 8778`).

## 12. Round-2 user verdicts + SyntheticDoc promoted to primary engine (2026-12-19)

### 12.1 User decisions (comparison/model-comparison-round2/decisions.json)
- **SyntheticDoc won every page (10/10).** `syntheticdoc_6` (6% margin) chosen on **8/10**:
  p26, p43, p70, p121, p137, p139, p196, p213. `syntheticdoc_9` chosen on **2/10**: p17 and
  p113. No other model received a single pick (Current v2, Flattener variants, hybrid, AADD,
  DocScanner: 0 picks).
- Notes: 6% repeatedly called "most balanced"; p26/p43 "could be sharper"; p121 "most balanced,
  but the 9% was sharper again" yet still picked 6%; p17 9% "sharpest... quite wide, is that a
  problem?"; p113 9% "most sharpness, most balanced, but a bit wide"; p137 6% "most balanced
  really like it, and surprisingly sharp".
- AADD notes: p17 "cropped in far too much"; p43 "sharpest i think but it stretched the right
  side too high"; p213 "actually prefer this one, a bit close cropped for my taste but overall
  pretty good" (still chose syntheticdoc_6 as best). DocScanner p17: "horrible, completely
  warped everywhere basically". User frustration: stop defending Current; just use
  SyntheticDoc as the pipeline, which is what we now do.
- "Wide" question: SyntheticDoc's neutral outer-margin canvas is mapped to the full output
  rectangle, so larger margin widens the page horizontally without changing height (6% avg
  +2.97% width vs Current; 9% avg +4.27%, i.e. +1.30 percentage points wider than 6%).
  Round-2 metrics show 9% vs 6% acutance ratio .958 vs .960x Current, curl .988 vs .998, dev
  +.008 vs +.012, chord +.093 vs +.093 - nearly identical geometry/sharpness; the perceived
  extra sharpness of 9% on some pages is likely horizontally wider glyphs/strokes rather than
  more resolution. 6% is the balanced default; 9% can be an optional per-page setting later.

### 12.2 Promotion implementation
- New `src/textbook_scanner/pipeline/syntheticdoc.py`:
  - ONNX engine for SyntheticDoc high-res 121x177: input 1x3x1440x1024 RGB in [-1,1],
    output 1x2x121x177 normalized backward grid. Reproduces the round-1/round-2 evaluation
    preprocessing: 6% neutral outer margin (BGR 122,118,118 = RGB 118,118,122), PIL
    antialiased bilinear resize to 1024x1440 (matching torchvision.transforms.Resize), cv2
    bilinear remap of the full padded canvas.
  - Model file `data/syntheticdoc/SyntheticDoc_highres_121x177.onnx` (31,597,452 bytes,
    SHA256 `8e64a29c1c7a8e027448059be809882bbc43e1f2b8bcf1568d372112c64d57ac`), exported
    from SyntheticDoc `highres_121x177.ckpt` (checkpoint config: image_size [1440,1024],
    bm_out_size [121,177], num_filter 32, kernel_size 5) with opset 17. Verified ONNX vs
    PyTorch max grid diff 0.00062 (mean 0.00012) and cv2 remap vs torch grid_sample within
    +/-1 uint8. Model lookup: env `TEXTBOOK_SCANNER_SYNTHETICDOC_MODEL`, bundled data dir, or
    `settings.DATA_DIR/syntheticdoc` (source checkout DATA_DIR=repo/data); checksum verified
    once per process; uses existing `gpu` execution lock / inference-session helper.
  - Grid safety guard (finite, |coord|<=1.25, normalized-grid determinant 0.01..10, derivative
    <=5; real grids are ~+/-0.91, det min ~0.08, max ~0.92 - lenient technical fallback only).
    Intentional-layout check reuses smart_dewarp/layout_guard: opposing-rotation/rotated-box
    layouts (e.g. sticky pages p240/p241) return flat untouched rather than being warped.
- `preprocess.py`: **SyntheticDoc is now the primary dewarp engine** on geometry-rectified
  pages when curl correction is enabled. It runs on the pre-tone aligned raster (`tone_source`)
  and then re-applies the normal enabled tone flags (auto_wb / leveling / glare) so results
  exactly match the evaluated pipeline; accepted pages get flag `neural_dewarped`, report
  reason `syntheticdoc_unwarp_accepted`, engine metrics (`engine`, `margin`, shapes), and
  before-dewarp reference. Existing guarded smart/UVDoc paths are now **only a technical
  fallback** when the model is missing/fails or a grid is unsafe; intentional-layout flat result
  skips legacy engines so the page stays untouched. `provenance.prep_key` adds
  `syntheticdoc_renderer: 2` for curl-enabled pages (1 at initial promotion, bumped to 2 with
  the clipped-text edge guard), invalidating old cached page revisions so the next Process Book
  run switches pages to SyntheticDoc.
- Added `tests/test_syntheticdoc_dewarp.py` (9 tests): neutral padding, full-canvas remap,
  grid guard folds/NaN/wild values, fake-session preprocessing tensor shape/normalization,
  accepted path, intentional-layout untouched, missing-model/unsafe-grid review, primary-wiring
  skips smart+UVDoc and respects per-page curl off, and unavailable/flat fallback wiring.
- End-to-end subset run via `final_audit_run.py final_audit_synthdoc_subset subset
  17,43,70,134,137,213,240` (fresh work dir, installed demo project, real model):
  - p17, p43, p70, p134, p137, p213: outcome ok, flags include `neural_dewarped`,
    report status accepted / reason `syntheticdoc_unwarp_accepted` / engine
    `syntheticdoc_highres_121x177` / margin 0.06; shapes/dimensions and pixels match round-2
    `syntheticdoc_6` finals (mean abs diff 1.72-1.95, p99 9-14, max 33-41 out of 255 - JPEG /
    resampling noise only). p134 illustration is unwarped by SyntheticDoc as preferred in
    round 1. Runtime ~4.3-6.1 s/page in the 3-worker subset run (engine call alone ~0.6-1.1 s).
  - p240 (sticky/intentionally rotated page): outcome ok, report status flat / reason
    `intentional_rotated_layout`, no neural/smart flag (stays untouched).
- Validation: `ruff check src tests desktop.py` clean; new tests 9/9 OK in 1.16s. Full unit
  suite result: **Ran 274 tests in 190.98s — OK (skipped=3)** (includes all 9 new SyntheticDoc
  tests; legacy smart/UVDoc tests still pass because isolated temp data roots fall back).
- Next steps: user can hit Process Book/reprocess in the app to regenerate pages with
  SyntheticDoc; the ONNX asset must be present at `data/syntheticdoc/` (or env override) on
  other machines/private clones until bundling/download hosting is set up. SyntheticDoc 9%
  margin remains a possible optional setting if the user wants the wider look; 6% is default.

### 12.3 Post-promotion real-pipeline check (10 diverse pages)

- Command: `final_audit_run.py final_audit_synthdoc_check subset 17,43,54,70,132,134,137,155,203,213`
  (fresh temp work dir, installed demo project rows + real ONNX model, 3 workers). Outputs:
  `...\opencode\livetest\improve\final_audit_synthdoc_check\` (`new_results.json`,
  `check_metrics.json`; analyzer script `check_synthdoc_pipeline.py` in `livetest\improve`).
- **Reliability: 10/10 outcome ok**, every page status accepted / reason
  `syntheticdoc_unwarp_accepted` / engine `syntheticdoc_highres_121x177` / margin 0.06; no
  fallback log, no review flag, no exception, no hiccup. Wall time 20 s for 10 pages with 3
  workers (4.0-5.6 s/page wall; SyntheticDoc inference itself ~0.6-1.1 s/page). Flags include
  `neural_dewarped` + `clarity_restored`; before-dewarp references saved.
- **Matches the user's chosen comparison results:** fresh outputs compared to the round-1 /
  round-2 normalized `syntheticdoc_6` assets have identical shapes and only JPEG/resampling
  noise differences (mean abs diff 1.49-2.89, p99 9-15, max 33-52 out of 255 across the 10
  pages; p134 from round-1 syntheticdoc asset mean 2.09/p99 9).
- **Behavior change vs old v2:** p134 (old skipped, illustration untouched) and p203 (old
  review/untouched) are now accepted by SyntheticDoc; p203 geometry improves substantially
  (curl 4.56?1.29, max bow 5.02?1.97, dev 0.261?0.176, worst-col 0.316?0.301; chord slightly
  worse 0.823?1.012, OCR ~flat 99.181?99.171, token retention 0.9898), worth remembering that
  in round 1 the user had slightly preferred Flattener over SyntheticDoc on p203 for
  graphics/text-box straightness. Widths increase ~2.8-3.1% consistently (same +3% signature).
- **Automatic metrics vs old v2 (honest caveats):** curl improved on 8/10 (p132 .1.803?1.822
  and p137 .763?.955 slightly worse), max line bow improved on 7/10 (p17, p54, p137 slightly
  worse), absolute-horizontal dev/worst/chord are slightly worse on several pages because
  SyntheticDoc preserves natural small tilts rather than forcing 0 deg; OCR confidence changes
  are tiny (mostly -0.02..-0.15; p213 +0.11) and token retention vs old is 0.9702-1.0; ink-edge
  acutance is ~0.94-0.97x old (consistent with prior finding that raw Laplacian didn't track
  the user's perceived SyntheticDoc sharpness). These are metric tradeoffs the user explicitly
  rejected as primary criteria, not processing failures; visual/user-preferred results match
  the selected SyntheticDoc outputs.


### 12.4 Right-edge clipped-text guard for SyntheticDoc (2026-12-19)

- **Artifact diagnosis (p70, printed page 68):** the dark bars at the right edge were real
  right-column letter fragments, not dirty paper or model hallucination. SyntheticDoc's grid
  boundary along the right side maps to raw x~3549 while the raw page is 3582 px wide and its
  right-column glyphs are complete to x~3572 (about 10 px raw margin). The model therefore
  sliced ~23-32 px through the last characters. Old Current v2 kept the full column because it
  barely remapped horizontally. This was systematic risk on left pages whose text sits close
  to the spine/gutter, not a p70-only fluke (the earlier 10-page check had mostly right pages or
  graphics and missed it).
- **Why not re-crop?** The rectified `source/page_XXXX.jpg` already ends at the gutter/page
  edge; re-warping extra margin from the original spread pulls in dark gutter/neighbouring page
  pixels (not blank paper) and still depends on the detected boundary. Adding a thin paper
  border immediately before SyntheticDoc is the controllable equivalent: it gives the model
  margin outside the raw page so its predicted grid covers the full raw pixels, without touching
  the stored source. If the raw capture/crop itself has already cut off letters (user error from
  a half-curled capture or bad crop), no guard can recreate missing pixels; that page would need
  redoing at capture time.
- **First guard draft rejected:** the initial detector checked only "a detected text line near
  the boundary + dark ink fraction in the dropped strip". Full-book scan showed 27 triggers and
  false positives on graphics/photo/table-like pages (`p64` poster collage, `p104` yellow
  infographic/empty border, `p111` full-page photo; `p96` isolated fragment). The read-only
  band crops from the first draft also made `p98`/`p104` look like photo/yellow-border triggers
  because those crops sampled the middle of the page while the real crossing text lines were
  elsewhere. That draft was discarded.
- **Final guard implementation:**
  - `smart_dewarp.TextLine` now stores exact glyph-component bounding boxes
    (`x_min/x_max/y_min/y_max`, `members`) populated by `text_lines` (optional fields with
    defaults, backward compatible). `line.x`/`line.y` are binned medians and can sit ~20-100 px
    inside the true line ends, so they are not used for clip decisions.
  - `syntheticdoc._detect_clipped_text` maps grid boundary coordinates back into raw-page pixels
    and counts distinct detected text lines whose glyph bbox crosses the grid cut by more than
    1 px. A side triggers only if **at least 4 distinct text lines cross the cut line**
    (`EDGE_CLIPPED_TEXT_MIN_LINES = 4`). There is no generic dropped-strip ink test; photos,
    illustrations, empty borders and isolated poster/caption lines do not qualify.
  - When triggered, `unwarp_page` retries SyntheticDoc once with a paper-coloured inner border
    (1.2% of short side ~43 px; if the predicted grid still does not cover the raw page, retries
    once at 2.5% ~88-89 px) and verifies coverage against the raw bounds before accepting the
    retry. If neither retry covers the raw page (or inference fails), the first-pass output is
    kept and the event is recorded; it never accepts an unverified retry. Cancel checks are
    propagated into the engine calls.
  - Dewarp report metrics now include `edge_guard`: `triggered`, `applied`, `sides`,
    `clipped_lines`, `max_text_overlap_px`, `attempts`/`retry` (`border_px`, `raw_coverage`).
    `preprocess.py` logs `SyntheticDoc dewarp edge guard applied — N clipped text line(s) on R;
    paper border X px`. `provenance.prep_key` bumps `syntheticdoc_renderer` 1 -> 2 so cached
    pages regenerate.
- **Full 260-page detector scan (4 workers, 68 s, 0 errors):**
  - **26/260 pages trigger**, all on `R` only and all are text pages with right-column body
    text near the spine: `p36, 38, 40, 42, 48, 56, 58, 68, 70, 72, 74, 76, 78, 80, 82, 84, 86,
    88, 90, 92, 94, 98, 100, 102, 112, 124`. Clipped-line counts range 4-33; max text overlap
    across the cut ranges 2.7-34.5 px.
  - **No guard** on graphic/photo/table/empty-border near misses: `p64` (poster collage, 1
    clipped line), `p96` (1), `p104` (infographic/table page with 3 short lines below graphic),
    `p111` (full-page photo, 1 bottom caption line), `p52` (2), `p106` (3), `p128` (1), and
    rotated/sticky-layout pages `p228-p235` (1-2 lines each). The 4-line minimum is the deliberate
    tradeoff to keep isolated captions/poster lettering from adding borders to graphics/photo/
    table pages; a page with only 1-3 clipped lines is left untouched rather than guarded.
    Pages `p48/p100/p124` are newly caught by exact glyph bboxes (the old bin-point test missed
    them), while `p64/p96/p104/p111` from the rejected draft are no longer guarded.
- **Real-pipeline validation (25-page subset, fresh work dir, 3 workers, 46 s):**
  - Command: `final_audit_run.py final_audit_edge_guard_check subset
    17,36,42,43,48,52,54,64,70,76,92,96,98,100,104,106,111,112,124,132,134,137,155,203,213`.
    Outputs: `...\opencode\livetest\improve\final_audit_edge_guard_check\` (`new_results.json`).
  - **25/25 outcome ok**, all accepted / `syntheticdoc_unwarp_accepted` / engine
    `syntheticdoc_highres_121x177` / margin 0.06; zero errors/fallbacks. All 10 triggered pages
    in the subset applied the guard with `covered=true` and clean right-edge crops: `p36` (8
    clipped lines, R, 89 px), `p42` (24, R, 89), `p48` (4, R, 89), `p70` (33, R, 43), `p76` (13,
    R, 43), `p92` (5, R, 88), `p98` (17, R, 88), `p100` (6, R, 89), `p112` (6, R, 88), `p124`
    (6, R, 89). Most retries needed the 2.5% fallback after 1.2% failed raw-coverage check;
    final page dimensions stay in 2648-2690 x 3508.
  - **Normal pages are byte-identical:** all 9 non-trigger pages in the subset that also existed
    in the previous `final_audit_synthdoc_check` run (`p17, 43, 54, 132, 134, 137, 155, 203,
    213`) have identical output arrays (`maxdiff=0`), so the guard does not alter pages that do
    not need it. Excluded check pages `p64, p96, p104, p111, p52, p106` all show
    `edge_guard.triggered=false` / `applied=false` and one-pass shapes.
  - **p70 visual result:** `final_audit_edge_guard_check/work/p70/page_0070_05d4985d7659_c8b3d70a.jpg`
    is 2650 x 3508 (unguarded SyntheticDoc was 2637 x 3508; old v2 2560 x 3508). Right-column
    words/hyphens are complete with a clean margin and no dark bars; the visual gallery
    `comparison/syntheticdoc-pipeline-check/` (served on port 8779) was updated with this guarded
    p70 image and a note in its page 70 header. Also spot-checked triggered-page right-edge crops
    (`p36, 42, 48, 76, 92, 98, 100, 112, 124`) plus excluded `p64/p104/p111`; all triggered
    edges are clean and excluded pages are unchanged.
  - **Log verification:** rerun `final_audit_edge_guard_logcheck` on `70,64,104,111,98,112`
    confirmed logs such as `Page 70: SyntheticDoc dewarp edge guard applied — 33 clipped text
    line(s) on R; paper border 43 px` only on guarded pages, with `p64/p104/p111` showing no
    guard log.
- **Tests and lint:**
  - `tests/test_syntheticdoc_dewarp.py` now has 12 tests (12/12 pass): added guard-detection
    test (4 clipped lines trigger; no lines, 1/3 isolated lines, and interior text do not),
    retry-only-when-triggered test (guard metrics, padded shape/grid shape/retry coverage), and
    retry-coverage-failure test (keeps first pass, no unverified output). Also
    `tests/test_curved_geometry_and_dewarp.py` 23/23 pass; `ruff check src tests desktop.py`
    clean.
  - Full unit suite result (final code): **Ran 277 tests in 198.83s - OK (skipped=3)**.

### 12.5 Release v1.1.0 packaging (2026-12-19)

- Version bumped `1.0.2 -> 1.1.0` in `pyproject.toml`, `uv.lock`, `packaging/windows.iss`, and
  README release-notes link. Added patch notes in `docs/RELEASE_1.1.0.md`.
- SyntheticDoc ONNX model is now part of the pinned release model set:
  - `src/textbook_scanner/models.json` pins folder `syntheticdoc`, file
    `SyntheticDoc_highres_121x177.onnx`, SHA-256
    `8e64a29c1c7a8e027448059be809882bbc43e1f2b8bcf1568d372112c64d57ac`, and stable asset URL
    `https://github.com/Panolix/Textbook-Scanner/releases/download/syntheticdoc-onnx-v1/SyntheticDoc_highres_121x177.onnx`.
  - `settings.SYNTHETICDOC_DIR` resolves the bundled/source model directory and is created by
    `ensure_dirs`; `models.model_path("syntheticdoc", ...)` maps to it, so
    `scripts/models.py --download`, `doctor_status`, and `scripts/bundle_inputs.py` all verify
    and bundle the model. The existing bundle-inputs missing/damaged-model guard therefore
    refuses Windows/macOS/Linux builds if SyntheticDoc is absent or corrupted.
  - Added a manifest-pinning regression test in `tests/test_syntheticdoc_dewarp.py` (13 tests in
    that module). Added SyntheticDoc to `THIRD_PARTY_LICENSES.md` and
    `packaging/THIRD-PARTY-NOTICES.txt`; README describes SyntheticDoc as the primary unwarp
    engine.
- Release process: push the release commit to `origin/main`, ensure the pinned model-asset
  release `syntheticdoc-onnx-v1` exists, then push tag `v1.1.0`. The existing `release.yml`
  (Windows setup exe), `release-unix.yml` (Linux `.deb`, macOS Apple Silicon `.dmg`) and
  `regression.yml` workflows run from the tag and publish assets to the GitHub release using
  `docs/RELEASE_1.1.0.md` as patch notes.
- Pre-release validation on this tree: full unit suite **278 tests OK (skipped=3)**;
  `ruff check src tests desktop.py` clean; `uv lock --check` passes; `scripts/models.py`
  verifies all 12 pinned files including SyntheticDoc; the public asset URL was downloaded
  independently (31,597,452 bytes, SHA-256 matches).
