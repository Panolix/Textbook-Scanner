"""Regression tests for spread boundary cropping, spine and warp fixes."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

import cv2
import numpy as np

from textbook_scanner.pipeline import page_boundary as pb
from textbook_scanner.pipeline import spine_detect

PAPER = (238, 238, 236)


def _count_color(image: np.ndarray, color: tuple[int, int, int], tol: int = 60) -> int:
    diff = np.abs(image.astype(np.int16) - np.array(color, np.int16)).sum(axis=2)
    return int((diff < tol).sum())


def _wood_scene(h: int = 800, w: int = 1200) -> np.ndarray:
    rng = np.random.default_rng(7)
    scene = np.full((h, w, 3), (105, 135, 170), np.uint8)
    scene = np.clip(
        scene.astype(np.int16) + rng.integers(-4, 5, scene.shape), 0, 255
    ).astype(np.uint8)
    cv2.rectangle(scene, (40, 45), (1160, 755), PAPER, -1)
    return scene


def _mat_scene(mat: tuple[int, int, int], h: int = 800, w: int = 1200) -> np.ndarray:
    rng = np.random.default_rng(17)
    bg = np.array(mat, np.float32)
    scene = np.clip(bg[None, None, :] + rng.integers(-3, 4, (h, w, 3)), 0, 255).astype(
        np.uint8
    )
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    light = 1.0 - 0.06 * ((xx / w - 0.5) ** 2 + (yy / h - 0.5) ** 2) * 4.0
    return np.clip(scene.astype(np.float32) * light[..., None], 0, 255).astype(np.uint8)


class BoundaryFixTests(unittest.TestCase):
    def test_spiral_note_block_edge_does_not_capture_middle_spine(self):
        scene = _wood_scene()
        # True binding crease at the silhouette midpoint (x = 600).
        cv2.line(scene, (600, 50), (600, 750), (172, 172, 172), 3)
        # Bright margin belonging to the right page between crease and block.
        cv2.rectangle(scene, (608, 300), (632, 340), (40, 180, 40), -1)
        # Left-page marker.
        cv2.rectangle(scene, (520, 300), (555, 340), (40, 40, 200), -1)
        # Dark edge of a spiral note block sitting on the right page, far
        # enough from the centre to be a false spine candidate.
        cv2.rectangle(scene, (642, 55), (650, 745), (70, 70, 70), -1)
        cv2.rectangle(scene, (655, 120), (900, 190), (225, 225, 225), -1)

        boundaries = pb.detect_spread_boundaries(scene)
        self.assertIsNotNone(boundaries)
        left, right = boundaries
        self.assertLess(abs(float(left.right[:, 0].mean()) - 600.0), 4.0)
        self.assertLess(abs(float(right.left[:, 0].mean()) - 600.0), 4.0)
        # The right page must start at the binding crease, not the block edge.
        self.assertLess(float(right.quad[0, 0]), 615.0)

        left_image = pb.warp_boundary_image(scene, left, None)
        right_image = pb.warp_boundary_image(scene, right, None)
        self.assertGreater(_count_color(left_image, (40, 40, 200)), 300)
        self.assertEqual(_count_color(left_image, (40, 180, 40)), 0)
        self.assertGreater(_count_color(right_image, (40, 180, 40)), 300)
        self.assertEqual(_count_color(right_image, (40, 40, 200)), 0)

    def test_warm_page_margins_and_dark_content_do_not_shift_outer_edges(self):
        scene = _wood_scene()
        # Warm/cream outer margins can resemble desk wood in chroma.
        cv2.rectangle(scene, (40, 45), (150, 755), (185, 210, 225), -1)
        cv2.rectangle(scene, (1050, 45), (1160, 755), (185, 210, 225), -1)
        # Dark photo block inside the left page.
        cv2.rectangle(scene, (390, 150), (520, 520), (35, 35, 35), -1)
        cv2.line(scene, (600, 50), (600, 750), (172, 172, 172), 3)

        boundaries = pb.detect_spread_boundaries(scene)
        self.assertIsNotNone(boundaries)
        left, right = boundaries
        self.assertLess(abs(float(left.quad[0, 0]) - 40.0), 9.0)
        self.assertLess(abs(float(left.quad[3, 0]) - 40.0), 9.0)
        self.assertLess(abs(float(right.quad[1, 0]) - 1160.0), 9.0)
        self.assertLess(abs(float(right.quad[2, 0]) - 1160.0), 9.0)
        for page in (left, right):
            top_width = np.linalg.norm(page.quad[1] - page.quad[0])
            bottom_width = np.linalg.norm(page.quad[2] - page.quad[3])
            self.assertLess(
                abs(top_width - bottom_width) / max(top_width, bottom_width), 0.04
            )
        left_image = pb.warp_boundary_image(scene, left, None)
        self.assertGreater(_count_color(left_image, (35, 35, 35)), 5000)

    def test_dark_cradle_bar_above_page_is_not_taken_as_page_edge(self):
        rng = np.random.default_rng(11)
        scene = np.full((800, 1200, 3), (32, 32, 32), np.uint8)
        scene = np.clip(
            scene.astype(np.int16) + rng.integers(-3, 4, scene.shape), 0, 255
        ).astype(np.uint8)
        # Dark clamp/cradle bar slightly different from the background.
        cv2.rectangle(scene, (380, 15), (820, 110), (55, 46, 40), -1)
        cv2.rectangle(scene, (60, 140), (1140, 720), PAPER, -1)
        cv2.line(scene, (600, 148), (600, 712), (172, 172, 172), 3)

        boundaries = pb.detect_spread_boundaries(scene)
        self.assertIsNotNone(boundaries)
        left, right = boundaries
        self.assertLess(abs(float(left.quad[0, 1]) - 140.0), 8.0)
        self.assertLess(abs(float(right.quad[1, 1]) - 140.0), 8.0)
        self.assertLess(float(left.top[:, 1].max()), 152.0)

    def test_shadowed_desk_and_full_bleed_dark_pages_keep_true_edges(self):
        h, w = 800, 1200
        rng = np.random.default_rng(21)
        wood = np.array([105, 135, 170], np.float32)  # BGR, warm desk
        scene = np.clip(
            wood[None, None, :] + rng.integers(-4, 5, (h, w, 3)), 0, 255
        ).astype(np.uint8)
        # Cast shadow on desk below and right of the spread (darker same hue).
        shadow = tuple(int(v) for v in (wood * 0.62))
        cv2.rectangle(scene, (30, 742), (1175, 780), shadow, -1)
        cv2.rectangle(scene, (1162, 35), (1190, 780), shadow, -1)
        # Full-bleed dark photo pages reach the outer edges (luma < 150, no bright paper).
        page = (118, 104, 92)
        cv2.rectangle(scene, (40, 40), (1160, 740), page, -1)
        cv2.line(scene, (600, 44), (600, 736), (78, 78, 78), 3)
        cv2.rectangle(scene, (90, 90), (200, 200), (40, 70, 120), -1)
        cv2.rectangle(scene, (900, 500), (1100, 700), (50, 80, 125), -1)
        boundaries = pb.detect_spread_boundaries(scene)
        self.assertIsNotNone(boundaries)
        left, right = boundaries
        self.assertLess(abs(float(left.quad[0, 0]) - 40), 8)
        self.assertLess(abs(float(right.quad[1, 0]) - 1160), 8)
        self.assertLess(abs(float(left.quad[0, 1]) - 40), 8)
        self.assertLess(abs(float(right.quad[2, 1]) - 740), 8)
        self.assertLess(abs(float(left.right[:, 0].mean()) - 600), 6)
        self.assertLess(abs(float(right.left[:, 0].mean()) - 600), 6)
        right_image = pb.warp_boundary_image(scene, right, None)
        # No wood/shadow strip should remain on the rectified page border
        self.assertLess(_count_color(right_image[-8:], (105, 135, 170), tol=45), 80)
        self.assertLess(_count_color(right_image[:, -8:], (105, 135, 170), tol=45), 60)

    def test_dark_full_bleed_edges_on_dark_neutral_mats_keep_full_page(self):
        # On black/very dark neutral mats the chromatic desk model is inactive;
        # neutral dark photo content (clearly brighter than the mat) reaching
        # the page's bottom edge must still keep the full page box instead of
        # stopping at a brighter band inside the photo.
        h, w = 800, 1200
        for label, mat, dark in (
            ("black mat", (30, 30, 32), (58, 56, 54)),
            ("gray mat with coloured photo", (128, 128, 128), (72, 46, 34)),
        ):
            with self.subTest(mat=label):
                rng = np.random.default_rng(17)
                bg = np.array(mat, np.float32)
                scene = np.clip(
                    bg[None, None, :] + rng.integers(-3, 4, (h, w, 3)), 0, 255
                ).astype(np.uint8)
                x0, y0, x1, y1 = 50, 45, 1150, 755
                cv2.rectangle(scene, (x0, y0), (x1, y1), PAPER, -1)
                cv2.rectangle(scene, (x0, 420), (600, y1), dark, -1)
                cv2.rectangle(scene, (600, 520), (x1, y1), dark, -1)
                cv2.rectangle(scene, (x0 + 20, 350), (560, 420), (190, 175, 150), -1)
                cv2.line(scene, (600, y0 + 4), (600, y1 - 4), (70, 70, 70), 3)

                boundaries = pb.detect_spread_boundaries(scene)
                self.assertIsNotNone(boundaries)
                left, right = boundaries
                tol = 12.0
                self.assertLess(abs(float(left.quad[3, 1]) - y1), tol)
                self.assertLess(abs(float(right.quad[2, 1]) - y1), tol)
                left_image = pb.warp_boundary_image(scene, left, None)
                self.assertGreater(_count_color(left_image, dark, tol=45), 5000)

    def test_neutral_and_light_mats_keep_dark_full_bleed_edges_and_sidebars(self):
        # Without a chromatic desk model, neutral gray/light/dark mats fall
        # back to bright-paper segmentation. Deep dark page content (full-bleed
        # photos, dark sidebars or fully dark spreads) is distinguished from
        # cast shadow by sustained depth, sharpness and staying within the page
        # extents, so the full page box is retained instead of cropping at an
        # inner bright band or including the mat.
        h, w = 800, 1200
        x0, y0, x1, y1 = 50, 45, 1150, 755
        spine = 600
        dark = (62, 60, 58)
        for label, mat, kind in (
            ("gray mat banded dark photo", (128, 128, 128), "banded"),
            ("dark gray mat banded dark photo", (90, 90, 90), "banded"),
            ("light gray mat banded dark photo", (190, 190, 190), "banded"),
            ("gray mat dark sidebars", (128, 128, 128), "sidebar"),
            ("light gray mat coloured dark bottom", (190, 190, 190), "colored"),
            ("dark gray mat fully dark spread", (90, 90, 90), "full"),
        ):
            with self.subTest(case=label):
                scene = _mat_scene(mat, h, w)
                if kind == "full":
                    cv2.rectangle(scene, (x0, y0), (x1, y1), dark, -1)
                    cv2.rectangle(
                        scene,
                        (x0 + 40, y0 + 60),
                        (spine - 50, y0 + 320),
                        (90, 80, 70),
                        -1,
                    )
                    cv2.rectangle(
                        scene,
                        (spine + 40, y0 + 250),
                        (x1 - 40, y1 - 60),
                        (48, 46, 46),
                        -1,
                    )
                    cv2.line(
                        scene, (spine, y0 + 4), (spine, y1 - 4), (120, 120, 120), 3
                    )
                else:
                    cv2.rectangle(scene, (x0, y0), (x1, y1), PAPER, -1)
                    if kind == "banded":
                        cv2.rectangle(scene, (x0, 420), (spine, y1), dark, -1)
                        cv2.rectangle(scene, (spine, 520), (x1, y1), dark, -1)
                        cv2.rectangle(
                            scene,
                            (x0 + 20, 350),
                            (spine - 40, 420),
                            (190, 175, 150),
                            -1,
                        )
                        cv2.rectangle(
                            scene,
                            (spine + 30, 300),
                            (x1 - 30, 520),
                            (190, 175, 150),
                            -1,
                        )
                    elif kind == "sidebar":
                        cv2.rectangle(scene, (x0, y0), (x0 + 130, y1), dark, -1)
                        cv2.rectangle(scene, (x1 - 130, y0), (x1, y1), dark, -1)
                        for row in range(8):
                            line_y = 220 + row * 55
                            cv2.line(
                                scene,
                                (x0 + 180, line_y),
                                (spine - 40, line_y),
                                (70, 70, 75),
                                3,
                            )
                            cv2.line(
                                scene,
                                (spine + 40, line_y),
                                (x1 - 180, line_y),
                                (70, 70, 75),
                                3,
                            )
                    else:  # colored dark bottom
                        cv2.rectangle(scene, (x0, 420), (spine, y1), (72, 46, 34), -1)
                        cv2.rectangle(scene, (spine, 520), (x1, y1), (72, 46, 34), -1)
                        cv2.rectangle(
                            scene,
                            (x0 + 20, 350),
                            (spine - 40, 420),
                            (190, 175, 150),
                            -1,
                        )
                        cv2.rectangle(
                            scene,
                            (spine + 30, 300),
                            (x1 - 30, 520),
                            (190, 175, 150),
                            -1,
                        )
                    cv2.line(scene, (spine, y0 + 4), (spine, y1 - 4), (78, 78, 78), 3)

                boundaries = pb.detect_spread_boundaries(scene)
                self.assertIsNotNone(boundaries, label)
                left, right = boundaries
                lq, rq = np.asarray(left.quad), np.asarray(right.quad)
                tol = 12.0
                self.assertLess(abs(float(0.5 * (lq[0, 0] + lq[3, 0])) - x0), tol)
                self.assertLess(abs(float(0.5 * (rq[1, 0] + rq[2, 0])) - x1), tol)
                self.assertLess(abs(float(0.5 * (lq[0, 1] + lq[1, 1])) - y0), tol)
                self.assertLess(abs(float(0.5 * (lq[2, 1] + lq[3, 1])) - y1), tol)
                self.assertLess(abs(float(0.5 * (rq[2, 1] + rq[3, 1])) - y1), tol)
                if kind in ("banded", "sidebar", "colored"):
                    color = (72, 46, 34) if kind == "colored" else dark
                    warped = pb.warp_boundary_image(scene, left, None)
                    self.assertGreater(_count_color(warped, color, tol=45), 5000)

    def test_wide_cast_shadows_on_neutral_mats_are_not_included(self):
        # A wide, soft or spilling cast shadow behind the book must not be
        # mistaken for dark page content: the page edge stays at the true
        # page boundary even when the shadow band is far deeper than 8% of the
        # frame and extends beyond the page sides.
        h, w = 800, 1200
        x0, y0, x1, y1 = 160, 90, 1040, 610
        spine = 600
        for label, mat, band, sigma, spill in (
            ("spilled hard shadow", (128, 128, 128), 110, 2.0, True),
            ("spilled soft shadow", (128, 128, 128), 130, 12.0, True),
            ("aligned soft shadow on light mat", (190, 190, 190), 120, 14.0, False),
            ("spilled very soft shadow on dark mat", (90, 90, 90), 160, 20.0, True),
        ):
            with self.subTest(case=label):
                scene = _mat_scene(mat, h, w)
                cv2.rectangle(scene, (x0, y0), (x1, y1), PAPER, -1)
                cv2.rectangle(
                    scene,
                    (x0 + 25, y0 + 30),
                    (spine - 30, y0 + 130),
                    (150, 170, 190),
                    -1,
                )
                for row in range(8):
                    line_y = 220 + row * 55
                    cv2.line(
                        scene, (x0 + 35, line_y), (spine - 40, line_y), (70, 70, 75), 3
                    )
                    cv2.line(
                        scene, (spine + 40, line_y), (x1 - 35, line_y), (70, 70, 75), 3
                    )
                cv2.line(scene, (spine, y0 + 4), (spine, y1 - 4), (78, 78, 78), 3)
                sx0 = x0 - 15 if spill else x0 + 10
                sx1 = x1 + 20 if spill else x1 - 10
                mask = np.zeros((h, w), np.float32)
                mask[y1 + 1 : y1 + band + 1, sx0 : sx1 + 1] = 1.0
                mask = cv2.GaussianBlur(mask, (0, 0), sigma)
                inside = np.zeros((h, w), np.float32)
                inside[y0 + 2 : y1 - 1, x0 + 2 : x1 - 1] = 1.0
                mask = np.clip(mask, 0.0, 1.0) * (1.0 - inside)
                factor = 1.0 - 0.38 * mask
                scene = np.clip(
                    scene.astype(np.float32) * factor[..., None], 0, 255
                ).astype(np.uint8)

                boundaries = pb.detect_spread_boundaries(scene)
                self.assertIsNotNone(boundaries, label)
                left, right = boundaries
                lq, rq = np.asarray(left.quad), np.asarray(right.quad)
                self.assertLess(abs(float(0.5 * (lq[0, 0] + lq[3, 0])) - x0), 12.0)
                self.assertLess(abs(float(0.5 * (rq[1, 0] + rq[2, 0])) - x1), 12.0)
                self.assertLess(abs(float(0.5 * (lq[0, 1] + lq[1, 1])) - y0), 12.0)
                self.assertLess(abs(float(0.5 * (lq[2, 1] + lq[3, 1])) - y1), 15.0)
                self.assertLess(abs(float(0.5 * (rq[2, 1] + rq[3, 1])) - y1), 15.0)

    def test_spread_detection_across_aspect_ratios_and_backgrounds(self):
        for pw, ph in ((170, 240), (210, 210), (250, 180), (135, 250)):
            for bg in ((55, 55, 55), (105, 135, 170), (190, 190, 190)):
                with self.subTest(page=(pw, ph), background=bg):
                    canvas_w, canvas_h = pw * 2 + 160, ph + 140
                    rng = np.random.default_rng(5)
                    scene = np.clip(
                        np.array(bg, np.float32)[None, None, :]
                        + rng.integers(-3, 4, (canvas_h, canvas_w, 3)),
                        0,
                        255,
                    ).astype(np.uint8)
                    x0, y0 = 80, 70
                    cv2.rectangle(scene, (x0, y0), (x0 + pw * 2, y0 + ph), PAPER, -1)
                    cv2.line(
                        scene,
                        (x0 + pw, y0 + 4),
                        (x0 + pw, y0 + ph - 4),
                        (172, 172, 172),
                        3,
                    )
                    boundaries = pb.detect_spread_boundaries(scene)
                    self.assertIsNotNone(boundaries)
                    left, right = boundaries
                    self.assertLess(abs(float(left.quad[0, 0]) - x0), 7)
                    self.assertLess(abs(float(right.quad[1, 0]) - (x0 + 2 * pw)), 7)
                    self.assertLess(abs(float(left.right[:, 0].mean()) - (x0 + pw)), 7)
                    rectified = pb.warp_boundary_image(scene, left, None)
                    self.assertAlmostEqual(
                        rectified.shape[0] / rectified.shape[1],
                        ph / pw,
                        delta=0.14,
                    )

    def test_dark_full_bleed_photo_edge_is_not_cut_at_inner_bright_band(self):
        # Desk strip meets dark full-bleed photo content (e.g. water) that has
        # brighter content further inside the page. The real desk->page edge
        # must be kept instead of stopping at the inner brightness change.
        for dark_side in ("bottom", "top"):
            with self.subTest(dark_side=dark_side):
                h, w = 800, 1200
                rng = np.random.default_rng(31)
                wood = np.array([105, 135, 170], np.float32)
                scene = np.clip(
                    wood[None, None, :] + rng.integers(-4, 5, (h, w, 3)), 0, 255
                ).astype(np.uint8)
                x0, y0, x1, y1 = 40, 45, 1160, 755
                cv2.rectangle(scene, (x0, y0), (x1, y1), (92, 104, 118), -1)
                mid = (y0 + y1) // 2
                dark = (72, 46, 34)  # dark blue photo band distinct from the desk
                bright = (190, 150, 110)
                upper = (150, 170, 190)
                if dark_side == "bottom":
                    cv2.rectangle(scene, (x0, mid), (x1, y1), dark, -1)
                    cv2.rectangle(scene, (x0, mid - 26), (x1, mid), bright, -1)
                    cv2.rectangle(scene, (x0, y0), (x1, mid - 26), upper, -1)
                else:
                    cv2.rectangle(scene, (x0, y0), (x1, mid), dark, -1)
                    cv2.rectangle(scene, (x0, mid), (x1, mid + 26), bright, -1)
                    cv2.rectangle(scene, (x0, mid + 26), (x1, y1), upper, -1)
                cv2.line(scene, (600, y0 + 4), (600, y1 - 4), (78, 78, 78), 3)

                boundaries = pb.detect_spread_boundaries(scene)
                self.assertIsNotNone(boundaries)
                left, right = boundaries
                tol = 10.0
                if dark_side == "bottom":
                    self.assertLess(abs(float(left.quad[3, 1]) - y1), tol)
                    self.assertLess(abs(float(right.quad[2, 1]) - y1), tol)
                else:
                    self.assertLess(abs(float(left.quad[0, 1]) - y0), tol)
                    self.assertLess(abs(float(right.quad[1, 1]) - y0), tol)
                left_image = pb.warp_boundary_image(scene, left, None)
                kept = (
                    _count_color(left_image, dark, tol=45)
                    + _count_color(left_image, bright, tol=45)
                    + _count_color(left_image, upper, tol=45)
                )
                self.assertGreater(kept, 10000)

    def test_outward_profile_refinement_stops_at_first_clear_edge(self):
        # A nibbled mask boundary inside bright paper must snap outward to the
        # first clear silhouette edge (the paper edge) rather than to a much
        # stronger desk/object edge farther out in the search radius.
        h, w = 300, 600
        image = np.zeros((h, w, 3), np.uint8)
        image[:, :95] = (25, 25, 25)  # dark desk object beyond the paper
        image[:, 95:115] = (195, 195, 190)  # low-contrast desk gap
        image[:, 115:] = (238, 236, 232)  # bright paper
        ex, ey = pb._edge_maps(image)
        profiles = {
            "x": 0,
            "y": 0,
            "w": w,
            "h": h,
            "rows": np.arange(30, h - 30),
            "cols": np.arange(30, w - 30),
            "left": np.full(h, 160.0, np.float32),
            "right": np.full(h, float(w - 1), np.float32),
            "top": np.zeros(w, np.float32),
            "bottom": np.full(w, float(h - 1), np.float32),
        }
        refined = pb._refine_profiles_outward(image, profiles, ex, ey)
        self.assertLess(
            abs(float(np.median(refined["left"][30 : h - 30])) - 114.0), 2.0
        )

    def test_raw_candidate_fit_rejects_bimodal_cover_edge_jump(self):
        y = np.arange(0, 100, 1.0)
        rng = np.random.default_rng(3)
        x = np.where(
            y <= 65,
            50.0 + 0.03 * y + rng.normal(0, 0.4, len(y)),
            20.0 + rng.normal(0, 0.4, len(y)),
        )
        fit = pb._fit_candidate_curve(y, x, curvature_limit=15.0)
        self.assertIsNotNone(fit)
        self.assertLess(abs(float(pb._eval_curve(fit, 0.0)) - 50.0), 6.0)
        # Extrapolation to the bottom follows the dominant page edge instead
        # of diving toward the shifted book-cover cluster or image corner.
        bottom = float(pb._eval_curve(fit, 100.0))
        self.assertGreater(bottom, 42.0)
        self.assertLess(bottom, 62.0)

    def test_eval_curve_extends_linearly_outside_fitted_range(self):
        fit = (np.array([-40.0, 10.0, 100.0]), 0.0, 100.0, 0.0)
        # At t=1: value 70, derivative -70; at parameter 125 (t=1.5) the
        # linear extension gives 35 (quadratic extrapolation would give 25).
        self.assertAlmostEqual(float(pb._eval_curve(fit, 125.0)), 35.0, places=6)
        # At t=-1: value 50, derivative 90; parameter -25 (t=-1.5) -> 5.
        self.assertAlmostEqual(float(pb._eval_curve(fit, -25.0)), 5.0, places=6)

    def test_standalone_spine_detector_finds_synthetic_spread_gutter(self):
        w, h = 640, 420
        image = np.full((h, w, 3), (46, 56, 68), np.uint8)
        quad = np.array(
            [
                [0.06 * w, 0.11 * h],
                [0.94 * w, 0.11 * h],
                [0.95 * w, 0.90 * h],
                [0.05 * w, 0.90 * h],
            ],
            np.int32,
        )
        cv2.fillConvexPoly(image, quad, (238, 237, 229))
        cv2.rectangle(
            image,
            (int(0.5 * w) - 3, int(0.11 * h)),
            (int(0.5 * w) + 3, int(0.90 * h)),
            (120, 122, 126),
            -1,
        )
        for side in (0, 1):
            x0 = int((0.10 + side * 0.435) * w)
            x1 = int((0.46 + side * 0.435) * w)
            for index in range(16):
                y = int(0.18 * h + index * 0.042 * h)
                cv2.line(image, (x0, y), (x1 - (index % 3) * 18, y), (52, 56, 62), 2)
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        detection = spine_detect._spine_detect(
            gray, (30, 40, 580, 340), color_bgr=image
        )
        best = detection.get("best")
        self.assertIsNotNone(best)
        self.assertLess(abs(float(best["x"]) - 320.0), 6.0)
        self.assertLess(abs(float(best["slope"])), 0.06)

    def test_processing_pipeline_has_no_fuji_tether_imports(self):
        self.assertIs(pb._spine_detect, spine_detect._spine_detect)
        pipeline_dir = (
            Path(__file__).resolve().parents[1]
            / "src"
            / "textbook_scanner"
            / "pipeline"
        )
        offenders: list[str] = []
        for path in sorted(pipeline_dir.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                if any(
                    name == "fuji_tether" or name.startswith("fuji_tether.")
                    for name in names
                ):
                    offenders.append(path.name)
                    break
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
