# Dewarp and page flattening research

2026-12-06 · Textbook Scanner v0.2.1 (`fda080f`) · Windows, CPU, offline color camera-to-PDF

**Recommendation:** Keep the existing perspective rectification and symmetric curl
fit. Benchmark an **asymmetric candidate fitted to separate text spans** behind the
existing checks. It recovered known synthetic bends but lost to the current fit on
one photographed page. Fix redundant OCR work and UVDoc's grid-alignment mismatch
before spending time on new weights. Separately, try a conservative edge fallback
for singles and reduced-resolution proposals with native-resolution refinement for
spreads.

## What the current pipeline can and cannot correct

| Stage | v0.2.1 behavior and consequence |
| --- | --- |
| Import: paper shape | [Single-page detection](../src/textbook_scanner/pipeline/page_geometry.py#L22-L65) accepts a sufficiently large contour only if its polygon approximation has exactly four convex vertices. A real curled or obscured edge can therefore leave the whole frame flagged for review. [Spread detection](../src/textbook_scanner/pipeline/spread.py#L65-L309) already uses bright-mask profiles and Huber line fits on the two halves, with a fold/midpoint estimate. The quad warp removes planar keystone; curvature within either page can remain. |
| Preprocess: curl | [Smart dewarp](../src/textbook_scanner/pipeline/smart_dewarp.py#L49-L229) detects glyph groups on a sample capped at 1,600 pixels on the long side and requires each line to cover 28% of the page width. It keeps only the quadratic coefficient from each line to fit `dy = A(y) * (x² - 1)` with symmetric edge tapers and `dx = 0`. This cannot distinguish left- from right-localized curl or model horizontal compression. Narrow columns, sidebars and some figure-heavy pages can leave little or no usable evidence. |
| Preprocess: acceptance | [Smart dewarp](../src/textbook_scanner/pipeline/smart_dewarp.py#L384-L507) runs after [fitting to the output DPI](../src/textbook_scanner/pipeline/preprocess.py#L463-L523), only on pages with trusted perspective rectification. It tries strengths `1.0`, `0.75`, `0.5`, and `0.4`; geometry and detected straightness are checked before OCR. The OCR checks protect confidence, recognized character count and token retention (95% at analysis size and 98% at output resolution for counts and tokens). “Native” in this guard means the fitted output raster, which may be smaller than the camera frame. |
| Legacy UVDoc | The [optional route](../src/textbook_scanner/pipeline/preprocess.py#L374-L425) runs on pages without the rectification flags; it skips already rectified pages because of observed zoom and margin shifts. Its [wrapper](../src/textbook_scanner/pipeline/dewarp.py#L27-L60) remaps the color raster but has no geometry or OCR veto. The [model loader](../src/textbook_scanner/models.py#L55-L89) requires local files in packaged builds; the source-run path can fetch absent artifacts. |

## Classical curl correction: what to borrow

- **Cubic sheet — a useful comparison.** [Matt Zucker's original derivation](https://mzucker.github.io/2016/08/15/page-dewarping.html)
  and [MIT code](https://github.com/mzucker/page_dewarp/blob/master/LICENSE.txt) model
  a surface by sweeping a cubic cross-section along the page height. Two independent
  endpoint slopes allow asymmetry. The implementation links text contours into spans,
  samples them, and jointly fits camera pose, shape and latent points (one flat `y`
  per span). Its fixed inset, Powell solve, lack of arc-length parameterization, and
  binary output are poor defaults for the app. Use reliable physical page geometry
  and known dimensions to anchor a benchmark variant; fit at analysis scale with
  a bounded robust least-squares budget (e.g. [SciPy's documented solver](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.least_squares.html)
  in a prototype). A fixed cross-section also cannot model twist or a corner curl
  that changes markedly over the page height. Render color from the fitted map.
- **Vertical disparity — the smallest useful production change.**
  [Leptonica's implementation](https://github.com/DanBloomberg/leptonica/blob/master/src/dewarp2.c)
  fits and samples individual text-line curves, then smooths disparity vertically.
  Its [application code](https://github.com/DanBloomberg/leptonica/blob/master/src/dewarp3.c#L205-L279)
  can skip horizontal alignment when it detects multiple columns. Use that restraint:
  start with a shared vertical displacement and give it an asymmetric term, e.g.
  `(1 - x²) * (a(y) + x * b(y))` in normalized coordinates with low-order `a` and `b`,
  regularization and a zero-displacement protected border. Fit to observed span points
  in page coordinates with a separate target height per line, rather than just pooling
  quadratic coefficients. Where there is too little evidence for the extra term, keep
  the simpler fit or keep the page. Straight horizontal baselines alone do not justify
  shifting columns or changing glyph widths.
- **Group columns and text blocks before fitting.** Reuse the current glyph evidence;
  identify persistent whitespace gaps within text regions and link neighboring glyphs
  by local height, gap and tangent on each side of the gap. Base support on span relative
  to its block and glyph count, then require page-level coverage and agreement across
  multiple independent lines. A narrow caption can supply evidence but should not
  drive a page warp. [Bukhari et al.'s multicolumn extraction](https://www.dfki.de/fileadmin/user_upload/import/5454_Bukhari-Arabic-Layout-Analysis-ICDAR11.pdf)
  explicitly cuts ridges crossing whitespace; their [grayscale camera method](https://www.dfki.de/fileadmin/user_upload/import/4334_2009-IUPR-21Aug_1710.pdf)
  is a separate reference if thresholding fails under gutter shadows. These are
  precedents for finding spans, not validation on these books. Fit one smooth field
  across blocks (keep separate line heights and regularize toward identity where there
  is no evidence), rather than rendering and stitching independent column crops.
- **Add two-dimensional motion only if failures warrant it.** Estimate it from actual
  page edges and reliable vertical structure, such as straight rules in tables, against
  a small smooth mesh. [Jiang et al. (CVPR 2022)](https://openaccess.thecvf.com/content/CVPR2022/html/Jiang_Revisiting_Document_Image_Dewarping_by_Grid_Regularization_CVPR_2022_paper.html)
  demonstrate the combination of boundary and text-line constraints in a regularized
  grid, using learned detections and a forward map. In this app, use existing evidence
  where available and evaluate a backward map (each output pixel identifies a source
  location) for [color remapping](https://docs.opencv.org/5.0/main_modules/imgproc_transform.html).
  Check bounds and support, displacement, both components at the protected border,
  and local stretch and orientation across the interpolated mesh. Straight but cropped,
  stretched or folded text is a rejection. The current border test checks the normal
  component only; a general 2D map needs stronger coverage checks.

## Page edges: fit a safe crop before attempting curl correction

1. **Keep the current single-page quad as the fast path.** When it fails, reuse the
   spread detector's profile/line primitives. Associate bright-mask boundaries and
   local contrast transitions with four candidate sides; fit visible segments with
   Huber loss or reject gross outliers before fitting. [`fitLine` with `DIST_HUBER`](https://docs.opencv.org/5.0/main_modules/geometry_shape.html)
   reduces the influence of residual outliers, but a hand, book block, cover or frame
   edge can supply coherent *wrong* evidence. Measure inlier residuals, support span
   and gaps **per side**, and limit how far two supported sides may be extrapolated to
   a corner. A really missing or conflicting edge should leave the frame for review.
2. **Distinguish a curled edge from isolated outliers.** A smooth run of residuals on
   the top or bottom can be sampled as a low-order boundary curve for a later mesh.
   Accept a planar quad only if it conservatively encloses the observed page and
   protective margin; a straight fit through the middle of a curved edge can cut
   page numbers, marginalia or a full-bleed image. Do not infer physical paper edges
   from text ends. [Fu et al.'s book model](https://www.m.cs.osakafu-u.ac.jp/cbdar2007/proceedings/papers/P1.pdf)
   uses side lines and top/bottom curves estimated from text and allows an image of
   just the text area; this app has the stronger requirement of retaining the page.
   [PaperEdge](https://zhixinshu.github.io/pdf/SIGGRAPH_22_PAPEREDGE.pdf) likewise
   treats boundaries as global cues and texture as local evidence; its separate
   treatment of partial pages is a reason to keep uncertain crops in review.
3. **Refine only near a reduced-resolution proposal.** Detect the spread or page on
   a bounded-size image; normalize absolute pixel/sample thresholds to that scale.
   Lift each axis using the actual resized dimensions and documented pixel convention,
   then search narrow bands normal to the proposed sides in the oriented camera image.
   Refit supported segments and re-intersect them; bound shifts and check signed corner
   order, area, conditioning, page coverage and preserved gutter overlap. For a
   low-confidence spread proposal, retain the existing native detector and its split
   fallback. A single-page fallback should preserve the existing keep-frame behavior.
   Use the unchanged native camera pixels for the accepted warp. Report detector-only
   and full-import timing separately; corner shifts must be judged against annotated
   edges and retained content, not just against the current detector.

## Learned models: compare maps and exact artifacts

| Candidate | Verified release and implications |
| --- | --- |
| **UVDoc — reference** | [Verhoeven et al.](https://igl.ethz.ch/projects/uvdoc/) jointly predict a 3D mesh and 2D sampling grid. The [authors' repository](https://github.com/tanguymagne/UVDoc) includes the checkpoint and CPU-capable [demo](https://github.com/tanguymagne/UVDoc/blob/main/demo.py); its [license is MIT](https://github.com/tanguymagne/UVDoc/blob/main/LICENSE). The app [pins](../src/textbook_scanner/models.json) a [third-party 720×496 RGB input, 45×31 grid export](https://huggingface.co/fredcallagan/uvdoc-grid-onnx/tree/39c8284d324446cfbbba3fd0695c2b3358fefaca) for ONNX Runtime CPU. That card labels its export Apache-2.0 and incorrectly labels the original Apache-2.0; retain upstream MIT notice and verify exact artifact provenance and notices for distribution. |
| **Flattener 1.1.0 — first alternative to time** | The publisher's [Apache-2.0 weights](https://huggingface.co/DevWorld/flattener/blob/1364689cbf0d695382bdd5e87bb9b071632b74cb/README.md#license) include a standalone [31.6 MB `dewarp.onnx`](https://huggingface.co/DevWorld/flattener/blob/1364689cbf0d695382bdd5e87bb9b071632b74cb/manifest.json) taking `1×3×712×488` and emitting `45×31` grid samples in its own convention. This is a UVDocNet-based architecture with different training, not a conversion of the UVDoc checkpoint. [Upstream documents CPU inference and Linux testing](https://github.com/deveworld/flattener#scan); frozen Windows behavior needs a smoke test. Its [published benchmark](https://github.com/deveworld/flattener/blob/main/docs/BENCHMARKS.md) includes two tight-crop refinements and a flip variant. Evaluate the dewarp graph alone on the app's canvas with one pass first; do not inherit its crop or split logic or assume its reported scores. |
| **SyntheticDoc (ECCV 2026) — second alternative** | The [authors' release](https://github.com/tanguymagne/SyntheticDoc/tree/main/training#-inference) explicitly licenses both pretrained checkpoints (31×45 and 121×177 grids) under MIT and documents a CPU mode and geometry-only inference. The UVDoc-derived network also predicts a shadow map. Try the coarse checkpoint as an offline comparison; the release documents a PyTorch path, so a geometry-only validated ONNX export would be further work. Its recommended roughly cropped input is an additional reason to test margin retention; keep the app's spatial calibration separate. |
| **DocTr / DocScanner — research comparisons** | [DocTr](https://github.com/fh2019ustc/DocTr) separates a geometry transformer from illumination correction; [DocScanner](https://github.com/fh2019ustc/DocScanner) localizes the document and uses progressive rectification. Pretrained models are linked, but the supplied [DocTr](https://github.com/fh2019ustc/DocTr/blob/main/inference.py) and [DocScanner](https://github.com/fh2019ustc/DocScanner/blob/main/inference.py) scripts use CUDA. Their respective [DocTr](https://github.com/fh2019ustc/DocTr/blob/main/LICENSE.md) and [DocScanner](https://github.com/fh2019ustc/DocScanner/blob/main/LICENSE.md) licenses restrict use to non-commercial purposes without permission and require share-alike for adaptations. Neither is a straightforward redistributable default. |

**Check grid alignment before comparing weights.** In the [UVDoc authors' `bilinear_unwarping` source](https://github.com/tanguymagne/UVDoc/blob/4c9b82b537057aff2526e6dd118a847cdd072e82/utils.py#L37-L51),
`F.interpolate` upsamples the absolute grid with `mode="bilinear", align_corners=True`
(lines 46–48), then `F.grid_sample` samples the source with `align_corners=True`
(line 49). The [app wrapper](../src/textbook_scanner/pipeline/dewarp.py#L49-L59)
instead upsamples with [OpenCV's center-based linear resize](https://github.com/opencv/opencv/blob/e4f78fbcf1a773fbed69e14500e8b734963eb585/modules/imgproc/src/resize.cpp#L3474-L3487)
and uses `W−1` and `H−1` to convert the resulting normalized source coordinates.
An endpoint-aligned identity grid therefore need not stay an identity map when
upsampled by the app. Test identity, translation, non-square orientation and
known-corner grids, and compare identical RGB input/grid values with the upstream
renderer. The authors' demo also uses a different [model input size](https://github.com/tanguymagne/UVDoc/blob/4c9b82b537057aff2526e6dd118a847cdd072e82/utils.py#L8-L9)
(488×712, width first); benchmark this independently of interpolation. How much each
difference contributes to real margin loss remains unmeasured; the local probes
below isolate identity-grid drift and show the current renderer's total effect.

For already rectified pages, test learned maps as bounded residual candidates on
the same canvas. Check mapped boundary and protected content support before sampling;
out-of-bounds values hidden by replicated borders, a learned inward crop and a foldover
are rejections. Where proportional damping or an identity border makes a proposal
geometrically safe, run the same held-out straightness, margin and OCR checks. For
uncertain raw frames or text-sparse pages, a learned proposal can be shown for review;
missing text evidence or off-frame content cannot justify silently overwriting a page.

## Local experiments on v0.2.1

**The asymmetric fit works on known bends, with a real-page caveat.** For each
1,000×1,400 text raster, we applied the inverse of a known vertical correction:
`(20 + 3y)(x² − 1) + b(x³ − x)` on normalized axes, with a protected, tapered
border. The stock detector found 35 lines per page. The prototype fit both terms
directly to the detected binned points, removing each line's height and slope from
the fit. Displacement error is evaluated over the interior (155 pixels in from the
top/bottom and 50 from the sides), before choosing any trial strength.

| Injected bend | Current fit RMSE | Two-term fit RMSE |
| --- | ---: | ---: |
| Symmetric (`b = 0`) | 0.06 px | 0.37 px |
| One-sided (`b = −30`) | 18.82 px | 2.70 px |
| Opposite side (`b = 30`) | 19.78 px | 2.26 px |

All three prototype meshes passed the geometry checks. The planted bends are from
the candidate's own model family; this establishes that it can express the bends,
without demonstrating a gain on general camera photos. In a separate run on the
two rectified pages from the private Fuji [spread fixture](../tests/test_spread_regression.py),
the current fit passed the real OCR checks on page 1 at 300 dpi. The two-term fit
was rejected: its stronger trials exceeded the geometry limits and the weaker
trials missed readability or straightness thresholds. Most detected line centers
were on one half of that page (32 of 34). Both fits left page 2 unchanged as flat.
The current detector also found no baselines on a separate synthetic narrow-column
layout. These results support modeling independent text regions, requiring
evidence across the part of the page being warped, and retaining the current fit
when the extra term is poorly supported.

**UVDoc needs correct coordinates and a margin veto.** Passing an endpoint-aligned
45×31 identity grid through the app's absolute-grid resize at 1,134×1,600 produces
peak drift of **17.8 px horizontally and 17.3 px vertically**. Switching that resize
to cubic increased the peaks to 20.8 px and 20.3 px. Interpolating a zero
displacement and adding it to the output identity grid produced zero drift. On the
same two photographed pages, the existing pinned UVDoc model and renderer moved
top/bottom samples by up to 124 px and 165 px respectively at a 1,600-pixel long
edge; both maps failed the current geometry guard. On the second page, the guard
scorer retained about 84% of strong tokens and 88% of confident characters after
the raw warp. These are single-fixture diagnostics, separate from OCR accuracy.
A separate toy field moved the top edge about 6 px horizontally while still
passing `mesh_is_safe`, confirming the need to check both components at that edge
before accepting learned 2D maps.

**Edge fallback needs independent evidence.** A bare Huber fit produced a plausible
quad for a five-corner page silhouette rejected by the current detector. The same
fit produced a plausible quad for a large bright circle, also correctly rejected
by the current detector. Area and convexity alone are insufficient acceptance
criteria. In the audit's one-spread probe, downscaling a 7,728-pixel long edge to
1,600 made detection about 14× faster (excluding resize), with up to 19 full-res
pixels of corner movement compared with the current detector. This supports a
coarse proposal followed by native refinement; it does not establish crop accuracy.

The existing 50 targeted smart-dewarp, single-page, calibration, and photographed
spread/single-page tests passed with the opt-in camera fixture enabled.

## Benchmarks that reflect textbook scans

- **Start in the repo.** [The current synthetic curl test](../tests/test_smart_dewarp.py#L27-L129)
  uses a symmetric warp close to the fitted family. Extend [CC0 layouts](../tests/corpus.json)
  and the [corpus generator](../scripts/make_corpus.py) with analytically known one-sided
  curls (both directions), twist, varied glyph sizes, narrow columns with unequal line
  heights, and controlled occlusions. Add marked page corners, page numbers, map and
  table rules, and near-margin color content. Include identity and perspective-only
  negatives and fixtures the warp should reject. Use numerical ground truth separate
  from the candidate family, and keep the existing [single](../tests/test_single_page.py),
  [spread](../tests/test_spread_regression.py), and [calibration](../tests/test_calibration.py)
  regressions. Hold out real pages by book/camera setup, with private matched flat scans
  or hand-annotated boundaries, lines, and page-number/caption ROIs.
- **Use public benchmarks for targeted checks.** [DocUNet](https://www3.cs.stonybrook.edu/~cvl/docunet.html)
  has original photos, tight crops, and flatbed scans (130 views of 65 documents).
  Use originals for localization, crops for curl, and record whether the [two mismatched
  orientations](https://github.com/fh2019ustc/DocScanner#evaluation) are corrected or
  excluded. [UVDoc's benchmark](https://github.com/tanguymagne/UVDoc-Dataset#final-uvdoc-benchmark-dataset)
  supplies paired geometries and original textures for grid/straightness tests; use the
  authors' [full-set erratum](https://github.com/tanguymagne/UVDoc#erratum) when citing
  MS-SSIM/AD. [Book100](https://github.com/Liu-Shaokai/BookNet#datasets) is a directly
  relevant dual-page research benchmark; the authors restrict it to non-commercial
  scientific research despite the [dataset card's MIT tag](https://huggingface.co/datasets/skliu520/Book100/raw/main/README.md).
  Keep external datasets out of the installer and verify terms for the exact assets
  before any redistribution.
- **Primary metrics:** count wrong crops, missing/duplicated pages, missing protected
  landmarks or ink, and any false acceptance on flat or uncertain pages. Report a
  per-side corner/boundary error (pixels and fraction of page diagonal), paired residual
  from held-out baselines to their best-fit straight lines (normalize by glyph height),
  and angle separately so straight-but-sloped lines are visible. Track local scale and
  shear on marked rulings/figures, plus reading order and character/word error rates
  using fixed transcriptions and normalization. Measure per-column and worst-region
  changes: aggregate OCR confidence and sets of words can miss a lost repeated word,
  caption or narrow margin. AD and MS-SSIM are supplemental when reference scans exist;
  [PaperEdge §5](https://zhixinshu.github.io/pdf/SIGGRAPH_22_PAPEREDGE.pdf) explains the
  alignment and background sensitivity of common image metrics.
- **Measure the real Windows path.** Compare the current build, perspective only,
  each detector/field change alone, and guarded UVDoc/alternative proposals. Report
  status and rejection reasons as well as gain; show page-level deltas by distortion and
  layout, including unchanged/rejected pages. Record cold and warm median/p95 stage
  and end-to-end times, peak memory, native guard calls and engine loads, final PDF
  dimensions/order and searchable text with fixed OCR backend, language, DPI and worker
  limits. Pin data splits, model hashes and runtime. A Linux inference table or isolated
  detector time does not predict Windows book-processing latency.

## Adoption sequence

1. **Bound guard work with decision parity.** Time analysis, candidate renders, OCR
   and final remap separately. In [the native loop](../src/textbook_scanner/pipeline/smart_dewarp.py#L460-L507),
   `None` doubles as “unscored” and “no readable reference,” so a failed baseline can
   trigger another before/after pair per strength. Score the output-resolution reference
   once, before rendering native trials, and finish with the unchanged page if it's
   unavailable. Keep the same evidence thresholds. For RapidOCR, separate the session
   cache from incidental raster size only after verifying equivalent detector scale,
   boxes, text and confidence; keep a fixed settings/backend comparison within each
   page. With a valid native reference, score in geometric rank order and measure
   whether deduping near-identical maps or bounding trials changes accepted results.
2. **Ship the grouped asymmetric candidate through the existing review path.** Retain
   the current model as the baseline; graduate the simpler new field only with
   held-out gains and no protected-content loss. Record fit family/version, geometry
   evidence, coverage, scale, guard backend, trials and reason in the existing
   `.dewarp.json`; keep the before image for accepted changes. Missing or inconclusive
   evidence keeps the same color page. Preserve the fitted raster size/DPI so PDF
   physical dimensions and the downstream OCR text layer stay aligned.
3. **Roll edge changes out as a separate import revision.** [Import](../src/textbook_scanner/pipeline/import_images.py#L280-L424)
   stores the decoded `frame_size`, rotation, and chosen native quad/aspect or crop;
   [calibration replays them](../src/textbook_scanner/pipeline/calibration.py#L106-L147)
   to align the white reference before later warps. Keep that contract and manual
   split/crop precedence. Version changed import geometry in the import rebuild
   decision; use the [archived-original re-import path](../src/textbook_scanner/pipeline/prepare.py)
   when explicitly rebuilding existing books. Keep curl as a later map, with its
   coordinate space and any accepted model identity in preprocess provenance. If
   composing maps for one color resample later, account for rotations, crops, output
   size/DPI and calibration order in both the replay and regression fixtures.
   [Stage keys and project manifests](../src/textbook_scanner/provenance.py#L103-L169)
   already use import settings, source/geometry hashes, model manifest identity and
   work revision. Include the applicable algorithm version or settings so existing
   work is reused only when compatible; retain atomic sidecar writes and compatibility
   with older projects and backups.
4. **Compare learned proposals behind a local opt-in.** First establish UVDoc export
   and renderer parity; compare the pinned Flattener geometry graph and then the coarse
   SyntheticDoc checkpoint on the same accepted canvas and guard. Record the actual
   grid convention, hashes, notices and CPU package tests before offering a model in
   the offline installer. Use the existing pinned, verified model path with no implicit
   network access during dewarp trials. Promote only if the added coverage on hard
   pages survives margin and OCR checks at an acceptable end-to-end cost.
